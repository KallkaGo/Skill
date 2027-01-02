"""Build the lightweight pass index and attach optional evidence to frame stages."""
import re
from bisect import bisect_left, bisect_right
from collections import Counter

from language import tr
from attachments import color_target, has_stencil, ps_written_slots, stencil_label, stencil_may_write
from contributions import known_outputs, review_sources

WORK = ("Draw", "Dispatch")
FULL_FRAME = [1, 0xffffffff]
INDIRECT = re.compile(r"Indirect(Dispatch(?:Mesh)?|Draw(?:Indexed)?)\(<([\d, ]+)>\)")


def _bound_uavs(bound):
    uavs = set(bound.get("uav") or ())
    for packet in (bound.get("stage_textures") or {}).values():
        for t in packet.get("textures") or ():
            if t.get("usage") == "uav":
                uavs.add(t["rid"])
    return uavs


def mrt_unwritten_reason(row, slot_num, rid):
    """Explain why a bound RT slot cannot be written, or return None if uncertain."""
    if not row or row.get("type") != "Draw":
        return None
    if empty_work(row.get("name", "")):
        return tr("Not written", "未写入")
    bound = row.get("bound") or {}
    if "stage_textures" not in bound:
        return None
    if "out_uav" in (bound.get("truncated_fields") or ()):
        return None
    if rid in _bound_uavs(bound):
        return None
    if color_target(bound, slot_num).get("write_mask") == 0:
        return tr("Not written", "未写入")
    ps_slots = ps_written_slots(bound)
    if ps_slots is not None and slot_num not in ps_slots:
        return tr("No output", "未输出")
    return None


def rid_may_be_written(row, rid):
    """True unless detailed bindings prove this action cannot modify rid."""
    if not row:
        return True
    kind = row.get("type")
    if kind == "Marker" or (kind == "Action" and row.get("name", "").startswith("ExecuteIndirect(")):
        return False
    if kind not in WORK:
        return True
    if empty_work(row.get("name", "")):
        return False
    bound = row.get("bound")
    if not bound or "stage_textures" not in bound:
        return True
    trunc = set(bound.get("truncated_fields") or ())
    if "out_uav" in trunc or "out_rt" in trunc:
        return True
    if rid in _bound_uavs(bound):
        return True
    rt_slots = bound.get("rt_slots")
    if rt_slots is None:
        if rid in (bound.get("rt") or ()):
            return True
    else:
        for slot_str, rt_rid in rt_slots.items():
            if rt_rid == rid and mrt_unwritten_reason(row, int(slot_str), rid) is None:
                return True
    if bound.get("depth") == rid:
        depth_write = (bound.get("depth_state") or {}).get("write")
        if depth_write is not False or stencil_may_write(bound):
            return True
    return False


def empty_work(name):
    """Only use decoded indirect arguments, not generic idx/inst counters on CS."""
    match = INDIRECT.search(name)
    if not match:
        return False
    dims = 3 if match[1].startswith("Dispatch") else 2
    args = [v.strip() for v in match[2].split(",")]
    return len(args) >= dims and "0" in args[:dims]


def event_summary(row):
    event = {k: row[k] for k in ("eid", "type", "name")}
    if row["type"] not in WORK:
        return event
    if empty_work(row["name"]):
        event["empty"] = True
    if "error" in row:
        event["error"] = str(row["error"])[:400]
    bound = row.get("bound")
    if not bound:
        return event
    keys = ("rt", "rt_slots", "ps_outputs", "depth", "depth_state", "stencil_state",
            "uav", "textures", "shaders", "names", "counts", "truncated", "truncated_fields")
    data = {k: bound[k] for k in keys if k in bound}
    if row["type"] == "Draw":
        data.update(topology=bound.get("topology"), rasterizer=bound.get("rasterizer"))
        stencil = (bound.get("stencil_state") or {}).get("enabled")
        if bound.get("depth") and has_stencil(bound) and "stage_textures" in bound and stencil is not None:
            data["stencil_label"] = stencil_label(bound)
            if stencil is True:
                data["stencil_writable"] = stencil_may_write(bound)
        blend = bound.get("blend") or {}
        data["independent_blend"] = blend.get("independent_blend")
        slots = bound.get("rt_slots", {})
        active = {"0"} if slots and data["independent_blend"] is False else slots
        data["color_state"] = [t for t in blend.get("targets", []) if str(t["slot"]) in active]
    # Preserve actual stage/slot information, not the order of the capped input list.
    for stage, packet in bound.get("stage_textures", {}).items():
        if (packet["eid"], packet["stage"]) != (row["eid"], stage):
            raise ValueError(f"E{row['eid']}: mismatched {stage} texture list")
        slots = []
        for t in packet["textures"]:
            location = t.get("location") or {}
            slots.append([t["usage"], location.get("slot"), location.get("array_element"), t["rid"]])
        data.setdefault("stages", {})[stage] = dict(complete=packet["complete"] and not packet.get("errors"), slots=slots)
    event["bound"] = data
    return event


def depth_label(bound):
    writable = (bound.get("depth_state") or {}).get("write")
    label = {True: tr("Depth writable", "深度可写"), False: tr("Depth read-only", "深度只读")}.get(
        writable, tr("Depth / Stencil", "深度 / 模板"))
    if has_stencil(bound) and writable is not None and (bound.get("stencil_state") or {}).get("enabled") is not None:
        label += " · " + (tr("Stencil writable", "模板可写") if stencil_may_write(bound)
                          else tr("Stencil writes disabled", "模板禁写"))
    return label


def add_previews(node, row, *, include_depth=False):
    """Enrich inspected anchors only. Never use the capped in_tex list for slot numbers."""
    bound = row.get("bound") or {}
    if empty_work(row["name"]) or "stage_textures" not in bound:
        return
    views = node.setdefault("views", [])
    existing = {v["rid"] for v in views}
    for slot, rid in (bound.get("rt_slots") or {}).items():
        slot_num = int(slot)
        unwritten = mrt_unwritten_reason(row, slot_num, rid)
        view = next((v for v in views if v["rid"] == rid and v.get("slot", slot_num) == slot_num), None)
        if view is None:
            label = tr(f"Color attachment {slot}", f"颜色附件 {slot}") + (f" · {unwritten}" if unwritten else "")
            view = dict(rid=rid, label=label)
            # Keep every MRT slot visible in the group while bounding secondary/unwritten RT preview size.
            if slot_num > 0 or unwritten:
                view["thumb"] = 960
            if unwritten:
                view["unwritten"] = True
            views.append(view)
            existing.add(rid)
        elif unwritten and not view.get("isolate") and "before" not in view:
            view["unwritten"] = True
        view["slot"] = slot_num
        if slot_num in row.get("_deltas", {}):
            view.update(row["_deltas"][slot_num])
    depth = bound.get("depth")
    meta = bound.get("depth_meta", {})
    if (depth and depth not in existing and (include_depth or not bound.get("rt") or depth in node.get("writes", []))
            and meta.get("arr", 1) == meta.get("ms", 1) == 1):
        writable = (bound.get("depth_state") or {}).get("write")
        stencil = (bound.get("stencil_state") or {}).get("enabled")
        view = dict(rid=depth, label=depth_label(bound))
        if (writable is False and depth not in node.get("writes", [])
                and not (stencil is True and stencil_may_write(bound))):
            view.update(role="input", thumb=512)
        elif bound.get("rt"):
            view["thumb"] = 960
        views.append(view)
        existing.add(depth)
    labels = {}
    outputs = set()
    for stage, packet in bound["stage_textures"].items():
        for t in packet["textures"]:
            rid = t["rid"]
            if rid in existing or any(t.get(k, 1) != 1 for k in ("array_size", "depth", "samples")):
                continue
            usage = t["usage"]
            if usage == "uav":
                outputs.add(rid)
            slot = (t.get("location") or {}).get("slot")
            label = usage.upper() if slot is None else ("u" if usage == "uav" else "t") + str(slot)
            labels.setdefault(rid, []).append(f"{stage.upper()} {label}")
    for rid in sorted(labels, key=lambda r: r not in outputs):
        v = dict(rid=rid, label=" / ".join(dict.fromkeys(labels[rid])))
        if rid not in outputs and rid not in node.get("writes", []):
            v.update(role="input", thumb=512)
        views.append(v)


def first_look_node(row, flip_y):
    """Keep all inspected slots, but request at most one cumulative output per action."""
    op = event_summary(row)
    bound = op.get("bound") or {}
    marker = (row.get("bound") or {}).get("marker") or row.get("marker")
    node = dict(eid=row["eid"], title=marker or row["name"],
                ops=[op], views=[], code=[], writes=list(dict.fromkeys(known_outputs(row))))
    if not bound or op.get("empty"):
        node["note"] = (tr("Zero indirect arguments: no draw or dispatch ran.", "间接参数为零，没有执行绘制或计算。") if op.get("empty") else
                        tr("Output bindings unavailable. Expand the event for details.", "没有取得输出绑定。展开事件查看具体原因。"))
        return node
    # Use stage texture records for UAVs. Summary-only UAVs can be buffers.
    candidates = {}
    add_previews(candidates, row, include_depth=True)
    outputs = [v for v in candidates.get("views", ()) if v.get("role") != "input" and not v.get("unwritten")]
    if not outputs:
        node["note"] = tr("No output texture to preview. Expand the event to see the bindings.", "没有适合直接预览的输出纹理。展开事件查看实际绑定。")
        return node
    view = min(outputs, key=lambda v: (v["rid"] == bound.get("depth"), v.get("slot", float("inf"))))
    view.pop("thumb", None)
    node["note"] = row["name"] if marker else tr(f"Preview: {view['label']}.", f"主图取自{view['label']}。")
    view.update(flipY=flip_y, label=view["label"] + tr(" · Cumulative result", " · 累计结果"))
    node["views"].append(view)
    return node


def bind_views(node, anchor, *, inspected, include_depth, flip_outputs):
    if inspected:
        add_previews(node, anchor, include_depth=include_depth)
    bound = anchor.get("bound", {})
    if flip_outputs:
        for view in node.get("views", ()):
            if view.get("role") != "input" or view["rid"] == bound.get("depth"):
                view.setdefault("flipY", True)
    for code in node.get("code", []):
        if "reading" not in code:
            continue
        if bound.get("shaders") is not None and bound["shaders"].get(code["stage"]) != code["sid"]:
            raise ValueError(f"E{node['eid']}: shader receipt conflicts with bound program")
        if code.get("steps") and not bound.get("shaders"):
            raise ValueError(f"E{node['eid']}: supply --details to check annotated shader bindings")
    slots = bound.get("rt_slots")
    colors = [v for v in node.get("views", []) if "slot" in v]
    if slots is not None and colors:
        previews = {str(v["slot"]): v["rid"] for v in colors}
        if len(previews) != len(colors) or previews != slots:
            raise ValueError(f"E{node['eid']}: include the correct preview for every bound color slot")
    outputs = set(known_outputs(anchor))
    if not (bound.get("depth_state") or {}).get("write") and not (
            (bound.get("stencil_state") or {}).get("enabled") is True and stencil_may_write(bound)):
        outputs.discard(bound.get("depth"))
    complete = "stage_textures" in bound and not {"out_rt", "out_uav"}.intersection(bound.get("truncated_fields", ()))
    for view in node.get("views", []):
        rid = view["rid"]
        if view.get("role") == "input" and rid in outputs:
            raise ValueError(f"E{node['eid']}: use an output with before for a read/write attachment")
        if view.get("isolate") and complete and rid not in outputs and rid != bound.get("depth"):
            raise ValueError(f"E{node['eid']}: {rid} is not a bound output for isolate")


def frame_events(spec, rows, details=(), traces=None, *, proposals=None):
    """Attach evidence to each anchor. Only a frame has global action coverage."""
    work = {r["eid"]: r for r in rows if r["type"] in (*WORK, "Copy", "Clear") or r["name"].startswith("Present(")}
    inspected = set()
    anchors = {n["eid"] for n in spec["nodes"]}
    regions = [n.get("range", [n["eid"]] * 2) for n in spec["nodes"]] if spec["mode"] == "region" else []
    unmatched = {r["eid"] for r in details if "follow" in r and not r.get("hop")} - anchors
    if unmatched:
        raise ValueError(f"Each followed EID needs its own anchor: {sorted(unmatched)}")
    for detail in details:
        eid = detail["eid"]
        if regions and not any(start <= eid <= end for start, end in regions):
            continue
        source = work.get(eid)
        if not source or source["type"] not in WORK or source["type"] != detail["type"] or source["name"] != detail["name"]:
            raise ValueError(f"E{eid}: detail does not match this action index")
        if "follow" in source and proposals is None:
            # Ordinary receipts can omit entire shader stages. Preserve the richer evidence.
            if "follow" not in detail:
                continue
            branches = {s["rid"]: s for s in source["follow"] + detail["follow"]}
            detail = dict(detail, follow=list(branches.values()))
        if detail.get("bound") or not source.get("bound"):
            work[eid] = detail
            inspected.add(eid)
        elif detail.get("source_gaps"):
            work[eid] = dict(source, source_gaps=detail["source_gaps"])
    ids = sorted(work)
    covered = set()
    # Verify before deriving previews: a confirmed stencil write belongs to its
    # producer even though the witness is attached to a later consumer.
    by_id = {n["eid"]: n for n in spec["nodes"]}
    # A writer can lie outside every displayed interval (also when no scan
    # index was supplied). It may prove a dependency, not expand the graph.
    witnesses = {p["from"] for links in (proposals or {}).values() for p in links} - anchors
    evidence = work
    if witnesses:
        evidence = work | {r["eid"]: r for r in details if r["eid"] in witnesses and r.get("bound")}
    for eid, node in by_id.items():
        review_sources(node, work.get(eid, {}), evidence, traces,
                       proposals=(proposals or {}).get(eid, ()), anchors=by_id)
    for node in spec["nodes"]:
        start, end = node.get("range", [node["eid"]] * 2)
        selected = ids[bisect_left(ids, start):bisect_right(ids, end)]
        node["ops"] = [event_summary(work[i]) for i in selected]
        covered.update(selected)
        anchor = work.get(node["eid"], {})
        if anchor.get("stops"):
            node["stops"] = anchor["stops"]
        bind_views(node, anchor, inspected=node["eid"] in inspected,
                   include_depth=spec["mode"] == "region" or "follow" in anchor, flip_outputs=spec.get("flipOutputs"))
    if spec["mode"] != "frame":
        if details and not inspected and proposals is None:
            raise ValueError("No inspected events in this region")
        return
    tracked = [i for i in ids if work[i]["type"] in (*WORK, "Copy", "Clear")]
    gaps = [i for i in tracked if i not in covered]
    bindable = [work[i] for i in tracked if work[i]["type"] in WORK]
    shown = [r["bound"] for r in bindable if r["eid"] in covered and r.get("bound")]
    spec["coverage"] = dict(total=len(tracked), omitted=len(gaps), examples=gaps[:12],
                            bindable=len(bindable), bound=len(shown),
                            inspected=sum(bool(b.get("stage_textures")) for b in shown),
                            truncated=sum(bool(b.get("truncated")) for b in shown),
                            empty=sum(empty_work(r["name"]) for r in bindable if r["eid"] in covered))


def sections(scan):
    rows = scan["actions"]
    passes = {p["eid"]: p for p in scan["passes"]}
    # Only a single unfiltered page is in tree preorder. EID-partitioned pages
    # and clipped scans cannot use recursive child counts to infer parentage.
    tree = scan["event_scope"] == FULL_FRAME and len(rows) < 4000 and not scan["passes_truncated"]
    parent, until = None, 0
    previous, events = None, []
    for i, row in enumerate(rows):
        eid, kind, name = row["eid"], row["type"], row["name"]
        if i >= until:
            parent = None
        if kind == "Action" and name.startswith("ExecuteIndirect("):
            continue
        if eid in passes and kind in ("Action", "Marker"):
            if tree and parent is None:
                parent = passes[eid]
                until = i + parent["stats"]["child"] + 1
            continue
        if name.startswith("Present("):
            key, title = ("present", eid), tr("Presented image", "呈现画面")
        elif parent:
            key, title = ("pass", parent["eid"]), parent["pass"]
        else:
            # Loose actions are not necessarily a render pass.
            marker = row.get("marker")
            key = ("loose", marker, kind if not tree else None)
            title = marker or (kind if not tree else "")
        if previous != key:
            if events:
                yield label, events
            previous, label, events = key, title, []
        events.append([eid, kind, name])
    if events:
        yield label, events


def overview(scan, stamp):
    nodes = []
    totals = Counter()
    for label, events in sections(scan):
        counts = Counter(kind for _, kind, _ in events)
        totals.update(counts)
        anchors = [eid for eid, kind, _ in events if kind in WORK]
        ids = [e[0] for e in events]
        summary = " · ".join(f"{kind} × {n}" for kind, n in counts.items())
        nodes.append(dict(eid=anchors[-1] if anchors else ids[-1], range=[min(ids), max(ids)],
                          title=label or " / ".join(counts), note=summary, events=events, code=[]))
    if not nodes:
        raise ValueError("No events to show in this range")
    api = scan["api"].split(".")[-1]
    info = " · ".join(tr(f"{k} × {totals[k]:,}", f"{totals[k]:,} {k}")
                      for k in (*WORK, "Copy", "Clear") if totals[k])
    if not info:
        info = tr(f"Actions: {len(scan['actions'])}", f"{len(scan['actions'])} 个动作")
    first = next((n for n in nodes if any(e[1] in WORK for e in n["events"])), nodes[0])
    return dict(capture=stamp, mode="overview", title=f"{stamp['name']} · {api}", start=first["eid"],
                summary=tr(f"{info}. Grouped by event hierarchy. The overview skips bindings and shaders.", f"{info}。按事件目录分组，概览不加载绑定或 Shader。"),
                images={}, nodes=nodes)


def selected_rows(index, eids, cache):
    requested = set(eids)
    rows = [r.copy() for r in index["actions"] if r["eid"] in requested and r["type"] in WORK]
    missing = requested.difference(r["eid"] for r in rows)
    if missing:
        raise ValueError(f"Not a Draw/Dispatch in this index: {sorted(missing)}")
    bound = {r["eid"]: r["bound"] for r in cache if "stage_textures" in r.get("bound", {}) and "error" not in r}
    for row in rows:
        for key in ("follow", "stops", "hop"):
            row.pop(key, None)
        if row["eid"] in bound:
            row.pop("error", None)
            row["bound"] = bound[row["eid"]]
    return rows
