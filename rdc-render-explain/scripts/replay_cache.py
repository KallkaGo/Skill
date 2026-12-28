"""Per-task cache of reproducible Fusion responses. Never persist a replay handle."""
import json
import secrets
import sqlite3
import time
from collections import Counter
from contextlib import contextmanager
from functools import partial
from pathlib import Path

from fusion import (FusionError, QueryLimit, Recovery, SessionFailure, StaleEvidence,
                    binding_packet, check_batch, check_usage, checked_binding,
                    replay_epoch, supports, timeline_cursor, timeline_mode, unwrap, valid_stage)

READS = {"list_backend_tools", "list_draws", "get_bindings", "get_bound_textures", "get_texture_info",
         "get_shader_info", "get_buffer_contents", "pick_pixel", "pixel_history", "find_draws_by_resource"}

# Leave room for a row header within eight 32 KiB pages. Blocks are immutable:
# any event can reference them directly without replaying a chain of deltas.
BLOCK_SIZE = 255 * 1024
BLOCK_INDEX = "texture_blocks:1"


def texture_key(args):
    return {k: v for k, v in args.items() if k not in ("output_path", "compute_hash")}


def cacheable(name, args):
    return name in READS or (name == "call_backend_tool" and args.get("tool_name") == "inspect_texture_usage")


async def export_group(query, eid, fmt, targets):
    """Use the existing per-file cache before probing the live GUI for batch support."""
    cache = getattr(query, "cache", None)
    pending = []
    for rid, path in targets:
        item = dict(resource_id=rid, format=fmt, output_path=str(path.absolute()))
        if cache and cache.contains("export_texture", dict(event_id=eid, resource_id=rid, format=fmt)):
            await query("export_texture", event_id=eid, **item, compute_hash=False)
        else:
            pending.append(item)
    batched = len(pending) > 1 and await supports(query, "export_textures", "export_textures_v1")
    for start in range(0, len(pending), 8):
        group = pending[start:start+8]
        if batched and len(group) > 1:
            # An export is not a read: never retry after a missing or malformed reply.
            result = unwrap(await query("export_textures", event_id=eid, items=group))
            images = result.get("items") if isinstance(result, dict) else None
            if not isinstance(images, list) or len(images) != len(group):
                raise FusionError(f"E{eid}: incomplete export_textures response")
            for item, image in zip(group, images):
                path = Path(item["output_path"])
                if (not isinstance(image, dict) or image.get("error") or image.get("format") != fmt
                        or image.get("rid") != item["resource_id"] or not image.get("path")
                        or not path.is_file() or not path.stat().st_size or not path.samefile(image["path"])):
                    raise FusionError(f"E{eid}: wrong {fmt} export for {item['resource_id']}")
            if cache and cache.db is not None:
                cache.save_textures(eid, group)
        else:
            for item in group:
                image = unwrap(await query("export_texture", event_id=eid, **item, compute_hash=False))
                path = Path(item["output_path"])
                if not path.is_file() or not path.samefile(image["path"]) or image.get("rid") != item["resource_id"]:
                    raise ValueError(f"E{eid}: wrong image for {item['resource_id']}")


class ReplayCache:
    def __init__(self, directory, capture, stamp):
        self.scope = json.dumps([1, str(capture), stamp], sort_keys=True)
        self.recovery = Recovery(stamp=stamp)
        self.generation = None
        self.hits = Counter()
        self.fresh = Counter()
        self.requests = 0
        self.wait_ns = Counter()
        self.texture_batches = Counter()
        self.texture_bytes = Counter()
        self._last_blocks = {}
        self.query_limit = None
        self.query_start = 0
        self.skipped = Counter()
        self.db = None
        if directory is not None:
            directory.mkdir(parents=True, exist_ok=True)
            file = directory / ".rdc-cache.sqlite"
            if file.is_symlink():
                raise ValueError("Refusing a linked task cache")
            new = not file.exists()
            self.db = sqlite3.connect(file)
            self.db.execute("PRAGMA trusted_schema=OFF")
            if new:
                # Large PNG/DDS blobs otherwise cost thousands of 4 KiB page reads.
                self.db.execute("PRAGMA page_size=32768")
            self.db.execute("CREATE TABLE IF NOT EXISTS records (scope TEXT, key TEXT, value BLOB, "
                            "PRIMARY KEY(scope, key)) WITHOUT ROWID")
            self.db.execute("CREATE TABLE IF NOT EXISTS texture_blocks (id INTEGER PRIMARY KEY, "
                            "scope TEXT, rid TEXT, data BLOB NOT NULL)")
            generation = self._read("active_generation", {})
            if generation is not None:
                if type(generation) is not int or generation < 1:
                    raise ValueError("Invalid replay cache generation")
                self.generation = generation
                self.scope += f":{generation}"

    def restart(self):
        # Switch namespaces, not just the connection. Earlier pages, images and
        # shader reconstructions have already been committed individually.
        if self.generation:
            self.scope = self.scope.rsplit(":", 1)[0]
        self.generation = secrets.randbits(63) + 1
        self.put("active_generation", {}, self.generation)
        self.scope += f":{self.generation}"
        self.recovery.attempt["discarded_requests"] = self.requests
        self.requests = 0
        self.hits.clear()
        self.fresh.clear()
        self.wait_ns.clear()
        self.texture_batches.clear()
        self.texture_bytes.clear()
        self._last_blocks.clear()
        self.query_limit = None
        self.query_start = 0
        self.skipped.clear()

    def close(self):
        if self.db is not None:
            self.db.close()

    def _key(self, kind, params, *, legacy=False):
        if kind == "list_backend_tools":
            kind = "list_backend_tools:timeline_only"
        if kind == "get_bindings" and "texture_stages" in params:
            params = {k: v for k, v in params.items() if k != "texture_stages"}
        if not legacy and kind in ("get_bindings", "get_bound_textures"):
            kind += ":2"
        return self.scope, json.dumps([kind, params], sort_keys=True, separators=(",", ":"))

    def contains(self, kind, params):
        # Don't hydrate a full DDS blob just to decide which exports are required.
        if kind == "export_texture" and self.contains(BLOCK_INDEX, params):
            return True
        return self.db is not None and self.db.execute(
            "SELECT 1 FROM records WHERE scope=? AND key=?", self._key(kind, params)).fetchone() is not None

    def save_textures(self, eid, items):
        """Commit one validated export batch. Retain only block IDs between events."""
        latest = {}
        sizes = Counter()
        with self.db:
            for item in items:
                rid, fmt = item["resource_id"], item.get("format")
                params = dict(texture_key(item), event_id=eid)
                previous = self._last_blocks.get((rid, fmt), ())
                ids = []
                length = 0
                with Path(item["output_path"]).open("rb") as src:
                    while data := src.read(BLOCK_SIZE):
                        length += len(data)
                        i = len(ids)
                        if i < len(previous) and self.db.execute(
                                "SELECT 1 FROM texture_blocks WHERE id=? AND data=?",
                                (previous[i], data)).fetchone():
                            ids.append(previous[i])
                            sizes["shared"] += len(data)
                        else:
                            ids.append(self.db.execute(
                                "INSERT INTO texture_blocks(scope,rid,data) VALUES (?,?,?)",
                                (self.scope, rid, data)).lastrowid)
                if not length:
                    raise FusionError(f"E{eid}: empty {fmt} export for {rid}")
                self.db.execute("INSERT OR REPLACE INTO records VALUES (?, ?, ?)",
                                (*self._key(BLOCK_INDEX, params), json.dumps([length, ids])))
                latest[rid, fmt] = tuple(ids)
                sizes["raw"] += length
        self._last_blocks.update(latest)
        self.texture_bytes.update(sizes)

    def _blocks(self, params, index):
        remaining, ids = index
        for row in ids:
            hit = self.db.execute("SELECT data FROM texture_blocks WHERE id=? AND scope=? AND rid=?",
                                  (row, self.scope, params["resource_id"])).fetchone()
            if not hit or len(hit[0]) != min(BLOCK_SIZE, remaining):
                raise ValueError("Missing or invalid cached texture block")
            remaining -= len(hit[0])
            yield hit[0]
        if remaining or not ids:
            raise ValueError("Incomplete cached texture")

    def _texture(self, params):
        index = self._read(BLOCK_INDEX, params)
        if index is not None:
            return self._blocks(params, index)
        # Existing tasks store each entire file under its original key.
        data = self._read("export_texture", params)
        return (data,) if data is not None else None

    def restore_texture(self, params, dest):
        chunks = self._texture(params)
        if chunks is None:
            return False
        fp = dest.open("xb")
        try:
            with fp:
                fp.writelines(chunks)
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        self.hits["export_texture"] += 1
        return True

    def png_identity(self, eid, rid):
        index = self._read(BLOCK_INDEX, dict(event_id=eid, resource_id=rid, format="PNG"))
        return tuple(index[1]) if index else None

    def _read(self, kind, params, *, legacy=False):
        if self.db is None:
            return None
        hit = self.db.execute("SELECT value FROM records WHERE scope=? AND key=?",
                              self._key(kind, params, legacy=legacy)).fetchone()
        if hit:
            return hit[0] if kind == "export_texture" else json.loads(hit[0])
        return None

    def get(self, kind, params):
        if kind == "export_texture":
            chunks = self._texture(params)
            value = b"".join(chunks) if chunks is not None else None
        else:
            value = self._read(kind, params)
        if value is None and self.db is not None and kind in ("get_bindings", "get_bound_textures"):
            # V1 split the packet before checking the seek. Never adopt a stage
            # without its original, independently confirmed base packet.
            eid = params["event_id"]
            base = self._read("get_bindings", dict(event_id=eid), legacy=True)
            if base is not None:
                try:
                    binding_packet(base, eid, require_seek=True)
                except FusionError:
                    return None
                value = base if kind == "get_bindings" else self._read(kind, params, legacy=True)
        if value is not None:
            self.hits[kind] += 1
        return value

    def skipped_binding(self, row):
        """Old JSON has no seek metadata. Match the bad packet, not every receipt for that EID."""
        bound = row.get("bound")
        if not bound or self.db is None:
            return False
        args = dict(event_id=row["eid"])
        old = self._read("get_bindings", args, legacy=True)
        result = (old or {}).get("result", {})
        if result.get("meta", {}).get("replay_seeks") != 0:
            return False

        def matches(packet):
            shaders = {s: v.get("sid") for s, v in packet["pipe"]["sh"].items() if v}
            return (bound.get("shaders") == shaders and
                    bound.get("textures", []) == [t["rid"] for t in packet["io"].get("in_tex", [])])

        if not matches(unwrap(result)):
            return False
        # A skipped seek can also have been benign and later confirmed.
        current = self._read("get_bindings", args)
        return current is None or not matches(unwrap(current["result"]))

    def put(self, kind, params, value):
        if self.db is None:
            return
        if kind != "export_texture":
            value = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        # Commit each page so a failed continuation does not discard its prefix.
        with self.db:
            if kind == "export_texture":
                self.db.execute("DELETE FROM records WHERE scope=? AND key=?", self._key(BLOCK_INDEX, params))
            self.db.execute("INSERT OR REPLACE INTO records VALUES (?, ?, ?)",
                            (*self._key(kind, params), value))

    def invalidate(self, kind, params):
        if self.db is not None:
            with self.db:
                if kind == "export_texture":
                    self.db.execute("DELETE FROM records WHERE scope=? AND key=?", self._key(BLOCK_INDEX, params))
                self.db.execute("DELETE FROM records WHERE scope=? AND key=?", self._key(kind, params))

    def stats(self):
        return dict(enabled=self.db is not None, requests=self.requests, hits=sum(self.hits.values()),
                    texture_batches=dict(self.texture_batches),
                    texture_bytes=dict(self.texture_bytes),
                    reused=dict(self.hits), fetched=dict(self.fresh),
                    wait_ms={k: round(v / 1_000_000, 1) for k, v in self.wait_ns.most_common()})

    def work(self):
        return dict(limit=self.query_limit, spent=self.fresh.total() - self.query_start, limited=bool(self.skipped),
                    skipped=dict(self.skipped))

    @contextmanager
    def source_budget(self, limit):
        """Cap source discovery, not the report's index, images or shaders."""
        prior = self.query_limit, self.query_start, self.skipped
        self.query_limit, self.query_start, self.skipped = limit, self.fresh.total(), Counter()
        try:
            yield
        finally:
            self.query_limit, self.query_start, self.skipped = prior

    @contextmanager
    def remaining_budget(self, budget):
        """Resume one report's budget after unmetered image planning."""
        with self.source_budget(budget["limit"] - budget["spent"]):
            try:
                yield
            finally:
                work = self.work()
                budget["spent"] += work["spent"]
                if work["limited"]:
                    budget["limited"] = True
                    budget["skipped"] = dict(Counter(budget["skipped"]) + Counter(work["skipped"]))

    def check_budget(self, key, cost=1, *, reserve=0):
        if self.query_limit is not None and self.fresh.total() - self.query_start + cost + reserve > self.query_limit:
            self.skipped[key] += cost
            raise QueryLimit(f"达到回溯查询上限 {self.query_limit}，未查 {key}（--max-queries）")

    def _charge(self, name, args, *, reserve=0):
        key = args["tool_name"] if name == "call_backend_tool" else name
        cost = len(args["points"]) if self.query_limit is not None and name == "probe_pixels" else 1
        if name == "export_textures":
            key, cost = "export_texture", len(args["items"])
        self.check_budget(key, cost, reserve=reserve)
        self.fresh[key] += cost
        if name == "export_textures":
            self.texture_batches[f"{args['items'][0]['format']}:{cost}"] += 1

    def _remember(self, name, args, value, *, scan=False):
        if self.db is None or not isinstance(value, dict) or value.get("ok") is False:
            return
        obj = unwrap(value)
        # A running old GUI can outlive an upgrade. Re-probe negative results
        # on the next walk, but let a fully supported warm walk stay offline.
        if name == "list_backend_tools" and timeline_mode(obj) != "offset":
            return
        if name == "get_bindings":
            try:
                packet = binding_packet(obj, args["event_id"])
            except FusionError:
                return
            # A bare scan can echo the requested EID without positioning the
            # replay. Never promote that packet (or its stages) to evidence.
            if scan and "replay_seeks" not in (obj["result"].get("meta") or {}):
                self.put("scan_bindings", args, value)
                return
            # Never persist an incomplete stage; the next inspect retries only gaps.
            if "stage_textures" in packet:
                base = packet.copy()
                stages = base.pop("stage_textures")
                for stage, data in stages.items():
                    if valid_stage(data, packet["eid"], stage):
                        self._remember("get_bound_textures", dict(event_id=packet["eid"], stage=stage),
                                       dict(ok=True, data=data))
                result = dict(obj["result"], data=base) if "ok" in obj["result"] else base
                value = dict(obj, result=result)
        if name == "get_bound_textures":
            if not valid_stage(obj, args["event_id"], args["stage"]) or not obj["complete"] or obj["errors"]:
                return
        if name == "list_draws" and (value.get("meta", {}).get("truncated") or
                any(not args["eid_min"] <= r["eid"] <= args["eid_max"] for r in obj["items"])):
            return
        if name == "pixel_history":
            count = args.get("offset", 0) + len(obj["items"])
            if obj.get("continuation_error") or obj.get("offset", args.get("offset", 0)) != args.get("offset", 0):
                return
            if obj.get("next_offset") is None:
                if obj.get("complete") is False or obj.get("total", count) != count:
                    return
            elif not obj["items"] or obj["next_offset"] != count:
                return
        if name == "find_draws_by_resource":
            if not obj.get("complete") and not obj.get("next_after_eid"):
                return
            try:
                check_usage(args, obj)
            except FusionError:
                return
        if name == "call_backend_tool":
            try:
                timeline_cursor(args["arguments"], value)
            except FusionError:
                return
            if args["arguments"].get("timeline_only") and "next_offset" not in obj:
                return
        self.put(name, args, value)

    async def _fetch(self, request, queries):
        self.requests += 1
        batch = await request("batch_query", queries=queries, stop_on_error=False)
        check_batch(queries, batch["items"])
        return batch["items"]

    async def _constant_batch(self, request, queries, live):
        # Neither reflect nor get_buffer_contents forces a seek. Re-sync the
        # GUI's remembered EID with the controller before the first fresh item.
        features = getattr(live, "features", None)
        if features is None:
            return await self._fetch(request, queries)
        eid = queries[0]["arguments"]["event_id"]
        args = dict(event_id=eid, texture_stages="auto")
        if "views_v1" in features:
            args = dict(event_id=eid, fields=["pipe"])
            if epoch := replay_epoch(live):
                args["expected_epoch"] = epoch
        try:
            self._charge("constant_seek", args)
            guard, *items = await self._fetch(request, [dict(tool="get_bindings", arguments=args), *queries])
            answer = unwrap(guard)
            result = answer.get("result") if isinstance(answer, dict) else None
            if not isinstance(result, dict):
                raise FusionError(f"E{eid}: missing constant replay result")
            packet = unwrap(result)
            seeks = (result.get("meta") or {}).get("replay_seeks")
            if (not isinstance(packet, dict) or type(seeks) is not int or seeks < 1 or packet.get("eid") != eid
                    or not isinstance(packet.get("pipe"), dict)):
                raise FusionError(f"E{eid}: unconfirmed constant replay")
            if "expected_epoch" in args and packet.get("replay_epoch") != args["expected_epoch"]:
                raise StaleEvidence("Constant replay changed", "STALE_EVIDENCE")
        except (SessionFailure, StaleEvidence):
            raise
        except FusionError as exc:
            code = "QUERY_LIMIT" if isinstance(exc, QueryLimit) else "UNCONFIRMED_SEEK"
            return [dict(ok=False, tool=q["tool"], error=dict(code=code, message=str(exc))) for q in queries]
        return items

    async def _bindings(self, request, queries, live):
        # Only bundled reads report seeks by default. The GUI's full view
        # forces positioning for shader lookups without stage textures.
        features = getattr(live, "features", None)
        force = {}
        if features and "views_v1" in features:
            force = dict(view="full")
            epoch = replay_epoch(live)
            if epoch:
                force["expected_epoch"] = epoch
        if features is not None:
            # Pre-views windows only expose the counter with texture_stages.
            bare = force or dict(texture_stages="auto")
            queries = [q if "texture_stages" in q["arguments"] else
                       dict(q, arguments=dict(q["arguments"], **bare)) for q in queries]
        rows = await self._fetch(request, queries)
        items = [checked_binding(row, q["arguments"], require_seek=bool(force)) for q, row in zip(queries, rows)]
        retry = {}
        for i, (q, item) in enumerate(zip(queries, items)):
            args = q["arguments"]
            if item["ok"] or item["error"].get("code") != "SKIPPED_SEEK" or "view" in args:
                continue
            # On older windows only a later draw in the batch can have moved
            # the controller. Never retry the same skipped seek in a loop.
            if not force and not any(r["ok"] for r in items[i+1:]):
                continue
            try:
                self._charge("get_bindings_retry", args)
            except QueryLimit as exc:
                items[i] = dict(item, error=dict(code="QUERY_LIMIT", message=str(exc)))
            else:
                retry[i] = dict(q, arguments=dict(args, **force))
        if retry:
            repaired = await self._fetch(request, list(retry.values()))
            for (i, q), item in zip(retry.items(), repaired):
                items[i] = dict(checked_binding(item, q["arguments"], require_seek=True), index=i)
        return items

    async def _batch(self, request, queries, query, *, scan=False):
        """Cache individual reads independently of batch size, order and pagination."""
        result = [None] * len(queries)
        todo = []
        constants = all(q["tool"] == "get_buffer_contents" or
                        q["tool"] == "get_shader_info" and q["arguments"].get("mode") == "reflect" for q in queries)
        reserve = int(constants and (hasattr(query, "ready") or hasattr(query.live, "features")))
        for i, q in enumerate(queries):
            item = self.get(q["tool"], q["arguments"])
            if scan and item is None:
                item = self.get("scan_bindings", q["arguments"])
            if item is None:
                try:
                    self._charge(q["tool"], q["arguments"], reserve=reserve)
                except QueryLimit as exc:
                    result[i] = dict(index=i, tool=q["tool"], ok=False,
                                     error=dict(code="QUERY_LIMIT", message=str(exc)))
                else:
                    todo.append(i)
            else:
                result[i] = dict(index=i, tool=q["tool"], ok=True, data=item)
        if todo:
            fresh = [queries[i] for i in todo]
            if not scan and all(q["tool"] == "get_bindings" for q in fresh):
                live = await query.ready() if hasattr(query, "ready") else query.live
                items = await self._bindings(request, fresh, live)
            elif constants:
                live = await query.ready() if hasattr(query, "ready") else query.live
                items = await self._constant_batch(request, fresh, live)
            else:
                items = await self._fetch(request, fresh)
            for i, row in zip(todo, items):
                result[i] = dict(row, index=i)
                if row.get("ok"):
                    self._remember(queries[i]["tool"], queries[i]["arguments"], row["data"], scan=scan)
        return dict(items=result)

    def wrap(self, request):
        async def timed(name, **args):
            label = name
            if name == "export_texture" and args.get("format"):
                label += ":" + args["format"]
            elif name == "export_textures":
                label = "export_texture:" + args["items"][0]["format"]
            elif name == "batch_query":
                tools = {q["arguments"].get("tool_name", q["tool"]) for q in args["queries"]}
                label += ":" + (next(iter(tools)) if len(tools) == 1 else "mixed")
            elif name == "call_backend_tool":
                label = args["tool_name"]
            start = time.perf_counter_ns()
            try:
                return await request(name, **args)
            finally:
                self.wait_ns[label] += time.perf_counter_ns() - start

        async def query(name, *, _scan=False, **args):
            if (name == "batch_query" and args.get("stop_on_error") is False
                    and all(cacheable(q["tool"], q["arguments"]) for q in args["queries"])):
                return await self._batch(timed, args["queries"], query, scan=_scan)
            save = cacheable(name, args)
            if name == "export_texture":
                dest = Path(args["output_path"])
                key = texture_key(args)
                if self.restore_texture(key, dest):
                    return dict(path=str(dest), rid=args["resource_id"])
            elif save:
                data = self.get(name, args)
                if data is not None:
                    return data
            self._charge(name, args)
            self.requests += 1
            data = await timed(name, **args)
            if save:
                self._remember(name, args, data)
            elif name == "export_texture" and self.db is not None:
                image = unwrap(data)
                if not dest.samefile(image["path"]) or image["rid"] != args["resource_id"]:
                    raise FusionError("Texture export does not match request")
                self.save_textures(args["event_id"], [args])
            return data
        query.cache = self
        query.live = request
        query.scan_bindings = partial(query, _scan=True)
        return query
