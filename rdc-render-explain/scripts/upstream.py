"""Small, demand-driven upstream walks. Discovery is deliberately separate from proof."""
from collections import Counter

from language import tr
from contributions import follow, known_outputs
from fusion import (FusionError, SessionFailure, inspect_bindings, read_many, selected_actions, texture_stages,
                    timeline_cursor, timeline_mode, unwrap)
from pixels import group_fragments

COPY = {"CopyDst": "CopySrc", "ResolveDst": "ResolveSrc"}
BARRIERS = {"Clear", "Discard", "CPUWrite", "GenMips"}


async def usage_timelines(query, limits, *, offsets):
    """One request per distinct RID and page. A failed RID cannot complete another's timeline."""
    pending = [dict(rid=rid, eid_min=1, eid_max=end, limit=128,
                    **({"timeline_only": True, "offset": 0} if offsets else {}))
               for rid, end in limits.items()]
    histories = {rid: [] for rid in limits}
    errors, totals = {}, {}
    while pending:
        requests = [dict(tool_name="inspect_texture_usage", arguments=a) for a in pending]
        pending = []
        async for request, item in read_many(query, "call_backend_tool", requests):
            args = request["arguments"]
            rid = args["rid"]
            uses = histories[rid]
            try:
                raw = unwrap(item)
                cursor = timeline_cursor(args, raw)
                page = unwrap(raw)
                rows = page["items"]
                if uses and rows and rows[0]["eid"] < uses[-1]["eid"]:
                    raise FusionError(f"Out-of-order usage timeline for {rid}")
                if "next_offset" in page:
                    count = (raw.get("meta") or {}).get("count")
                    if count is not None and count > len(rows):
                        if totals.setdefault(rid, count) != count:
                            raise FusionError(f"Changed timeline count for {rid}")
                    if rid in totals and cursor is None and len(uses) + len(rows) != totals[rid]:
                        raise FusionError(f"Short timeline for {rid}")
            except SessionFailure:
                raise
            except FusionError as exc:
                errors[rid] = str(exc)[:250]
                continue
            if cursor:
                pending.append(cursor)
                if "offset" not in cursor:
                    rows = [u for u in rows if u["eid"] < cursor["eid_min"]]
            for u in rows:
                entry = {k: u[k] for k in ("eid", "type", "view", "version_eid") if k in u}
                entry["usage"] = u["usage"].split(".")[-1]
                uses.append(entry)
    return {rid: (end, histories[rid], errors.get(rid)) for rid, end in limits.items()}


def sample_writers(traces, rid, end, depth, *, target=False, aspects=()):
    """Prefer the latest actual change on each distinct sampled path, not the latest bound RT."""
    weights = Counter()
    for trace in traces.values():
        if trace["rid"] != rid or trace["end"] < end:
            continue
        keys = (aspects or ("depth", "stencil")) if depth else ("color",)
        if not depth and not target and trace.get("info", {}).get("format", "").startswith(("D16", "D24", "D32")):
            keys = ("depth",)
        for point in trace["points"].values():
            if not point["complete"] or point.get("conflicts"):
                continue
            events = group_fragments(point)
            # An attachment is shared across the frame. Only a fragment at the
            # consumer can connect this coordinate to its test or blend. SRV
            # reads, in contrast, need not appear in the texture's pixel history.
            if (depth or target) and end not in events:
                continue
            for key in keys:
                candidates = [e for e in point["changes"].get(key, ()) if e < end]
                if candidates:
                    weights[candidates[-1]] += 1
            direct = [e for e, batch in events.items()
                      if e < end and any(f.get("directShaderWrite") for f in batch)]
            if direct:
                weights[direct[-1]] += 1
    return weights


def branch_writers(traces, row, rid, node=None):
    b = row["bound"]
    aspects = {f["use"] for f in (node or {}).get("focusSources", ()) if f["rid"] == rid}
    return sample_writers(traces, rid, row["eid"], rid == b.get("depth"),
                          target=rid in b["rt"], aspects=aspects & {"depth", "stencil"})


def needs_detail(row, all_stages=False):
    bound = row.get("bound", {})
    stages = bound.get("stage_textures")
    return (stages is None or any(not p["complete"] or p.get("errors") for p in stages.values())
            or any(s not in stages for s in texture_stages(bound, all_stages))
            or all_stages and "rasterizer" not in bound)


def prior_writes(history, eid):
    # Never let an additional use of the same EID overwrite a copy/reset boundary.
    writes = {}
    for entry in history:
        origin, usage = entry["eid"], entry["usage"]
        if origin >= eid or usage.endswith("Barrier"):
            continue
        if usage in BARRIERS or usage in COPY and writes.get(origin) not in BARRIERS:
            writes[origin] = usage
        elif entry["type"] == "write":
            writes.setdefault(origin, usage)
    return writes


async def walk(query, roots, known, traces, *, hops=2, budget=12, copy_sources=(), anchors=()):
    """Breadth first, one prior version per branch unless probes identify distinct versions."""
    if hops < 1 or budget < 1:
        raise ValueError("Use positive --hops and --max-events")
    mode, catalog_error = None, None
    by_id = {r["eid"]: r for r in known}
    seen = set(anchors) | {r["eid"] for r in roots}
    timeline, stops, edges, extra = {}, [], [], []
    current = roots
    action_issues = {}

    async def load(limits):
        nonlocal mode, catalog_error
        if limits and mode is None and not catalog_error:
            try:
                mode = timeline_mode(unwrap(await query("list_backend_tools")))
                if not mode:
                    catalog_error = tr("The GUI did not supply a resource timeline", "GUI 未提供资源时间线")
            except SessionFailure:
                raise
            except FusionError as exc:
                catalog_error = str(exc)[:250]
        if mode:
            missing = {rid: end for rid, end in limits.items() if rid not in timeline or timeline[rid][0] < end}
            timeline.update(await usage_timelines(query, missing, offsets=mode == "offset"))

    def uses(rid, end):
        if rid not in timeline:
            return [], catalog_error or tr("The GUI did not supply a resource timeline", "GUI 未提供资源时间线")
        _, items, error = timeline[rid]
        return [u for u in items if u["eid"] <= end], error

    async def lookup(eids):
        for action in await selected_actions(query, eids, action_issues):
            by_id[action["eid"]] = action
        for e in eids:
            if e not in by_id:
                action_issues.setdefault(e, tr("Action not found", "未找到动作"))

    def stop(row, rid, why, *, limit=None):
        item = dict(rid=rid, reason=why)
        if limit:
            item["limit"] = limit
        elif "--max-queries" in why:
            item["limit"] = "queries"
        row.setdefault("stops", []).append(item)
        stops.append(dict(eid=row["eid"], **item))

    for level in range(1, hops+1):
        if level > 1:
            await follow(query, current, set(), list(by_id.values()))
        limits = {}
        for row in current:
            for branch in row["follow"]:
                if branch.get("usage_complete"):
                    continue
                rid = branch["rid"]
                limits[rid] = max(limits.get(rid, 0), row["eid"])
        await load(limits)
        options = []
        for row in current:
            eid = row["eid"]
            for stage, packet in row["bound"]["stage_textures"].items():
                if not packet["complete"] or packet.get("errors"):
                    reason = str(packet.get("errors") or tr("Incomplete query", "未查全"))[:250]
                    stop(row, None, tr(f"Incomplete {stage.upper()} texture slots: {reason}", f"{stage.upper()} 纹理槽有缺口：{reason}"))
            for branch in row["follow"]:
                rid = branch["rid"]
                node = anchors[eid] if eid in anchors else {}
                hits = branch_writers(traces, row, rid, node)
                history, error = (branch["uses"], None) if branch.get("usage_complete") else uses(rid, eid)
                branch.update(uses=history, usage_complete=not error)
                if error:
                    branch["usage_error"] = error
                    stop(row, rid, tr("Incomplete usage history; compute writes or copies may be missing: ", "缺完整使用记录，可能漏掉计算写入或复制：") + error)
                if branch.get("error"):
                    stop(row, rid, tr("Incomplete draw usage history: ", "绘制使用记录有缺口：") + branch["error"])
                writes = prior_writes(history, eid)
                # A version hint is neither an observed write nor evidence of a pixel change.
                ids = sorted(set(branch["candidates"]) | hits.keys() | writes.keys())
                branch["candidates"] = ids
                if node.get("sourceScope") == "focused" and any(link["rid"] == rid for link in node.get("links", ())):
                    # A named link already has both bindings. Its timeline
                    # still matters for Copy/Clear, but other writers do not.
                    continue
                if not hits and any(f["rid"] == rid and f["use"] != "resource" for f in node.get("focusSources", ())):
                    if not any(eid in group_fragments(point) for trace in traces.values()
                               if trace["rid"] == rid and trace["end"] >= eid for point in trace["points"].values()
                               if point["complete"] and not point.get("conflicts")):
                        stop(row, rid, tr(f"No fragments for E{eid} at the sampled points. The previous value’s origin is unknown.", f"现有取样点缺少 E{eid} 的片元记录，无法判断该处的原值来自哪里"))
                        continue
                if not ids:
                    if not error and not branch.get("error"):
                        stop(row, rid, tr("No earlier write found. Check pre-frame inputs or unrecorded writes.", "未找到更早写入，核对帧前输入或未记录的写入"))
                    continue
                picks = sorted(hits, key=lambda e: (-hits[e], -e)) or [ids[-1]]
                boundary = max((e for e, u in writes.items() if u in COPY or u in BARRIERS), default=0)
                for origin in dict.fromkeys(max(e, boundary) for e in picks):
                    rank = 0 if origin in hits else 1 if rid == row["bound"].get("depth") or rid in row["bound"]["rt"] else 2
                    options.append((rank, row, branch, origin, writes.get(origin, "")))
        options.sort(key=lambda opt: opt[0])
        last_copy = max((e for _, _, _, e, u in options if u in COPY), default=0)
        if last_copy and copy_sources:
            await load(dict.fromkeys(copy_sources, last_copy))
        wanted = dict.fromkeys(e for _, _, _, e, u in options if u not in COPY and u not in BARRIERS
                               and e not in seen and e not in action_issues)
        await lookup([e for e in list(wanted)[:budget-len(extra)] if e not in by_id])
        batch = {}
        for _, row, branch, origin, usage in options:
            rid = branch["rid"]
            if usage not in COPY and usage not in BARRIERS:
                if origin not in seen and len(extra) + len(batch) >= budget:
                    stop(row, rid, tr(f"Additional event limit ({budget}) reached; E{origin} not inspected", f"达到新增事件上限 {budget}，未查 E{origin}"), limit="events")
                    continue
                if origin not in by_id and origin not in action_issues:
                    await lookup([origin])
                if origin in action_issues:
                    stop(row, rid, tr(f"E{origin} action lookup failed: ", f"E{origin} 动作查询失败：") + action_issues[origin])
                    continue
            action = by_id.get(origin)
            if usage in BARRIERS or (action and action["type"] in BARRIERS):
                stop(row, rid, tr(f"E{origin} clear or reset boundary; check the actual coverage", f"E{origin} 清除或重置边界；需核对实际覆盖范围"))
                continue
            if usage in COPY or (action and action["type"] in ("Copy", "Resolve")):
                pairs = []
                for source in dict.fromkeys(copy_sources):
                    source_uses, error = uses(source, origin)
                    if error:
                        stop(row, rid, tr(f"E{origin} has no copy source record for {source}: ", f"E{origin} 缺少 {source} 的复制来源记录：") + error)
                    elif any(u["eid"] == origin and u["usage"] == COPY.get(usage) for u in source_uses):
                        pairs.append(source)
                if len(pairs) != 1:
                    stop(row, rid, tr(f"E{origin} copy endpoints do not match. Check CopySrc / ResolveSrc.", f"E{origin} 复制端点未对齐，需核对 CopySrc / ResolveSrc"))
                    continue
                source = pairs[0]
                stop(row, rid, tr(f"E{origin} possible copy source: {source}. Check the subresource and copied region before tracing the source.", f"E{origin} 复制来源候选 {source}；核对子资源和拷贝区域后从源继续"))
                branch["copy"] = dict(eid=origin, source=source)
                continue
            if not action or action["type"] not in ("Draw", "Dispatch"):
                stop(row, rid, tr(f"E{origin} is not a draw or dispatch. Do not assume another event’s pipeline.", f"E{origin} 非绘制或计算，不能沿用其他事件的管线"))
                continue
            edges.append(dict(source=origin, consumer=row["eid"], rid=rid, hop=level))
            if origin not in seen:
                # Reuse the binding, not a previous walk's evidence scope or stop conditions.
                batch[origin] = {k: v for k, v in action.items() if k not in ("follow", "stops")}
                batch[origin]["hop"] = level
                seen.add(origin)
        if not batch:
            break
        missing = [r for r in batch.values() if needs_detail(r, level < hops)]
        await inspect_bindings(query, missing, all_stages=level < hops)
        by_id.update(batch)
        current = []
        for eid, r in batch.items():
            extra.append(r)
            if not r.get("bound"):
                stop(r, None, tr("Binding query failed: ", "绑定查询失败：") + r.get("error", tr("unknown error", "未知错误")))
            elif level == hops:
                if r["bound"].get("textures") or r["bound"].get("depth") or r["bound"].get("rt") or r["bound"].get("uav"):
                    stop(r, None, tr(f"Upstream hop limit ({hops}) reached", f"达到回溯层数 {hops}，未继续展开"), limit="hops")
            else:
                current.append(r)
        if not current:
            break

    for item in edges:
        item["bound_output"] = item["rid"] in known_outputs(by_id[item["source"]])
    result = dict(hops=hops, budget=budget, added=len(extra), native_usage=mode is not None,
                  candidates=edges, stops=stops)
    return extra, result
