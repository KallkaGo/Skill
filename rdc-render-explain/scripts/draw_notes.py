"""Read fixed state and compare related submissions without merging their evidence."""
from collections import Counter, defaultdict

from attachments import color_target, comparison_name, has_stencil, ps_written_slots, stencil_label
from language import tr


def _blend(params):
    op, src, dst = (params.get(k) for k in ("op", "src", "dst"))
    if op in ("Min", "Minimum", "Max", "Maximum"):
        return tr("minimum", "取较小值") if op.startswith("Min") else tr("maximum", "取较大值")
    if not all((op, src, dst)):
        return None
    if op == "Add":
        name = {("One", "Zero"): tr("use source", "取源值"),
                ("One", "One"): tr("add to destination", "与旧值相加"),
                ("Zero", "One"): tr("keep destination", "保留旧值"),
                ("SrcAlpha", "InvSrcAlpha"): tr("blend by source alpha", "按源透明度混合"),
                ("DstCol", "Zero"): tr("multiply by destination color", "乘以目标颜色"),
                ("Zero", "SrcCol"): tr("multiply by source color", "乘以源颜色")}
        if (src, dst) in name:
            return name[src, dst]
    return tr(f"{op} (source {src}, destination {dst})", f"{op}（源 {src}，目标 {dst}）")


def _color_mode(target):
    mask = target.get("write_mask")
    if type(mask) is not int or not 0 <= mask <= 15:
        return
    if not mask:
        return tr("color writes disabled", "关闭颜色写入")
    channels = "".join(ch for i, ch in enumerate("RGBA") if mask & (1 << i))
    if target.get("logic_enabled") is True:
        if target.get("logic_op"):
            return tr(f"{channels} logic operation {target['logic_op']}", f"{channels} 逻辑运算 {target['logic_op']}")
        return
    if target.get("logic_enabled") is not False:
        return
    if target.get("enabled") is False:
        return tr(f"{channels} no blending", f"{channels} 不混合")
    if target.get("enabled") is not True:
        return
    rgb = _blend(target.get("color") or {}) if mask & 7 else None
    alpha = _blend(target.get("alpha") or {}) if mask & 8 else None
    if rgb and rgb == alpha:
        return f"{channels} {rgb}"
    parts = []
    if rgb:
        parts.append(f"{channels.rstrip('A')} {rgb}")
    if alpha:
        parts.append("A " + alpha)
    return tr(", ", "、").join(parts) or None


def pipeline(bound):
    """Only describe configuration, never coverage, visibility or the outcome of a comparison."""
    parts = []
    if bound.get("depth"):
        depth = bound.get("depth_state") or {}
        func = comparison_name(depth.get("func"))
        if depth.get("enabled") is True and func:
            write = {True: tr(", depth writes enabled", "，允许写深度"),
                     False: tr(", depth read-only", "，深度只读")}.get(depth.get("write"), "")
            parts.append(tr("Depth ", "深度 ") + func + write)
        if has_stencil(bound) and (bound.get("stencil_state") or {}).get("enabled") is True:
            parts.append(tr("Stencil ", "模板 ") + stencil_label(bound))
    # Report events store only effective targets; study rows keep the raw blend state.
    if "color_state" in bound:
        bound = dict(bound, blend=dict(independent_blend=bound.get("independent_blend"),
                                      targets=bound["color_state"]))
    slots = bound.get("rt_slots") or {}
    outputs = ps_written_slots(bound)
    groups = defaultdict(list)
    for slot in sorted(map(int, slots)):
        target = color_target(bound, slot)
        mode = _color_mode(target)
        if mode and (target.get("write_mask") == 0 or outputs is not None and slot in outputs):
            groups[mode].append(slot)
    for mode, ids in groups.items():
        label = ("RT" + tr(", ", "、").join(map(str, ids)) if len(ids) < 3 or ids[-1]-ids[0]+1 != len(ids)
                 else f"RT{ids[0]}–{ids[-1]}")
        parts.append(f"{label} {mode}")
    return tr("; ", "；").join(parts)


def measured(row, node):
    """Comparable lanes require the same stage, program, block extent, location and interpretation."""
    regs = node.get("registers", ())
    layout = {(v["stage"], v["sid"], v["binding"]): v["count"] for v in regs if "count" in v}
    lanes = {}
    for v in regs:
        if not v.get("auto") or "bits" not in v:
            continue
        stage, sid, name = v["stage"], v["sid"], v["binding"]
        count = layout.get((stage, sid, name.split("[")[0]))
        if count and row["bound"]["shaders"].get(stage) == sid:
            lanes[stage, name, sid, count, v["format"]] = v["bits"], v["value"]
    return lanes


def _textures(row):
    result = {}
    for stage, packet in row["bound"].get("stage_textures", {}).items():
        if (not packet.get("complete") or packet.get("errors")
                or (packet.get("eid"), packet.get("stage")) != (row["eid"], stage)):
            continue
        for t in packet["textures"]:
            loc = t.get("location") or {}
            slot = loc.get("slot")
            if t.get("usage") == "srv" and type(slot) is int:
                key = (stage, slot, loc.get("array_element"))
                result[key] = t["rid"] if key not in result else None
    return {k: v for k, v in result.items() if v}


def related_draws(rows):
    """Index the latest match per cue. No all-pairs search and no claim of object identity."""
    last = {}
    for row in rows:
        b = row.get("bound")
        if not b or row.get("type") not in ("Draw", "Dispatch"):
            continue
        if {"out_rt", "out_uav"}.intersection(b.get("truncated_fields", ())):
            continue
        if len(b.get("rt", ())) != len(b.get("rt_slots") or {}):
            continue
        stage = "cs" if row["type"] == "Dispatch" else "ps"
        targets = (tuple(sorted((b.get("rt_slots") or {}).items())), b.get("depth"), tuple(b.get("uav") or ()))
        if not any(targets):
            continue
        matches = Counter()
        program = None
        sid = b.get("shaders", {}).get(stage)
        if sid:
            key = targets, stage, sid
            program = last.get(key)
            last[key] = row["eid"]
        counts = b.get("counts") or {}
        if stage == "ps" and type(counts.get("idx")) is int and counts["idx"] > 0:
            for slot, rid in _textures(row).items():
                key = targets, slot, rid, counts["idx"], counts.get("inst"), b.get("topology")
                if key in last:
                    matches[last[key]] += 1
                last[key] = row["eid"]
        # At most one candidate per kind; break ties in favour of the nearest draw.
        by_slot = max(matches, key=lambda e: (matches[e], e), default=None)
        for eid in dict.fromkeys((program, by_slot)):
            if eid is None:
                continue
            reasons = [tr(f"same {stage.upper()}", f"共用 {stage.upper()}")] if eid == program else []
            if eid in matches:
                count = matches[eid]
                reasons.append(tr(f"same index count and matching textures in {count} slot{'s' if count > 1 else ''}",
                                  f"索引数及 {count} 个纹理槽的资源相同"))
            yield eid, row["eid"], tr(", ", "、").join(reasons)


def _changes(row):
    result = {}
    for slot, delta in row.get("_deltas", {}).items():
        for ch, (_, count) in delta["change"]["planes"].items():
            if ch in ("RGB", "A"):
                result[f"RT{slot}.{ch}"] = count
    return result


def _difference(left, right, first, second):
    a, b = left["bound"], right["bound"]
    for key, label in (("idx", tr("Indices", "索引")), ("inst", tr("Instances", "实例"))):
        x, y = ((v.get("counts") or {}).get(key) for v in (a, b))
        if x != y and x is not None and y is not None:
            yield f"{label} {x}→{y}"
    for stage in sorted(a["shaders"].keys() & b["shaders"].keys()):
        x, y = a["shaders"][stage], b["shaders"][stage]
        if x and y and x != y:
            yield stage.upper() + tr(" differs", " 不同")
    changed_slots = set()
    if left["type"] == "Draw":
        x, y = ((v.get("rasterizer") or {}).get("cull") for v in (a, b))
        if x and y and x != y:
            yield tr("Culling ", "剔除 ") + f"{x}→{y}"
        for field, label in (("depth_state", tr("Depth", "深度")), ("stencil_state", tr("Stencil", "模板"))):
            if a.get(field) and b.get(field) and a[field] != b[field]:
                if field == "stencil_state" and stencil_label(a) != stencil_label(b):
                    yield f"{label} {stencil_label(a)} → {stencil_label(b)}"
                else:
                    yield label + tr(" settings differ", "配置不同")
        for slot in sorted(map(int, a.get("rt_slots") or {})):
            ta, tb = color_target(a, slot), color_target(b, slot)
            if ta and tb and ta != tb:
                u, v = _color_mode(ta), _color_mode(tb)
                if u and v and u != v:
                    changed_slots.add(f"RT{slot}")
                    yield f"RT{slot} {u} → {v}"
        if not changed_slots and a.get("blend") and b.get("blend") and a["blend"] != b["blend"]:
            yield tr("Blend states differ", "混合状态不同")
    x, y = _textures(left), _textures(right)
    changed = [f"{stage} t{slot}" + (f"[{i}]" if i else "")
               for stage, slot, i in x.keys() & y.keys() if x[stage, slot, i] != y[stage, slot, i]]
    if changed:
        yield tr("Different textures: ", "换图 ") + tr(", ", "、").join(sorted(changed))
    x, y = _changes(left), _changes(right)
    changed = [k for k in x.keys() & y.keys() if x[k] != y[k]]
    if changed:
        changed.sort(key=lambda k: (k.split(".")[0] not in changed_slots, -abs(x[k]-y[k]), k))
        counts = tr(", ", "、").join(f"{k} {x[k]}→{y[k]}" for k in changed[:3])
        total = tr(f" ({len(changed)} total)", f" 等 {len(changed)} 项") if len(changed) > 3 else ""
        yield tr("Changed pixel counts: ", "差分像素 ") + counts + total
    x, y = measured(left, first), measured(right, second)
    common = x.keys() & y.keys()
    if common:
        diff = [k for k in sorted(common) if x[k][0] != y[k][0]]
        yield tr(f"Measured constant components that differ: {len(diff)} of {len(common)} compared",
                 f"共同实测常量 {len(common)} 项中 {len(diff)} 项不同")
        # Surface a change from each block before listing more matrix components.
        examples = {}
        for k in diff:
            examples.setdefault((k[0], k[1].split("[")[0]), k)
        for k in list(dict.fromkeys([*examples.values(), *diff]))[:4]:
            (before, u), (after, v) = x[k], y[k]
            if u == v:
                u, v = "0x" + before, "0x" + after
            yield f"{k[0].upper()} {k[1]} {u}→{v}"


def comparison_hints(rows, nodes):
    by_id = {node["eid"]: node for node in nodes}
    for src, eid, cue in related_draws(rows[e] for e in by_id):
        differences = list(_difference(rows[src], rows[eid], by_id[src], by_id[eid]))
        if differences:
            prefix = tr(f" ({cue}): ", f"（{cue}）：")
            yield f"E{src} → E{eid}" + prefix + tr("; ", "；").join(differences)
