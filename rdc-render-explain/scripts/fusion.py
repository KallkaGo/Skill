"""Read-only operations on the installed RDC Fusion stdio connector."""
import json
import math
import os
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

from anyio import BrokenResourceError, ClosedResourceError, EndOfStream
from mcp import ClientSession, McpError, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import CONNECTION_CLOSED


class FusionError(RuntimeError):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


class SessionFailure(FusionError):
    """A lost handle or a failed replay cannot be recovered as a per-item gap."""


class RestartAnalysis(SessionFailure):
    """The replacement handle is good, but earlier evidence cannot be continued."""


@dataclass
class Recovery:
    """One budget shared by every live phase of a command, even with --no-cache."""
    stamp: dict | None = None
    window: dict | None = None
    epoch: str | None = None
    attempt: dict | None = None
    exported: bool = False
    produced: list = field(default_factory=list)

    def begin(self, tool, reason):
        if self.attempt is not None:
            raise SessionFailure(f"{tool}: {reason}; recovery already attempted once for this analysis, no further retries", reason)
        self.attempt = dict(tool=tool, reason=reason, action="reattach")


class StaleEvidence(FusionError):
    """Start over; never append data from a different replay generation."""


class QueryLimit(FusionError):
    """An uncached read would exceed the walk's work limit."""


RECOVERABLE = {"SESSION_LOST", "GUI_TRANSPORT", "REPLAY_FATAL_ERROR", "NO_CAPTURE",
               "CAPTURE_NOT_FOUND", "BACKEND_CLOSED", "SERVICE_CLOSED", "MCP_DISCONNECTED"}
FATAL = RECOVERABLE | {"CAPTURE_CHANGED", "BATCH_TIMEOUT", "GUI_PROTOCOL", "CAPTURE_MISMATCH"}
UNSUPPORTED = {"UNSUPPORTED_OPERATION", "UNSUPPORTED_TOOL", "UNKNOWN_TOOL", "METHOD_NOT_FOUND"}
READS = {"tools/list", "list_draws", "get_frame_summary", "list_backend_tools", "get_capture_status",
         "get_bindings", "get_bound_textures", "get_texture_info", "get_shader_info",
         "find_draws_by_resource", "pick_pixel", "pixel_history", "probe_pixels",
         "diagnose_draw", "get_descriptor_access", "get_pipeline_state", "get_cbuffer_data", "get_buffer_contents"}


def read_only(name, args):
    if name == "call_backend_tool":
        return args.get("tool_name") == "inspect_texture_usage"
    if name == "batch_query":
        return bool(args.get("queries")) and all(
            q["tool"] != "batch_query" and read_only(q["tool"], q.get("arguments", {}))
            for q in args["queries"])
    return name in READS


def _failure(error, name=""):
    code = str(error.get("code", "")).upper() if isinstance(error, dict) else ""
    if code == "CAPTURE_CHANGED" and error.get("details") == {"gui_exited": True}:
        code = "SESSION_LOST"
    if code == "QUERY_LIMIT":
        return QueryLimit(error["message"], code)
    kind = SessionFailure if code in FATAL else StaleEvidence if code == "STALE_EVIDENCE" else FusionError
    return kind((name + ": " if name else "") + str(error)[:800], code)


def identity(path):
    stat = path.stat()
    # Keep the timestamp out of JS Number's lossy integer range.
    return dict(name=path.name, size=stat.st_size, mtime_ns=str(stat.st_mtime_ns))


def unwrap(data):
    if data.get("ok") is False:
        error = data.get("err") or data.get("error") or data
        raise _failure(error)
    return data["data"] if "ok" in data and "data" in data else data


@asynccontextmanager
async def connect(path, window_id=None, *, cache=None):
    """Do not start a connector or open a replay when all requests are cached."""
    async with AsyncExitStack() as stack:
        async def ready():
            if query.live is None:
                query.live = await stack.enter_async_context(
                    _connection(path, window_id, recovery=getattr(cache, "recovery", None)))
            return query.live

        async def request(name, **args):
            live = await ready()
            return await live(name, **args)

        query = cache.wrap(request) if cache is not None else request
        query.ready, query.live = ready, None
        query.unsupported = set()
        yield query


async def supports(query, tool, feature):
    """Discover on a cache miss only. Tool names alone do not describe an old GUI."""
    if tool in getattr(query, "unsupported", ()):
        return False
    if getattr(query, "cache", None) and getattr(query, "live", None) is None:
        query.cache.check_budget(tool)
    live = await query.ready() if hasattr(query, "ready") else getattr(query, "live", query)
    if feature not in getattr(live, "features", ()):
        return False
    return not hasattr(live, "has_tool") or await live.has_tool(tool)


def replay_epoch(query):
    live = getattr(query, "live", query)
    epoch = getattr(live, "replay_epoch", None)
    return epoch if isinstance(epoch, str) and epoch else None


async def full_evidence(query, name, target, epoch, **args):
    if epoch:
        args["expected_epoch"] = epoch
    try:
        data = unwrap(await query(name, **target, **args, view="full"))
    except FusionError as exc:
        if exc.code in UNSUPPORTED and hasattr(query, "unsupported"):
            query.unsupported.add(name)
        raise
    if (not isinstance(data, dict) or data.get("schema_version") != 1
            or data.get("event_id") != target["event_id"] or type(data.get("complete")) is not bool
            or not all(isinstance(data.get(k), list) and all(isinstance(e, dict) for e in data[k])
                       for k in ("errors", "missing"))):
        raise FusionError(f"{name}: invalid evidence envelope")
    actual = data.get("replay_epoch")
    if epoch and epoch != actual:
        raise StaleEvidence(f"{name}: replay_epoch changed", "STALE_EVIDENCE")
    if actual is not None and not isinstance(actual, str):
        raise FusionError(f"{name}: invalid replay_epoch")
    return data


def _check_reply(name, data):
    """A successful MCP response may still contain a failed bridge sub-call."""
    if not isinstance(data, dict):
        return
    inner = data.get("result", data) if name in ("get_bindings", "call_backend_tool") else data
    for part in (data, inner) if inner is not data else (data,):
        if isinstance(part, dict) and part.get("ok") is False:
            error = _failure(part.get("err") or part.get("error") or part, name)
            if isinstance(error, (SessionFailure, StaleEvidence)):
                raise error


@asynccontextmanager
async def _connection(path, window_id, *, recovery=None):
    """One caller-owned handle at a time. Only an identified replay can resume."""
    env = {k: v for k, v in os.environ.items() if k.startswith("RENDERDOC_FUSION_")}
    params = StdioServerParameters(command=sys.executable, args=["-P", "-m", "renderdoc_mcp_fusion"], env=env)
    state = recovery or Recovery()
    stamp = state.stamp or identity(path)
    key = session = catalog = None

    async with AsyncExitStack() as channel:
        async def attach():
            nonlocal session, catalog
            await channel.aclose()
            streams = await channel.enter_async_context(stdio_client(params))
            session = await channel.enter_async_context(ClientSession(*streams))
            await session.initialize()
            catalog = None

        async def request(name, **kwargs):
            try:
                if name == "tools/list":
                    return await session.list_tools()
                result = await session.call_tool(name, kwargs)
            except McpError as exc:
                if exc.error.code != CONNECTION_CLOSED:
                    raise
                raise SessionFailure(f"{name}: MCP connection lost", "MCP_DISCONNECTED") from exc
            except (ClosedResourceError, BrokenResourceError, EndOfStream, ConnectionError) as exc:
                raise SessionFailure(f"{name}: MCP connection lost", "MCP_DISCONNECTED") from exc
            try:
                body = result.structuredContent or json.loads(result.content[0].text)
            except ValueError as exc:
                raise FusionError(f"{name}: {result.content[0].text[:800]}") from exc
            if result.isError or body.get("ok") is not True:
                raise _failure(body.get("error") or body, name)
            if body.get("meta", {}).get("full_result_in_artifact"):
                asset = body["data"]
                if not asset.get("complete") or asset["format"] != "json":
                    raise FusionError(f"{name}: incomplete response")
                body["data"] = json.loads(Path(asset["artifact"]).read_text(encoding="utf-8"))
            return body

        async def acquire(*, recovering=False):
            nonlocal key
            if identity(path) != stamp:
                raise SessionFailure("Capture file changed; stopped before reopening", "CAPTURE_CHANGED")
            previous = state.window
            pinned = previous["window_id"] if previous else window_id
            target = {"window_id": pinned} if pinned else {}
            if recovering and previous:
                target = {"recover_window": previous}
            opened = await request("open_capture", capture_path=str(path), backend="gui", **target)
            key = opened["capture_id"]
            data = opened["data"]
            if (opened["backend"] != "gui" or not path.samefile(data["session"]["path"])
                    or identity(path) != stamp):
                raise SessionFailure("Unexpected capture or backend", "CAPTURE_CHANGED")
            window = opened.get("meta", {}).get("gui_window")
            epoch = data.get("replay_epoch")
            if previous and not window:
                raise SessionFailure("Lost the original GUI identity", "CAPTURE_CHANGED")
            if window and pinned and not recovering and window["window_id"] != pinned:
                raise SessionFailure("Unexpected GUI window", "CAPTURE_CHANGED")
            changed = (state.epoch and state.epoch != epoch) or (previous and window != previous)
            if recovering and (not state.epoch or not epoch):
                raise SessionFailure("Cannot continue without a verified replay_epoch", "CAPTURE_CHANGED")
            state.window, state.epoch = window, epoch
            if changed:
                if not recovering:
                    state.begin("open_capture", "REPLAY_CHANGED")
                state.attempt["action"] = "restart"
                raise RestartAnalysis("Replay changed; discard earlier evidence", "CAPTURE_CHANGED")
            query.features = frozenset(data.get("features") or ())
            query.replay_epoch = epoch

        async def release():
            nonlocal key
            handle, key = key, None
            if handle is not None:
                await request("release_capture", capture_id=handle)

        async def recover(name, failure):
            nonlocal key
            if not (state.window or window_id) or identity(path) != stamp:
                raise failure
            state.begin(name, failure.code)
            disconnected = failure.code == "MCP_DISCONNECTED"
            if disconnected:
                key = None
            else:
                try:
                    await release()
                except FusionError as exc:
                    if exc.code == "MCP_DISCONNECTED":
                        disconnected = True
                    elif exc.code not in {"CAPTURE_NOT_FOUND", "CAPTURE_CHANGED", "SESSION_LOST"}:
                        raise
            if disconnected:
                await attach()
            await acquire(recovering=True)

        async def send(name, args):
            if name == "tools/list":
                return await request(name)
            result = await request(name, capture_id=key, **args)
            if result.get("capture_id", key) != key:
                raise SessionFailure(f"{name}: capture changed", "CAPTURE_CHANGED")
            data = result["data"]
            if name == "batch_query":
                check_batch(args["queries"], data["items"])
            else:
                _check_reply(name, data)
            return data

        async def query(name, **args):
            if not read_only(name, args):
                # Even a missing reply can mean the destination was already written.
                state.exported = True
                return await send(name, args)
            try:
                return await send(name, args)
            except SessionFailure as exc:
                if (exc.code not in RECOVERABLE or not state.epoch
                        or args.get("expected_epoch", state.epoch) != state.epoch):
                    raise
                await recover(name, exc)
                return await send(name, args)

        async def has_tool(name):
            nonlocal catalog
            if catalog is None:
                catalog = {t.name for t in (await query("tools/list")).tools}
            return name in catalog

        query.has_tool = has_tool
        await attach()
        try:
            try:
                await acquire()
            except FusionError as exc:
                if not state.window or exc.code not in RECOVERABLE | {"GUI_WINDOW_NOT_FOUND", "GUI_PROCESS_UNVERIFIED"}:
                    raise
                await recover("open_capture", exc)
            yield query
        finally:
            original = sys.exc_info()[1]
            try:
                await release()
            except FusionError:
                if original is None:
                    raise


async def actions(query, start, end):
    # Pass containers can have a higher EID than their children. Never advance
    # from a full page using its last item: partition the numeric domain instead.
    stack = [(start, end)]
    rows = []
    while stack:
        low, high = stack.pop()
        page = await query("list_draws", action_types=["All"], eid_min=low, eid_max=high, limit=4000)
        items = unwrap(page)["items"]
        if page.get("meta", {}).get("truncated") or len(items) == 4000:
            if low == high or not items:
                raise FusionError(f"Incomplete action page {low}–{high}")
            pivot = min(high - 1, max(low, sorted(r["eid"] for r in items)[len(items)//2]))
            stack.extend([(pivot + 1, high), (low, pivot)])
        else:
            rows.extend(items)
    return rows


def binding_packet(result, eid, *, require_seek=False, epoch=None):
    """Check the replay, not just the EID copied from the request into the packet."""
    if not isinstance(result, dict) or result.get("binding_kind") != "actual_resources":
        raise FusionError("Bindings are declarations only")
    envelope = result.get("result")
    if not isinstance(envelope, dict):
        raise FusionError(f"Missing binding result for E{eid}")
    packet = unwrap(envelope)
    if (not isinstance(packet, dict) or packet.get("eid") != eid or packet.get("event_id", eid) != eid
            or not isinstance(packet.get("pipe"), dict) or packet["pipe"].get("eid", eid) != eid):
        raise FusionError(f"Wrong binding event for E{eid}")
    if epoch and packet.get("replay_epoch") != epoch:
        raise StaleEvidence(f"E{eid}: binding replay_epoch changed", "STALE_EVIDENCE")
    shaders = packet["pipe"].get("sh")
    shader = packet.get("shader") or {}
    if (not isinstance(shaders, dict) or not isinstance(shader, dict)
            or any(v and (not isinstance(v, dict) or not isinstance(v.get("sid"), str)
                          or not v["sid"].strip()) for v in shaders.values())
            or not isinstance(packet.get("io"), dict)
            or not isinstance(packet.get("stage_textures", {}), dict)):
        raise FusionError(f"Invalid binding packet for E{eid}")
    if shader:
        stage = shader.get("stage")
        sid = (shaders.get(stage) or {}).get("sid") if isinstance(stage, str) else None
        details = shader.get("shader") or {}
        if (not sid or shader.get("eid", eid) != eid or shader.get("shader_id", sid) != sid
                or not isinstance(details, dict) or details.get("sid", sid) != sid):
            raise FusionError(f"Conflicting shader for E{eid} {stage}")
    # The GUI remembers its own last seek, not every change to the shared
    # controller. A zero can return a self-consistent pipeline from another draw.
    meta = envelope.get("meta") or {}
    if not isinstance(meta, dict):
        raise FusionError(f"Invalid binding metadata for E{eid}")
    if require_seek or "replay_seeks" in meta:
        seeks = meta.get("replay_seeks")
        if type(seeks) is not int or seeks < 1:
            raise FusionError(f"E{eid}: unconfirmed binding replay (replay_seeks={seeks})",
                              "SKIPPED_SEEK" if type(seeks) is int and seeks == 0 else "BAD_SEEK")
    return packet


def checked_binding(item, args, *, require_seek):
    """Keep ordinary errors local; don't let a dead session or changed replay seed the cache."""
    try:
        binding_packet(unwrap(item), args["event_id"], require_seek=require_seek,
                       epoch=args.get("expected_epoch"))
    except (SessionFailure, StaleEvidence):
        raise
    except FusionError as exc:
        if item["ok"]:
            return dict(index=item["index"], tool="get_bindings", ok=False,
                        error=dict(code=exc.code or "INVALID_BINDING", message=str(exc)))
    return item


def binding_summary(result, eid, *, detailed=False):
    packet = binding_packet(result, eid)
    io = packet["io"]
    limited = [k[:-5] for k, v in io.items() if k.endswith("_meta") and v and v.get("truncated")]
    summary = dict(
        marker=packet.get("context", {}).get("marker_path", ""),
        rt=[r["rid"] for r in io.get("out_rt", [])],
        depth=(io.get("out_ds") or {}).get("rid"),
        uav=[r["rid"] for r in io.get("out_uav", [])],
        textures=[r["rid"] for r in io.get("in_tex", [])],
        shaders={s: v.get("sid") for s, v in packet["pipe"]["sh"].items() if v},
        truncated=bool(limited),
    )
    if limited or detailed:
        summary["truncated_fields"] = limited
    if not detailed and (result["result"].get("meta") or {}).get("replay_seeks"):
        # binding_packet validated the seek count. Keep that proof in a scan receipt.
        summary["replay_confirmed"] = True
    if detailed:
        if not isinstance(packet.get("counts"), dict):
            raise FusionError(f"Missing draw counts for E{eid}")
        state = packet.get("state") or {}
        summary["stage_textures"] = packet.get("stage_textures", {})
        summary.update(counts=packet["counts"], topology=(packet["pipe"].get("ia") or {}).get("topo"),
                       rasterizer=state.get("rast"), blend=state.get("blend"), next_uses=io.get("out_next", []),
                       next_complete=(io.get("out_next_meta") or {}).get("truncated") is False)
        summary["names"] = {s: v["source_name"] for s, v in packet["pipe"]["sh"].items()
                            if v and v.get("source_name")}
        summary["shader_names"] = {s: name for s, v in packet["pipe"]["sh"].items()
                                   if v and isinstance(name := v.get("resource_name") or v.get("name"), str) and name}
        if summary["depth"]:
            summary["depth_state"] = state.get("depth")
            summary["depth_meta"] = io["out_ds"].get("meta") or {}
            if state.get("stencil") is not None:
                summary["stencil_state"] = state["stencil"]
        if not io.get("out_rt_meta", {}).get("truncated"):
            summary["rt_slots"] = {str(t["slot"]): t["rid"] for t in io.get("out_rt", []) if "slot" in t}
        shader = packet.get("shader") or {}
        outputs = (shader.get("sig") or {}).get("outputs")
        if shader.get("stage") == "ps" and outputs is not None:
            summary["ps_outputs"] = [t["name"] for t in outputs]
    return summary


def groups(rows):
    """Candidate intervals only. An unknown binding is not proof of unchanged RTs."""
    candidates = []
    previous = None
    for row in rows:
        kind, eid = row["type"], row["eid"]
        bound = row.get("bound") or {}
        marker = bound.get("marker") or row.get("marker", "")
        key = (kind, marker, bound.get("rt"), bound.get("depth"), bound.get("uav"))
        if kind == "Action" and row.get("name", "").startswith("ExecuteIndirect("):
            # RenderDoc wraps each indirect command; the child carries the work.
            continue
        if kind not in ("Draw", "Dispatch"):
            previous = None
            continue
        if key != previous or "error" in row or bound.get("truncated"):
            candidates.append(dict(first=eid, last=eid, count=0, marker=marker, kind=kind))
        candidates[-1].update(last=eid, count=candidates[-1]["count"] + 1)
        previous = None if "error" in row or bound.get("truncated") else key
    return candidates


def check_batch(queries, items):
    # Reject a broken session before using or caching even its first success.
    if len(items) != len(queries):
        raise FusionError("Incomplete batch response")
    for index, (query, item) in enumerate(zip(queries, items)):
        if item["index"] != index or item["tool"] != query["tool"] or type(item["ok"]) is not bool:
            raise FusionError("Batch response does not match request")
        _check_reply(query["tool"], item if not item["ok"] else item["data"])


async def read_many(query, tool, requests):
    """Yield each request with its own result. Transport failures abort the round."""
    for start in range(0, len(requests), 16):
        chunk = requests[start:start+16]
        if len(chunk) == 1 and tool in ("list_draws", "get_bound_textures"):
            args = chunk[0]
            try:
                data = await query(tool, **args)
            except SessionFailure:
                raise
            except FusionError as exc:
                code = "QUERY_LIMIT" if isinstance(exc, QueryLimit) else exc.code or "READ_FAILED"
                yield args, dict(ok=False, error=dict(code=code, message=str(exc)))
            else:
                yield args, dict(ok=True, data=data)
            continue
        queries = [dict(tool=tool, arguments=args) for args in chunk]
        batch = await query("batch_query", queries=queries, stop_on_error=False)
        check_batch(queries, batch["items"])
        for args, item in zip(chunk, batch["items"]):
            yield args, item


async def selected_actions(query, eids, issues=None):
    requests = [dict(action_types=["All"], eid_min=eid, eid_max=eid, limit=4000) for eid in eids]
    rows = []
    async for args, item in read_many(query, "list_draws", requests):
        try:
            page = unwrap(item)
            items = unwrap(page)["items"]
        except SessionFailure:
            raise
        except FusionError as exc:
            if issues is None:
                raise
            issues[args["eid_min"]] = str(exc)[:250]
            continue
        if (page.get("meta", {}).get("truncated") or len(items) >= args["limit"]
                or any(r["eid"] != args["eid_min"] for r in items)):
            raise FusionError(f"Invalid action page for E{args['eid_min']}")
        rows.extend(items)
    return rows


async def bind_events(query, work, *, detailed=False, all_stages=False):
    rows = iter(work)
    options = {"texture_stages": "all" if all_stages else "auto"} if detailed else {}
    requests = [dict(event_id=r["eid"], **options) for r in work]
    async for args, item in read_many(query, "get_bindings", requests):
        row = next(rows)
        row.pop("bound", None)
        row.pop("error", None)
        try:
            row["bound"] = binding_summary(unwrap(item), args["event_id"], detailed=detailed)
        except SessionFailure:
            raise
        except FusionError as exc:
            row["error"] = str(exc)[:400]


def texture_stages(bound, all_stages):
    # VS bindings can fill the entire capped summary, hiding every PS input.
    if all_stages or {"in_tex", "out_uav"}.intersection(bound.get("truncated_fields", ())):
        return bound["shaders"].keys()
    return [s for s in bound["shaders"] if s in ("ps", "cs")]


def valid_stage(packet, eid, stage):
    return (isinstance(packet, dict) and (packet.get("eid"), packet.get("stage")) == (eid, stage)
            and isinstance(packet.get("textures"), list) and isinstance(packet.get("errors"), list)
            and type(packet.get("complete")) is bool)


def stage_result(eid, stage, packet=None, error=None):
    if valid_stage(packet, eid, stage):
        return packet
    return dict(eid=eid, stage=stage, textures=[], complete=False,
                errors=[str(error)[:400] if error else f"Invalid texture binding data for E{eid} {stage}"])


async def inspect_bindings(query, rows, *, all_stages=False):
    await bind_events(query, rows, detailed=True, all_stages=all_stages)
    await fill_stages(query, rows, all_stages=all_stages)


async def fill_stages(query, rows, *, all_stages=False):
    """An existing inspect receipt can already contain most of the required stages."""
    targets = {}
    for row in rows:
        bound = row.get("bound")
        if not bound:
            continue
        eid, bundled = row["eid"], bound["stage_textures"]
        bound["stage_textures"] = {}
        for stage in texture_stages(bound, all_stages):
            # Older bridges and cached scan entries only carry the base packet.
            # Preserve an explicit partial result rather than hiding its errors.
            if stage in bundled:
                bound["stage_textures"][stage] = stage_result(eid, stage, bundled[stage])
            else:
                targets.setdefault((eid, stage), []).append(bound)
    requests = [dict(event_id=eid, stage=stage) for eid, stage in targets]
    async for args, item in read_many(query, "get_bound_textures", requests):
        eid, stage = args["event_id"], args["stage"]
        try:
            packet = stage_result(eid, stage, unwrap(unwrap(item)))
        except SessionFailure:
            raise
        except FusionError as exc:
            packet = stage_result(eid, stage, error=exc)
        for bound in targets[eid, stage]:
            bound["stage_textures"][stage] = packet


async def scan(query, args):
    summary = await query("get_frame_summary", limit=1000)
    rows = await actions(query, args.start, args.end)
    if args.bindings:
        # A scan needs candidate groups, not a confirmed shader identity.
        reader = getattr(query, "scan_bindings", query)
        await bind_events(reader, [r for r in rows if r["type"] in ("Draw", "Dispatch")])
    data = unwrap(summary)
    return dict(api=data["api"], passes=data["passes"],
                passes_truncated=bool(summary.get("meta", {}).get("truncated")),
                event_scope=[args.start, args.end], bindings_requested=args.bindings,
                candidates=groups(rows), actions=rows)


async def check_view(query, eid, rid):
    if type(eid) is not int or eid <= 0 or not isinstance(rid, str) or not rid:
        raise ValueError("Expected a positive eid and exact resource ID string")
    info = unwrap(await query("get_texture_info", resource_id=rid))
    if info["rid"] != rid:
        raise FusionError(f"Texture mismatch at {eid}")
    return info


def samples(selection, width, height):
    if (selection.get("schema") != "rdc-mark/1" or selection.get("origin") != "top-left"
            or [selection.get(k) for k in ("mip", "slice", "sample")] != [0, 0, 0]
            or type(selection.get("flipY")) is not bool
            or selection.get("channel", "RGB") not in ("RGB", "R", "G", "B", "A")
            or (selection.get("width"), selection.get("height")) != (width, height)):
        raise ValueError("Mark view does not match this texture / subresource")
    marks = selection["marks"]
    if not isinstance(marks, list) or not 1 <= len(marks) <= 12:
        raise ValueError("Expected 1–12 marks")
    for mark in marks:
        tool, points = mark["tool"], mark["points"]
        if tool not in ("pen", "arrow", "ellipse", "point") or not isinstance(points, list):
            raise ValueError("Invalid tool or points")
        if not 1 <= len(points) <= 2048 or (tool != "pen" and len(points) != (1 if tool == "point" else 2)):
            raise ValueError("Invalid stroke length")
        for u, v in points:
            if not all(type(n) in (float, int) and 0 <= n <= 1 for n in (u, v)):
                raise ValueError("Mark coordinates must be normalized")
        if tool in ("point", "arrow"):
            u, v = points[-1]
        else:
            u, v = [(min(c) + max(c)) / 2 for c in zip(*points)]
        x, y = min(width - 1, math.floor(u * width)), min(height - 1, math.floor(v * height))
        yield x, height - 1 - y if selection["flipY"] else y


def check_usage(args, page):
    rid = args["resource_id"]
    if page["rid"] != rid or any(not args.get("after_eid", 0) < r["eid"] <= args["eid_max"]
                                 for r in page["items"]):
        raise FusionError(f"Unexpected usage page for {rid}")
    cursor = page.get("next_after_eid")
    if cursor is not None and (not page["items"] or cursor != max(r["eid"] for r in page["items"])):
        raise FusionError(f"Usage cursor did not follow the last event for {rid}")


def timeline_mode(catalog):
    tool = next((t for t in catalog["tools"] if t["name"] == "inspect_texture_usage"), None)
    if not tool:
        return None
    props = (tool.get("inputSchema") or {}).get("properties") or {}
    return "offset" if "timeline_only" in props else "eid"


def timeline_cursor(args, raw):
    """Validate one native page; the bridge, not the advertised schema, determines its cursor."""
    rid, start, end = args["rid"], args["eid_min"], args["eid_max"]
    page = unwrap(raw) if isinstance(raw, dict) else None
    if not isinstance(page, dict):
        raise FusionError(f"Missing native timeline data for {rid}")
    rows, meta = page.get("items"), raw.get("meta") or {}
    if (page.get("rid") != rid or not isinstance(rows, list) or len(rows) > args["limit"]
            or any(not isinstance(u, dict) or type(u.get("eid")) is not int or not start <= u["eid"] <= end
                   or not isinstance(u.get("usage"), str) or not isinstance(u.get("type"), str) for u in rows)
            or any(a["eid"] > b["eid"] for a, b in zip(rows, rows[1:]))):
        raise FusionError(f"Invalid usage timeline for {rid}")
    truncated, count = meta.get("truncated"), meta.get("count")
    # Fusion counts the EID range, not the capture's total_count. A page-only
    # count does not establish completeness; always check the cursor as well.
    received = args.get("offset", 0) + len(rows)
    if count is not None and count != len(rows):
        if type(count) is not int or count < received or truncated is False and count != received:
            raise FusionError(f"Inconsistent timeline count for {rid}")
    if "next_offset" in page:
        offset, cursor = args.get("offset", 0), page["next_offset"]
        if (page.get("offset", offset) != offset or page.get("complete") is not (cursor is None)
                or truncated is not (cursor is not None)
                or cursor is not None and (not args.get("timeline_only") or not rows
                                           or type(cursor) is not int or cursor != received)):
            raise FusionError(f"Invalid timeline cursor for {rid}")
        return None if cursor is None else dict(args, offset=cursor)
    if args.get("offset", 0):
        raise FusionError(f"Missing timeline continuation for {rid}")
    if truncated is False or (truncated is None and meta.get("count") == len(rows)):
        if page.get("complete") is not False:
            return None
    if not truncated or not rows or rows[-1]["eid"] <= start:
        raise FusionError(f"Incomplete usage at E{start} for {rid}")
    # Old bridges split by EID. Repeat the whole last event, never skip its tail.
    return dict(rid=rid, eid_min=rows[-1]["eid"], eid_max=end, limit=args["limit"])


async def usage_pages(query, limits):
    """Batch independent resources; a continuation depends on its own last page."""
    pending = [dict(resource_id=rid, eid_max=end, limit=128) for rid, end in limits.items() if end]
    results, issues = {}, {}
    while pending:
        requests, pending = pending, []
        async for args, item in read_many(query, "find_draws_by_resource", requests):
            rid = args["resource_id"]
            try:
                page = unwrap(unwrap(item))
                check_usage(args, page)
            except SessionFailure:
                raise
            except FusionError as exc:
                results.pop(rid, None)
                issues[rid] = str(exc)[:250]
                continue
            result = results.setdefault(rid, dict(page, items=[]))
            result["items"].extend(page["items"])
            cursor = page.get("next_after_eid")
            result.update(count=len(result["items"]), next_after_eid=cursor,
                          complete=page.get("complete") is True and cursor is None)
            if cursor is not None:
                pending.append(dict(args, after_eid=cursor))
    return results, issues


async def resource_draws(query, rid, end):
    results, issues = await usage_pages(query, {rid: end})
    if rid in issues:
        raise FusionError(issues[rid])
    return results[rid]


async def _history(query, target, first=None):
    """Keep completed pages usable if a continuation fails. Never silently skip a page."""
    history = None
    offset = 0
    while True:
        try:
            page = first if first is not None and offset == 0 else unwrap(
                await query("pixel_history", **target, offset=offset))
        except SessionFailure:
            raise
        except FusionError as exc:
            if not history:
                raise
            history.update(complete=False, continuation_error=str(exc)[:250])
            return history
        if ((page["rid"], page["x"], page["y"]) != (target["resource_id"], target["x"], target["y"])
                or page.get("offset", offset) != offset):
            raise ValueError("Pixel history page does not match the requested point")
        if history is None:
            history = dict(page, items=[], offset=0)
        elif history.get("total") != page.get("total"):
            raise ValueError("Pixel history changed between pages")
        history["items"].extend(page["items"])
        cursor = page.get("next_offset")
        history.update(next_offset=cursor, count=len(history["items"]))
        if cursor is None:
            history["complete"] = (page.get("complete", True) and
                                   history.get("total", history["count"]) == history["count"])
            return history
        if not page["items"] or cursor != history["count"]:
            raise ValueError("Invalid pixel history pagination")
        offset = cursor


async def trace(query, selection, points=(), *, image_loader=None):
    from probes import trace_rounds

    eid, rid = selection["eid"], selection["rid"]
    info = await check_view(query, eid, rid)
    if not await actions(query, eid, eid):
        raise ValueError(f"Unknown observation EID {eid}")
    if info.get("ms_samples", 1) > 1:
        raise ValueError("A resolved PNG is not an individual MSAA sample")
    list(samples(selection, info["width"], info["height"]))
    for x, y in points:
        if not (0 <= x < info["width"] and 0 <= y < info["height"]):
            raise ValueError(f"Point outside original texture: ({x}, {y})")
    target = dict(event_id=eid, resource_id=rid, mip=0, slice_index=0, sample=0)
    result = dict(selection=selection, texture=info, samples=[])
    try:
        result["usage"] = await resource_draws(query, rid, eid)
    except SessionFailure:
        raise
    except FusionError as exc:
        result["usage_error"] = str(exc)

    image = None
    if image_loader and any(m["tool"] in ("ellipse", "pen") for m in selection["marks"]):
        try:
            image = await image_loader(eid, rid, info)
        except SessionFailure:
            raise
        except (FusionError, OSError) as exc:
            result["image_error"] = str(exc)[:250]
    try:
        result.update(await trace_rounds(query, target, info, selection, points, image))
    finally:
        if image is not None:
            image.close()
    result["complete"] = not result.get("usage_error") and result["usage"].get("complete") is True and all(
        "pick_pixel" in p and p["complete"] and not p["conflicts"] for p in result["samples"])
    return result
