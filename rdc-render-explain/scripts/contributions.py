"""Bounded discovery. Only checked evidence can turn a candidate into a report link."""
from collections import defaultdict

from language import tr
from attachments import color_target, comparison_name, has_stencil, stencil_may_write
from fusion import FusionError, usage_pages
from evidence import USAGE, verify


def requested_sources(node):
    """None means a broad walk; an empty set means this call's I/O only."""
    if node.get("sourceScope") not in ("local", "focused"):
        return None
    return {item["rid"] for key in ("focusSources", "links") for item in node.get(key, ())}


def local_answer(bound, rid, use):
    """A disabled test or blend cannot need a previous writer. Wrong roles are not negative evidence."""
    if use in ("depth", "stencil"):
        if rid != bound.get("depth"):
            return "open", tr("This resource is not the draw’s depth/stencil attachment", "该资源不是本次绘制的深度 / 模板附件")
        state = bound.get(use + "_state") or {}
        if use == "stencil" and not has_stencil(bound):
            return "excluded", tr("This attachment has no stencil component", "该附件不含模板分量")
        if state.get("enabled") is False:
            return "excluded", USAGE[use] + tr(" disabled", "已关闭")
        func = comparison_name(state.get("func"))
        if use == "depth" and func in ("AlwaysTrue", "Never"):
            return "excluded", tr(f"Depth comparison is {func}; the result does not depend on the previous depth", f"深度比较为 {func}，结果不依赖旧深度值")
    elif use == "blend":
        slots = [int(s) for s, r in bound.get("rt_slots", {}).items() if r == rid]
        if not slots:
            return "open", tr("No matching color attachment slot", "未找到对应的颜色附件槽位")
        if all(color_target(bound, s).get("enabled") is False or color_target(bound, s).get("write_mask") == 0
               for s in slots):
            return "excluded", tr("Blending or writes are disabled for the matching color attachment", "对应颜色附件的混合或写入已关闭")
    elif not any(t["rid"] == rid and t["usage"] == "srv"
                 for p in bound.get("stage_textures", {}).values() for t in p["textures"]):
        return "open", tr("No shader read slot found for this resource", "未找到该资源的着色器读取槽位")


def branches(bound, inputs):
    """Track the destination version and test resources even when SRVs are filtered."""
    roles = defaultdict(list)
    uavs = dict.fromkeys(bound["uav"])
    for stage, packet in bound.get("stage_textures", {}).items():
        for tex in packet["textures"]:
            rid = tex["rid"]
            if tex["usage"] == "uav":
                uavs[rid] = None
            if tex["usage"] == "srv" and (not inputs or rid in inputs):
                slot = (tex.get("location") or {}).get("slot")
                roles[rid].append(f"{stage.upper()} " + ("SRV" if slot is None else f"t{slot}"))
    # A binding summary may also contain buffers absent from the texture list.
    for rid in bound["textures"]:
        if rid in inputs and rid not in roles:
            roles[rid].append(tr("Input binding", "输入绑定"))
    for slot, rid in bound.get("rt_slots", {}).items():
        target = color_target(bound, int(slot))
        blended = target.get("enabled") or target.get("logic_enabled")
        roles[rid].append(f"RT{slot} " + (tr("before blending", "混合前") if blended else tr("previous contents", "原内容")))
    for rid in bound["rt"]:
        if not any(label.startswith("RT") for label in roles[rid]):
            roles[rid].append(tr("Previous color target contents", "颜色目标原内容"))
    if bound.get("depth"):
        state = bound.get("depth_state") or {}
        test = state.get("func") if state.get("enabled") else None
        roles[bound["depth"]].append(tr(f"Depth test: {test}", f"深度测试 {test}") if test else tr("Depth / Stencil attachment", "深度 / 模板附件"))
        if (bound.get("stencil_state") or {}).get("enabled") is True:
            roles[bound["depth"]].append(tr("Stencil test", "模板测试"))
    for rid in uavs:
        roles[rid].append(tr("Previous UAV contents", "UAV 原内容"))
    return roles


def known_outputs(row):
    b = row.get("bound") or {}
    yield from b.get("rt", [])
    yield from b.get("uav", [])
    if b.get("depth") and ((b.get("depth_state") or {}).get("write") is not False or stencil_may_write(b)):
        yield b["depth"]
    for packet in b.get("stage_textures", {}).values():
        for t in packet["textures"]:
            if t["usage"] == "uav":
                yield t["rid"]


def binding_gaps(bound):
    """A complete draw list says nothing about unreported shader or attachment slots."""
    gaps = []
    for stage in bound["shaders"]:
        packet = bound.get("stage_textures", {}).get(stage)
        if not packet or not packet["complete"] or packet.get("errors"):
            gaps.append(tr(f"Incomplete {stage.upper()} texture slots", f"{stage.upper()} 纹理槽未查全"))
    for key, message in (("out_rt", tr("Incomplete color attachments", "颜色附件未查全")), ("out_uav",
        tr("Truncated UAV summary; inspect buffers separately", "UAV 摘要截断，需另查缓冲区")),
                         ("in_tex", tr("Truncated input summary; inspect buffers separately", "输入摘要截断，需另查缓冲区"))):
        if key in bound.get("truncated_fields", ()):
            gaps.append(message)
    return gaps


def target_use(item):
    uses = [u["usage"].split(".")[-1] for u in item["usage"]]
    return any(u in ("ColorTarget", "DepthStencilTarget", "StreamOut") or u.endswith("RWResource")
               for u in uses)


def frame_input(row, branch):
    """A complete prefix with an actual SRV read but no writer is an input, not a missing Draw."""
    if (not branch.get("usage_complete") or branch.get("error") or branch.get("usage_error")
            or branch.get("candidates") or branch.get("copy")):
        return False
    rid, eid = branch["rid"], row["eid"]
    stages = {s.upper() + "_Resource" for s, p in row["bound"].get("stage_textures", {}).items()
              if p.get("complete") and not p.get("errors")
              and any(t["usage"] == "srv" and t["rid"] == rid for t in p["textures"])}
    seen = False
    for item in branch.get("uses", ()):
        name = item["usage"].split(".")[-1]
        if item["eid"] > eid:
            continue
        if (not name.endswith(("_Resource", "Barrier")) or item.get("type") == "write"
                or item.get("version_eid")):
            return False
        seen |= item["eid"] == eid and name in stages
    return seen


def _open_reason(row, branch):
    if branch.get("error") or branch.get("usage_error"):
        return tr("Incomplete usage history: ", "使用记录不完整：") + str(branch.get("error") or branch["usage_error"])[:180]
    why = next((s["reason"] for s in row.get("stops", ()) if s.get("rid") == branch["rid"]), None)
    if why:
        return why
    if not branch.get("usage_complete"):
        return tr("Cannot identify the writer without a complete resource timeline", "没有完整的资源时间线，不能确定来自哪一次写入")
    if not branch.get("candidates"):
        return tr("No earlier write in the available history", "在现有记录中找不到更早的写入")
    return tr("Possible writer found, but no pixel evidence links that version to this read", "有候选写入，但缺少能把该版本连到本次读取的像素证据")


async def follow(query, rows, inputs, known, *, incomplete_roots=False, requested=None):
    """One hop per selected anchor. Never query bindings for candidate events here."""
    limits = {}
    for row in rows:
        eid = row["eid"]
        if not row.get("bound"):
            raise FusionError(f"E{eid}: cannot follow failed bindings: {row.get('error')}")
        roles = requested[eid] if requested is not None else branches(row["bound"], inputs)
        row["follow"] = [dict(rid=rid, roles=labels) for rid, labels in roles.items()]
        for rid in roles:
            limits[rid] = max(limits.get(rid, 0), eid - 1)
    missing = set(inputs).difference(limits)
    if missing and not incomplete_roots and not any(binding_gaps(r["bound"]) for r in rows):
        raise ValueError(f"Not found in the selected bindings: {sorted(missing)}")

    # GUI resource lookup returns graphics draws, not all operations. Include
    # previously inspected Dispatch/UAV writers, but never infer them from order.
    possible = defaultdict(set)
    programs = defaultdict(set)
    selected = {r["eid"] for r in rows}
    for row in known:
        for stage, sid in (row.get("bound") or {}).get("shaders", {}).items():
            if sid:
                programs[stage, sid].add(row["eid"])
        for rid in known_outputs(row):
            if rid in limits and row["eid"] <= limits[rid]:
                possible[rid].add(row["eid"])
    by_geometry = defaultdict(set)
    usages, issues = await usage_pages(query, limits)
    for rid in sorted(missing):
        issues[rid] = tr("Cannot verify this input with incomplete bindings", "入口绑定不完整，无法确认该输入")
    for rid, usage in usages.items():
        if not usage["complete"]:
            issues[rid] = tr("Incomplete resource usage history", "资源使用记录不完整")
        for item in usage["items"]:
            if not target_use(item):
                continue
            eid = item["eid"]
            possible[rid].add(eid)
            if "Indexed" in item.get("flags", "") and item.get("num_indices") and item.get("num_instances"):
                by_geometry[item["num_indices"], item["num_instances"]].add(eid)
    for row in rows:
        for branch in row["follow"]:
            rid = branch["rid"]
            branch["candidates"] = sorted(i for i in possible[rid] if i < row["eid"])
            if rid in issues:
                branch["error"] = issues[rid]
    # Counts are a search key only. No relationship is inferred from a match.
    matches = [dict(indices=n, instances=m, eids=sorted(ids))
               for (n, m), ids in sorted(by_geometry.items()) if len(ids) > 1]
    shared = [dict(stage=stage, sid=sid, eids=sorted(ids)) for (stage, sid), ids in programs.items()
              if len(ids) > 1 and selected.intersection(ids)]
    return dict(usage_resources=sum(end > 0 for end in limits.values()), usage_errors=issues,
                indexed_matches=matches, shader_matches=shared, scope="draw_usage_and_known_bindings")


def check_boundaries(node, available=None):
    stops = node.get("boundaries", {})
    if not isinstance(stops, dict) or not all(isinstance(v, str) and v.strip() for v in stops.values()):
        raise ValueError(f"E{node['eid']}: boundaries must map each RID to its reason")
    if (available is not None and not stops.keys() <= available.keys()
            or any(link["rid"] in stops for link in node.get("links", ()))):
        raise ValueError(f"E{node['eid']}: boundaries need a followed RID without a producer link")


def review_sources(node, row, work=None, traces=None, *, proposals=(), anchors=None):
    """Gate all outgoing report representations, including Flow, sidebar and exported graph."""
    followed = row.get("follow")
    stops = node.get("boundaries", {})
    branches_by_id = {s["rid"]: s for s in followed or []}
    links = node.get("links", [])
    claimed = {link["rid"] for link in links}
    requested = requested_sources(node)
    focus = {(f["rid"], f["use"]) for f in node.get("focusSources", ())}
    if requested is not None and isinstance(stops, dict) and stops and row.get("bound"):
        # A scoped report can honor a stated stopping point on a real binding
        # without looking up its history. It is not evidence of a frame input.
        roles = branches(row["bound"], set())
        for rid in stops.keys() & roles.keys():
            branches_by_id.setdefault(rid, dict(rid=rid, roles=roles[rid], candidates=[]))
    check_boundaries(node, branches_by_id)
    if followed is not None or row.get("source_gaps"):
        node["sourceGaps"] = (binding_gaps(row["bound"]) if followed is not None else []) + row.get("source_gaps", [])
    node["followed"] = followed is not None and (requested is None or bool(requested & branches_by_id.keys()))
    checks = []
    verified = defaultdict(dict)
    pending, proofs = {}, {}
    for index, link in enumerate([*links, *proposals]):
        rid, origin = link["rid"], link["from"]
        automatic = index >= len(links)
        if automatic and (origin, rid, link["proof"]["use"]) in proofs:
            continue
        branch = branches_by_id.get(rid, {})
        producer = (work or {}).get(origin)
        status, reason, reference = verify(link, row or {"eid": node["eid"]}, producer,
                                           branch, traces or {}, rid in known_outputs(producer or {}))
        check = dict(rid=rid, roles=branch.get("roles", [tr("Upstream", "上游")]), source=origin, status=status,
                     reason=reason, reference=reference, explanation="" if automatic else link["why"])
        if link.get("proof"):
            check["use"] = link["proof"]["use"]
        if automatic:
            if status != "verified":
                # One useful gap per branch, not every failed trial at every coordinate.
                if status == "open":
                    key = (rid, link["proof"]["use"]) if requested is not None else rid
                    pending.setdefault(key, check)
                continue
            proofs[origin, rid, link["proof"]["use"]] = link["proof"]
            check.update(automatic=True, proof=link["proof"])
            claimed.add(rid)
            if rid not in node.setdefault("reads", []):
                node["reads"].append(rid)
            if origin not in anchors:
                check["offGraph"] = True
            elif rid not in anchors[origin].setdefault("writes", []):
                anchors[origin]["writes"].append(rid)
        checks.append(check)
        if status == "verified" and not check.get("offGraph"):
            verified[origin, rid][reason] = None
    node["links"] = []
    for (origin, rid), reasons in verified.items():
        edge = {"from": origin, "rid": rid, "why": tr("; ", "；").join(reasons)}
        matches = [p for (src, r, _), p in proofs.items() if src == origin and r == rid]
        if matches:
            edge["proof"] = matches[0]  # Additional witnesses remain in checks.
        node["links"].append(edge)
    # One verified depth test must not settle a separate question about stencil on the same DSV.
    for rid, use in sorted(focus):
        answer = local_answer(row["bound"], rid, use) if row.get("bound") else None
        if answer:
            checks.append(dict(rid=rid, roles=[USAGE[use]], use=use, status=answer[0], reason=answer[1]))
            claimed.add(rid)
            continue
        if any((r, kind) == (rid, use) for _, r, kind in proofs):
            continue
        branch = branches_by_id.get(rid)
        if not branch or use == "resource" and frame_input(row, branch):
            continue
        check = pending.get((rid, use), {})
        checks.append(dict(check, rid=rid, roles=[USAGE[use]], status="open",
                           reason=check.get("reason") or _open_reason(row, branch), use=use))
        claimed.add(rid)
    for branch in branches_by_id.values():
        rid = branch["rid"]
        if rid in claimed and (requested is not None or not branch.get("error")):
            continue
        check = pending.get(rid, {}) if rid not in claimed else {}
        external = frame_input(row, branch)
        if requested is not None and rid not in requested and rid not in stops and not external:
            continue
        reason = stops.get(rid) or check.get("reason")
        if external and not reason:
            reason = tr("Only reads appear in this frame through this event. Treat as an external input; its pre-frame origin is unknown.", "本帧截至此事件只见读取，未见写入；作为外部输入，不推断帧前来源。")
        checks.append(dict(check, rid=rid, roles=branch["roles"], candidates=branch["candidates"],
                           status="boundary" if external or rid in stops else "open", external=external,
                           reason=reason or _open_reason(row, branch), error=bool(branch.get("error"))))
    if checks or followed is not None:
        node["checks"] = checks
