"""Prepare a selected multi-draw study. A receipt contains observations, never a finished explanation."""
import base64
import io
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import groupby

from attachments import (color_target, comparison_name, destination_blend, old_color_needed,
                         stencil_label, stencil_may_reject)
from changes import mask_alpha
from collect import _plain, point_receipt
from contributions import binding_gaps, known_outputs
from draw_io import channel_counts, ordinary_operation
from draw_notes import comparison_hints, measured, pipeline, related_draws
from effect_focus import display_view
from evidence import verify
from fusion import FusionError, SessionFailure, inspect_bindings, timeline_mode, unwrap
from language import tr
from overview import WORK, add_previews, depth_label, empty_work, mrt_unwritten_reason, selected_rows
from pixels import FAILURES, component, failed, group_fragments, index_trace
from readings import expand_steps
from sources import proposals
from upstream import branch_writers, usage_timelines


def _even(rows, count):
    if len(rows) <= count:
        return rows
    return [rows[i*(len(rows)-1)//(count-1)] for i in range(count)]


async def locate(query, index):
    """Sample the boundaries of runs and keep short runs detailed, including unmarked D3D draws."""
    candidates = []
    for key, run in groupby(index["actions"], lambda r: (r["type"], r.get("marker"), r["name"].split("(")[0])):
        if key[0] not in WORK:
            continue
        rows = [row for row in run if not empty_work(row["name"])]
        candidates.extend(_even(rows, 6) if len(rows) > 32 else rows)
    subset = _even(candidates, 192)
    await inspect_bindings(query, subset)
    index["located"] = [r["eid"] for r in subset]
    return subset


def study_rows(index, selectors):
    chosen = set()
    for value in selectors:
        lo, _, hi = value.partition("-")
        if not lo.isdecimal() or int(lo) < 1 or hi and (not hi.isdecimal() or int(hi) < int(lo)):
            raise ValueError(f"Expected EID or inclusive range, got {value!r}")
        if hi:
            found = {a["eid"] for a in index["actions"] if int(lo) <= a["eid"] <= int(hi) and a["type"] in WORK}
            if not found:
                raise ValueError(f"No Draw/Dispatch in {value}")
            chosen.update(found)
        elif value != lo:
            raise ValueError(f"Missing range end: {value}")
        else:
            chosen.add(int(lo))
    return sorted(selected_rows(index, chosen, []), key=lambda r: r["eid"])


def short(rid):
    return (rid or "-").removeprefix("ResourceId::")


def repeated_runs(actions, minimum=3):
    """Keep gaps in the action index; a missing draw must break a run."""
    def key(r):
        b = r.get("bound")
        if not b or {"in_tex", "out_rt", "out_uav"}.intersection(b.get("truncated_fields", ())):
            return None
        packets = b.get("stage_textures")
        if not packets:
            return None
        if any(not p["complete"] or p["errors"] for p in packets.values()):
            return None
        return (r["type"], r["name"], r.get("marker"), b.get("marker"), b.get("counts"), b["shaders"], b.get("rt_slots"),
                b["rt"], b["depth"], b["uav"], b.get("blend"), b.get("depth_state"),
                b.get("stencil_state"), b.get("rasterizer"), b.get("topology"), b.get("diagnostic_epoch"),
                {s:p["textures"] for s, p in packets.items()})

    for same, run in groupby(actions, key):
        if same:
            group = list(run)
            if len(group) >= minimum:
                yield group


def repeat_hints(actions):
    for group in repeated_runs(actions):
        span = f"E{group[0]['eid']}–E{group[-1]['eid']}"
        yield tr(f"{span}: {len(group)} consecutive calls match in counts, shaders, listed textures and targets. "
                 "Check constants and intermediate results separately.",
                 f"{span} 连续 {len(group)} 次：提交量、程序、所列纹理和目标相同，另查常量与中间效果。")


def series_notes(index, evidence, nodes):
    """Compare only validated, measured lanes of the same program and register layout."""
    by_id = {node["eid"]: node for node in nodes}
    actions = (evidence.get(r["eid"], r) if r["eid"] in by_id else {"eid": r["eid"]} for r in index)
    notes = {}
    for rows in repeated_runs(actions, minimum=2):
        group = [by_id[r["eid"]] for r in rows]
        if any(binding_gaps(r["bound"]) or any(
                (p.get("eid"), p.get("stage")) != (r["eid"], stage)
                for stage, p in r["bound"]["stage_textures"].items()) for r in rows):
            continue
        values, gaps = [], []
        for row, node in zip(rows, group):
            lanes = measured(row, node)
            values.append(lanes)
            if node.get("constantGaps") or not lanes:
                gaps.append(row["eid"])
        common = set.intersection(*(set(v) for v in values))
        first, last = rows[0]["eid"], rows[-1]["eid"]
        if not common:
            continue
        changed = [k for k in sorted(common) if len({v[k][0] for v in values}) > 1]
        same = len(common) - len(changed)
        summary = tr(f"E{first}–E{last}: {len(rows)} consecutive calls. Constant components measured across "
                     f"all calls: {len(common)} ({same} bitwise identical, {len(changed)} changed).",
                     f"E{first}–E{last} 连续 {len(rows)} 次提交，共同取得的 {len(common)} 个常量分量中，"
                     f"{same} 个原始位相同，{len(changed)} 个变化。")
        if gaps or any(len(v) != len(common) for v in values):
            summary += tr(" Missing or incomparable components are excluded from the match count.",
                          "有缺测或不可比的分量，未计入相同项。")
        for k in changed[:4]:
            sequence = [v[k] for v in values]
            labels = [v for _, v in sequence]
            if len(set(labels)) < len(set(sequence)):
                labels = ["0x"+bits for bits, _ in sequence]
            if len(labels) > 6:
                labels = labels[:3] + ["…"] + labels[-2:]
            sequence_text = " → ".join(labels)
            summary += f" {k[0].upper()} {k[1]}" + tr(f" ({k[4]}): {sequence_text}.", f"（{k[4]}）：{sequence_text}。")
        if len(changed) > 4:
            summary += tr(" See the per-call constants for other changes.", "其余变化见逐笔常量。")
        notes[first] = summary
    return notes


def composite_hints(rows):
    """Suggest resource handoffs from sampled bindings, not a verified version chain."""
    siblings = defaultdict(set)
    outputs = {}
    for row in rows:
        b = row.get("bound")
        if not b:
            continue
        colors = {int(s): rid for s, rid in b.get("rt_slots", {}).items()
                  if not mrt_unwritten_reason(row, int(s), rid)}
        sampled = {t["rid"] for p in b["stage_textures"].values()
                   for t in p["textures"] if t["usage"] == "srv"}
        intermediates = sorted(sampled & outputs.keys())
        for slot, target in colors.items():
            shared = sampled & siblings[target]
            if shared and color_target(b, slot).get("enabled"):
                reads = ",".join(sorted(map(short, shared)))
                yield tr(f"E{row['eid']} possible composite: earlier MRT attachments {reads} are bound again "
                         f"for blending into {short(target)}.",
                         f"E{row['eid']} 叠加候选：重新绑定先前的 MRT 附件 {reads}，混合回 {short(target)}。")
            for rid in intermediates:
                src, inputs = outputs[rid]
                if target in inputs:
                    path = f"{short(target)} → {short(rid)} → {short(target)}"
                    yield f"E{src} → E{row['eid']}" + tr(f" possible write-back: {path}.", f" 回写候选：{path}。")
        attachments = set(colors.values())
        for target in attachments:
            siblings[target].update(attachments - {target})
        for rid in attachments.union(b.get("uav", ())):
            outputs[rid] = row["eid"], sampled


def inventory(rows, *, actions=None):
    brief = actions is not None
    lines = [tr("EID | Counts and culling | Shaders | Color / depth / UAV | Bound textures (not proof of sampling)",
                "EID | 提交量 正反面 | Shader | 颜色 / 深度 / UAV | 绑定的纹理（非采样证明）")]
    if brief:
        total = sum(r["type"] in WORK and not empty_work(r["name"]) for r in actions)
        if len(rows) < total:
            lines.append(tr(f"Sampled {len(rows)}/{total} draw and dispatch calls. Other events in the JSON index "
                            "may also contribute.",
                            f"抽样 {len(rows)}/{total} 笔 Draw / Dispatch，其余事件见 JSON 索引，未抽中不代表无贡献。"))
        lines.extend(composite_hints(rows))
        lines.extend(repeat_hints(actions))
        lines.extend(tr(f"E{src} / E{eid} comparison candidate: {cue}, same targets bound.",
                        f"E{src} / E{eid} 对照候选：{cue}，目标绑定相同。")
                     for src, eid, cue in related_draws(rows))
    for row in rows:
        b = row.get("bound")
        if not b:
            lines.append(f"E{row['eid']} " + (row.get("error") or tr("No bindings", "无绑定")))
            continue
        names = b.get("shader_names") or {}
        programs = " ".join(k + short(v) + (":" + " ".join(names[k].splitlines())[:100] if k in names else "")
                            for k, v in b["shaders"].items() if v)
        slots = b.get("rt_slots") or {}
        rt = ",".join(f"RT{s}={short(r)}" for s, r in slots.items())
        if len(slots) != len(b["rt"]):
            rt = tr("Incomplete slots: ", "槽位不全:") + ",".join(map(short, b["rt"]))
        depth = short(b.get("depth"))
        targets = f"{rt or '-'} / {depth} / {','.join(map(short,b['uav'])) or '-'}"
        inputs = []
        for stage, packet in b["stage_textures"].items():
            for t in packet["textures"]:
                reg = (t.get("location") or {}).get("slot", "?")
                label = "u" if t["usage"] == "uav" else "t"
                name = (t.get("resource_name") or "").replace("\n", " ")[:70]
                inputs.append(f"{stage}{label}{reg}={short(t['rid'])}" + (f":{name}" if name else ""))
            if not packet["complete"] or packet["errors"]:
                inputs.append(stage + tr(" incomplete", "不完整"))
        size = (b.get("counts") or {}).get("idx") or b.get("counts") or "-"
        face = (b.get("rasterizer") or {}).get("cull", "-")
        cull = tr("cull ", "剔")
        label = f"E{row['eid']} | {size} {cull}{face} | {programs} | {targets} | "
        if brief and len(inputs) > 4:
            inputs = inputs[:4]+[f"…{len(inputs)-4}"]
        blends = {s: color_target(b, int(s)) for s in slots}
        if brief:
            for slot, color in blends.items():
                if color.get("enabled"):
                    c = color.get("color") or {}
                    label += f"RT{slot} {c.get('op','?')}({c.get('src','?')},{c.get('dst','?')}) "
                    label += tr("write mask ", "写掩码") + f"{color.get('write_mask','?')} | "
        lines.append(label + " ".join(inputs))
        if not brief:
            state = b.get("depth_state") or {}
            detail = (tr(f"Depth {state} Stencil ", f"深度 {state} 模板 ") + stencil_label(b) + " "
                      if b.get("depth") else "")
            detail += " ".join(f"RT{s} {color}" for s, color in blends.items() if color)
            if b.get("truncated_fields"):
                detail += tr(" Truncated fields: ", " 摘要截断 ") + str(b["truncated_fields"])
            if detail:
                lines.append("  "+detail)
    return "\n".join(lines)


def write_text(path, content):
    with path.open("x", encoding="utf-8") as f:
        f.write(content)


def _image(url):
    from PIL import Image
    return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))


def _plane(masks, change, *channels, decoded=None):
    for channel in channels:
        idx, count = change["planes"].get(channel, (-1, 0))
        if count and idx >= 0:
            if decoded is not None and idx in decoded:
                return decoded[idx]
            with _image(masks[idx]) as image:
                plane = mask_alpha(image)
            if decoded is not None:
                decoded[idx] = plane
            return plane


def _inside(plane):
    from PIL import Image

    box = plane.getbbox()
    if not box:
        return None
    l, t, r, b = box
    # Avoid sampling an isolated speck on the very first row of a sparse
    # silhouette. Choose a dense tile, then snap to an actual native change.
    if (r-l)*(b-t) > 16000 and plane.histogram()[255]*8 < (r-l)*(b-t):
        reduced = plane.resize((max(1, plane.width//24), max(1, plane.height//24)), Image.Resampling.BOX)
        peak = reduced.getextrema()[1]
        if peak:
            x, y = min(((x, y) for y in range(reduced.height) for x in range(reduced.width)
                        if reduced.getpixel((x, y)) == peak),
                       key=lambda p: (p[0]-reduced.width//2)**2+(p[1]-reduced.height//2)**2)
            left, top = x*plane.width//reduced.width, y*plane.height//reduced.height
            crop = plane.crop((left, top, (x+1)*plane.width//reduced.width, (y+1)*plane.height//reduced.height))
            if crop.getbbox():
                i, j = _inside(crop)
                return left+i, top+j
    for y in ((t+b)//2, t):
        line = plane.crop((l, y, r, y+1)).tobytes()
        center = len(line)//2
        left, right = line.rfind(b"\xff", 0, center), line.find(b"\xff", center)
        x = min((i for i in (left, right) if i >= 0), key=lambda i: abs(i-center), default=None)
        if x is not None:
            return x+l, y


def _control(plane, point):
    x, y = point
    for step in range(1, 17):
        for i in (x+step, x-step):
            if 0 <= i < plane.width and not plane.getpixel((i, y)):
                return i, y


def _targets(b):
    return set(b["rt"] + b["uav"] + [b.get("depth")]) | {
        t["rid"] for p in b["stage_textures"].values() for t in p["textures"]}


def _mask_bits(plane):
    # Native deltas are binary. Keep one bit per pixel while looking across draws.
    return int.from_bytes(plane.convert("1", dither=0).tobytes(), "little")


def _region_color(colors, bound):
    """Before previews exist, show the broadest colour change, even on a sparse MRT."""
    for channel in ("RGB", "A"):
        choices = {}
        for slot, delta in colors.items():
            idx, count = delta["change"]["planes"].get(channel, (-1, 0))
            if idx >= 0 and count:
                choices[slot] = count, destination_blend(color_target(bound, slot)), -slot
        if choices:
            return max(choices, key=choices.get), channel


def _stencil_pairs(markers, colors, bound, color_plane, size, matches, points):
    """Select spatial probes only. Unselected writes/clears still require history checks."""
    from PIL import Image

    def pick(bits, rid):
        data = bits.to_bytes(((size[0]+7)//8)*size[1], "little")
        area = Image.frombytes("1", size, data)
        # A history runs to the last use of the attachment. Reuse an interior
        # sample on both targets first; keep thin edges on the native picker.
        depth = points.get(bound["depth"], {})
        color = points.get(rid, {})
        common = [p for p in color if p in depth]
        for x, y in dict.fromkeys([*common, *depth, *color]):
            if area.getpixel((x, y)) and area.crop((x-1, y-1, x+2, y+2)).getextrema()[0]:
                return x, y
        return _inside(area.convert("L"))

    # RGB and alpha can move independently. Compare the union per attachment,
    # never use an RT0 coordinate as evidence of a different MRT's write.
    # If several outputs have identical coverage, sample the one whose blend
    # depends on the old colour. Don't spend an extra history on a duplicate mask.
    def priority(slot):
        return (not destination_blend(color_target(bound, slot)), slot)

    targets = {}
    for slot in sorted(colors, key=priority):
        rid = bound["rt_slots"].get(str(slot))
        bits = 0
        for channel in ("RGB", "A"):
            plane = color_plane(slot, channel)
            if plane is not None and plane.size == size and matches(rid, plane):
                bits |= _mask_bits(plane)
        if bits:
            targets.setdefault(bits, (slot, rid))
    if not targets:
        return

    # Break ties (including disjoint masks) with the broader colour change
    # rather than preferring a nearly unchanged low-numbered slot.
    by_coverage = sorted(targets, key=int.bit_count, reverse=True)
    # Prefer dedicated marks, then the largest actual intersection. A stencil
    # rejection may also leave *no* intersection, so keep a marked-only control.
    ranked = []
    for origin, (mask, dedicated) in markers.items():
        color = max(by_coverage, key=lambda bits: (mask & bits).bit_count())
        count = (mask & color).bit_count()
        if dedicated or count:
            ranked.append((dedicated, count, origin, mask, color))
    for _, count, origin, mask, color in sorted(ranked, reverse=True)[:2]:
        slot, rid = targets[color]
        label = tr(f"Spatial candidate: RT{slot} and E{origin} stencil changes overlap at {count} pixels",
                   f"空间候选 RT{slot} 与 E{origin} 模板变化交集 {count}")
        candidates = []
        for area, name in ((mask & color, tr("overlap ", "交集")),
                           (mask & ~color, tr("earlier stencil change only ", "仅前次模板变化")),
                           (color & ~mask, tr("current color change only ", "仅本次颜色变化"))):
            if area and len(candidates) < 2:
                p = pick(area, rid)
                candidates.append(p)
                label += f" {name}{p}"
        yield origin, slot, rid, candidates, label


def _observations(active, masks, infos, *, regions=None, flip_y=False, probe_eids=None):
    """Keep mask measurements for every draw; request histories only for causal questions."""
    from PIL import Image, ImageDraw, ImageOps

    points, ends, deferred = defaultdict(dict), {}, {}

    def matches(rid, plane):
        info = infos.get(rid)
        return info and _plain(info) and (info["width"], info["height"]) == plane.size

    def collect(rid, plane, candidates):
        if matches(rid, plane):
            points[rid].update(dict.fromkeys(candidates))

    lines, markers = [], defaultdict(dict)
    last_test = {r["bound"]["depth"]: r["eid"] for r in active
                 if (probe_eids is None or r["eid"] in probe_eids)
                 and r.get("_deltas") and r["bound"].get("depth") and stencil_may_reject(r["bound"])}
    previous_marker = None
    if regions and active:
        cols = min(5, len(active))
        atlas = Image.new("RGB", (cols*232, ((len(active)+cols-1)//cols)*150), "#141920")
        draw = ImageDraw.Draw(atlas)
    for i, row in enumerate(active):
        eid, b = row["eid"], row["bound"]
        probe = probe_eids is None or eid in probe_eids
        dsv = b.get("depth")
        for rid in _targets(b):
            ends[rid] = eid
        # A later SRV binding warrants a lead at the producer's own coordinate,
        # not a claim that the consumer sampled there.
        for packet in b["stage_textures"].values():
            for tex in packet["textures"]:
                rid = tex["rid"]
                if probe and tex["usage"] == "srv" and rid in deferred:
                    points[rid][deferred.pop(rid)] = None
        colors = row.get("_deltas", {})
        ds = row.get("_ds_delta")
        labels = []
        outputs = list(colors.items())
        if ds:
            outputs.append(("DS", ds))
        for slot, delta in outputs:
            counts = delta["change"]["planes"]
            name = "RT"+str(slot) if slot != "DS" else "DS"
            if delta["change"].get("basis") == "preview":
                name += tr(" preview", "预览")
            channels = (("D", "R"), ("S", "G")) if slot == "DS" else (("RGB", "RGB"), ("A", "A"))
            labels.append(name+" "+"/".join(f"{label}:{counts[k][1]}" for label, k in channels if k in counts))
            if pair := delta["change"].get("transition"):
                labels[-1] += tr(" Stencil ", " 模板 ") + f"{pair[0]}→{pair[1]}"
        # The locator and probes use the same full-resolution masks.
        decoded = {}

        def color_plane(slot, *channels):
            return _plane(masks, colors[slot]["change"], *channels, decoded=decoded)

        # An explicit question can target a draw with no RT0. Merely showing
        # its sparse attachment in the locator must not schedule extra probes.
        sparse_focus = probe_eids is not None and probe and "0" not in b.get("rt_slots", {})
        selection = _region_color(colors, b) if regions or sparse_focus else None
        primary_slot = selection[0] if sparse_focus and selection else 0
        rt = b.get("rt_slots", {}).get(str(primary_slot))
        current = color_plane(primary_slot, "RGB", "A") if primary_slot in colors else None
        stencil = _plane(masks, ds["change"], "G") if ds else None
        depth = _plane(masks, ds["change"], "R") if ds else None
        primary = current or stencil or depth
        if regions:
            x, y = i%cols*232, i//cols*150
            if selection:
                slot, channel = selection
                label, display = f"RT{slot} {channel}", color_plane(slot, channel)
            else:
                display = stencil or depth
                label = "stencil" if stencil else "depth" if depth else "no mask"
            if display:
                tile = ImageOps.contain(display, (224, 126), Image.Resampling.BOX)
                # Keep thin contours legible in this locator only, never in the actual masks.
                tile = tile.point([0] + [max(144, v) for v in range(1, 256)])
                if flip_y:
                    tile = ImageOps.flip(tile)
                atlas.paste(tile, (x+(232-tile.width)//2, y+(130-tile.height)//2))
            draw.text((x+5, y+131), f"E{eid}   {label}", fill="#d5ecff")
        state = b.get("depth_state") or {}
        depth_test = (dsv and state.get("enabled") is not False
                      and comparison_name(state.get("func")) != "AlwaysTrue")
        marker = stencil is not None and current is None
        stencil_test = dsv and stencil_may_reject(b)
        need_ds = depth_test or stencil_test or stencil is not None
        gate_control = None
        if primary:
            hit = _inside(primary)
            candidates = [hit]
            bounds = primary.getbbox()
            labels.append(tr(f"hit {hit} bounds {bounds}", f"命中{hit} 框{bounds}"))
            # A depth change elsewhere does not explain the colour at this hit.
            depth_written = (state.get("write") is True and depth and depth.size == primary.size
                             and depth.getpixel(hit))
            gate = stencil_test or (depth_test and not depth_written)
            target = color_target(b, primary_slot)
            if probe and (target.get("enabled") or target.get("logic_enabled") or marker):
                control = _control(primary, hit)
                if control:
                    candidates.append(control)
                    labels.append(tr("unchanged neighbor ", "邻近未变") + str(control))
            elif probe and gate:
                gate_control = _control(primary, hit)
            if current:
                deferred.pop(rt, None)
            if depth:
                deferred.pop(dsv, None)
            if probe and (gate or marker or old_color_needed(b, primary_slot) or rt in row["_issues"]):
                collect(rt, primary, candidates)
            elif current and matches(rt, current):
                deferred[rt] = hit
            if probe and need_ds:
                collect(dsv, primary, candidates)
            elif depth and matches(dsv, depth):
                deferred[dsv] = _inside(depth) if current else hit
        for slot in colors if probe else ():
            target = color_target(b, slot)
            if slot == primary_slot or not (target.get("enabled") or target.get("logic_enabled")):
                continue
            # An independently blended MRT may change in a different region.
            plane = color_plane(slot, "RGB", "A")
            if plane:
                hit = _inside(plane)
                control = _control(plane, hit)
                pair = [hit, control] if control else [hit]
                collect(b["rt_slots"][str(slot)], plane, pair)
                if need_ds:
                    collect(dsv, plane, pair)
        # Let intersection probes reuse this draw's primary and blend probes too.
        if probe and stencil_test and markers.get(dsv) and colors:
            size = infos[dsv]["width"], infos[dsv]["height"]
            pairs = _stencil_pairs(markers[dsv], colors, b, color_plane, size, matches, points)
            for origin, slot, rid, xy, label in pairs:
                labels.append(label)
                points[rid].update(dict.fromkeys(xy))
                points[dsv].update(dict.fromkeys(xy))
                if slot == primary_slot and origin == previous_marker:
                    gate_control = None
        if gate_control:
            labels.append(tr("unchanged neighbor ", "邻近未变") + str(gate_control))
            collect(rt, primary, [gate_control])
            collect(dsv, primary, [gate_control])
        previous_marker = eid if marker else None
        if eid >= last_test.get(dsv, 0):
            markers.pop(dsv, None)
        elif stencil is not None and matches(dsv, stencil):
            # A draw can test and then change stencil. Retire the changed
            # coordinates only after pairing, retaining disjoint older marks.
            changed = _mask_bits(stencil)
            keep = ~changed
            markers[dsv] = {e: (remaining, dedicated) for e, (bits, dedicated) in markers[dsv].items()
                            if (remaining := bits & keep)}
            dedicated = not any(count for delta in colors.values()
                                for _, count in delta["change"]["planes"].values())
            markers[dsv][eid] = changed, dedicated
        labels.extend(f"{short(k)}:{v}" for k, v in row["_issues"].items())
        lines.append(f"E{eid} "+ " · ".join(labels))
    if regions and active:
        with regions.open("xb") as f:
            atlas.save(f, "PNG", compress_level=1)
    return {tr(f"Pixel {rid}", f"像素 {rid}"): dict(rid=rid, eid=ends[rid], points=list(xy))
            for rid, xy in points.items()}, lines


def relation_hints(rows, traces):
    """Local leads only. The final report must still check the requested timelines."""
    known = {r["eid"]: dict(eid=r["eid"], bound=r["bound"]) for r in rows}
    by_rid = defaultdict(list)
    for name, trace in traces.items():
        by_rid[trace["rid"]].append((name, trace))
    for eid, row in known.items():
        leads = defaultdict(dict)
        # A later pass can change just one channel between a selected draw
        # and the next SRV read. Keep the lead separate from verified links.
        inputs = {t["rid"] for p in row["bound"]["stage_textures"].values()
                  for t in p["textures"] if t["usage"] == "srv"}
        for rid in sorted(inputs & by_rid.keys()):
            outside = branch_writers(traces, row, rid).keys() - known.keys()
            if outside:
                events = " ".join(f"E{e}" for e in sorted(outside))
                yield f"E{eid} resource:{short(rid)} " + tr(
                    f"possible writers outside the graph: {events}. Check the version and components with focusSources.",
                    f"图外写入候选 {events}，用 focusSources 核对资源版本和分量。")
        for link in proposals({"eid":eid}, row, known, known, by_rid):
            source, rid, proof = link["from"], link["rid"], link["proof"]
            use = proof["use"]
            if use != "resource":
                status, _, _ = verify(link, row, known[source], {}, traces, rid in known_outputs(known[source]))
                if status != "verified":
                    continue
            leads[use, rid].setdefault(source, proof["xy"])
        for (use, rid), points in leads.items():
            examples = " ".join(f"E{src}({x},{y})" for src, (x,y) in points.items())
            yield f"E{eid} {use}:{short(rid)} ← {examples}"


def pixel_digest(traces, rows):
    picked = {r["eid"] for r in rows}
    ds = {r["bound"].get("depth") for r in rows}
    lines = [tr("Upstream candidates (use:RID ← earlier write points). Verify timelines with focusSources. "
                "The coordinates for resource links are not sample locations.",
                "上游候选（用途:RID ← 先前写入点）。用 focusSources 核实时间线；resource 坐标不是采样位置。")]
    lines.extend(relation_hints(rows, traces))
    lines.append(tr("Native texture coordinates. Value before the first fragment → value after the last. "
                    "Brackets count failure flags per fragment. A dash or omission does not establish a write.",
                    "原始纹理坐标。首片元前值→末片元后值；方括号按片元统计失败标记，— 或省略不代表写入。"))
    for name, trace in traces.items():
        rid, fmt = trace["rid"], trace["info"]["format"]
        channels = ("depth", "stencil") if rid in ds else tuple(c for c in "RGBA" if c in fmt.split("_")[0])
        lines.append(f"## {name} · {rid} · E{trace['end']} · {','.join(channels)}")
        def values(mod):
            result = [component(mod, k, fmt) for k in channels]
            return "/".join(f"{v:.5g}" if v is not None else "?" for v in result)
        for xy, sample in trace["points"].items():
            prefix = f"{xy[0]},{xy[1]} "
            if not sample["complete"] or sample.get("conflicts"):
                lines.append(prefix + tr("Incomplete or conflicting history; unusable as evidence.",
                                         "历史不完整或冲突，不能作为依据"))
                continue
            events = []
            for e, group in group_fragments(sample).items():
                before, after = values(group[0].get("preMod")), values(group[-1].get("postMod"))
                if e not in picked and before == after and not any(f.get("shaderDiscarded") is True for f in group):
                    continue
                reasons = Counter("/".join(FAILURES[k] for k in failed(f)) or "—" for f in group)
                verdict = "" if reasons == {"—":1} else "["+",".join(
                    r if count == 1 else f"{r}×{count}" for r, count in reasons.items())+"]"
                events.append(f"{e}{verdict}:{before}"+("→"+after if before != after else ""))
            lines.append(prefix + " ".join(events))
    return "\n".join(lines)


def preview_hints(rows):
    """Views we can start while collecting the comparison pairs."""
    written = {rid for row in rows for rid in known_outputs(row)}
    seen, hints = set(), {}
    for row in rows:
        bound = row["bound"]
        node = {}
        add_previews(node, row, include_depth=True)
        textures = {t["rid"]: t for p in bound.get("stage_textures", {}).values() for t in p["textures"]}
        views = hints[row["eid"]] = {}
        for view in node.get("views", ()):
            rid = view["rid"]
            # Wait for the version proofs before scheduling repeated static inputs.
            if view.get("unwritten") or rid in seen and rid not in written:
                continue
            seen.add(rid)
            if view.get("role") != "input":
                # Study.probe requests full-size pairs for RT0 and writable depth.
                pair = view.get("slot") == 0 or rid == bound.get("depth")
                views[rid] = (pair, None if pair else view.get("thumb"), None)
            elif rid in textures:
                t = textures[rid]
                if (t.get("format") and all(type(t.get(k)) is int and t[k] > 0 for k in ("width", "height"))
                        and t.get("samples") == t.get("array_size") == t.get("depth") == 1):
                    views[rid] = (False, view.get("thumb"), dict(format=t["format"], width=t["width"],
                                                               height=t["height"], ms_samples=1, depth=1))
    return hints


class Study:
    """Publish evidence as soon as each phase finishes, before the much slower media pass."""

    def __init__(self, out, stamp, targets, phase, *, flip_y=False, probe_eids=None):
        self.out, self.stamp, self.targets, self.phase = out, stamp, targets, phase
        self.flip_y = flip_y
        self.probe_eids = set() if targets else probe_eids
        self.receipts, self.views, self.descriptors = {}, {}, {}

    def writing(self, nodes, rows, programs, summaries):
        lines = [tr("Consecutive calls · Compare only components measured across all calls. See .deltas.txt for each call.",
                    "连续提交 · 仅比较共同实测分量；逐笔差分见 .deltas.txt"), *summaries.values(),
                 tr("Draw comparisons · Matching data alone does not establish object identity or a dependency. "
                    "Compare only measurements available for both calls.",
                    "跨绘制对照 · 候选不代表同一对象或存在依赖；仅比较共同取得的数据"),
                 *comparison_hints(rows, nodes),
                 tr("Pipeline settings · Added automatically to empty notes. Check differences for actual changes "
                    "and pixel history for pass/fail results.",
                    "管线设置 · 自动进入空白 note；实际变化看差分，通过或拒绝看像素历史")]
        for node in nodes:
            row = rows[node["eid"]]
            if row["type"] == "Draw" and (text := pipeline(row["bound"])):
                lines.append(f"E{row['eid']} {text}")
        lines.append(tr("Suggested operations · Use null only after confirming a routine draw. "
                        "Write the tour, key shader explanations and causal claims yourself.",
                        "处理句候选 · 作者确认普通绘制后才可用 null；导览、关键程序和因果说明仍须手写"))
        for node in nodes:
            eid = node["eid"]
            op = ordinary_operation(rows[eid], programs)
            if op and _isolated(self.views.get(str(eid), ()), op[2]):
                lines.append(f"E{eid} {op[0]}")
        write_text(self.out.with_suffix(".writing.txt"), "\n".join(lines) + "\n")
        self.phase("writing")

    async def probe(self, query, rows, anchors, traces, events, info_for, infos, masks):
        for row in rows:
            eid, b = row["eid"], row["bound"]
            views = []
            dsv = b.get("depth")
            if 0 in row.get("_deltas", {}):
                delta = row["_deltas"][0]
                views.append(dict(rid=b["rt_slots"]["0"], label=tr("Color attachment 0", "颜色附件 0"), slot=0,
                                  before=delta["deltaFrom"], isolate=True))
            if depth := row.get("_ds_delta"):
                candidates = {}
                add_previews(candidates, row, include_depth=True)
                view = next((v for v in candidates.get("views", ()) if v["rid"] == dsv), None)
                # Preserve the read-only attachment role, even when its two snapshots match.
                if view and view.get("role") != "input":
                    views.append(dict(rid=dsv, label=view["label"], before=depth["deltaFrom"], isolate=True))
            if views:
                self.views[str(eid)] = [dict(v) for v in views]
                anchors[eid]["views"] = views
        planned, summary = _observations(rows, list(masks), infos, probe_eids=self.probe_eids,
                                         regions=self.out.with_suffix(".regions.png"), flip_y=self.flip_y)
        for eid, audit in self.descriptors.items():
            resources = []
            for page in audit["pages"]:
                for item in page["items"]:
                    loc = item.get("location") or {}
                    rid = (item.get("resource") or {}).get("rid")
                    if rid and loc.get("category") == "srv":
                        resources.append(f"{loc.get('stage')} t{loc.get('binding')}={short(rid)}")
            summary.append(f"E{eid} " + tr("Truncation follow-up (descriptors only, not proof of access): ",
                                         "截断补查（只列描述符，非动态访问证明）：") + " ".join(resources)
                           + " " + audit.get("reason", ""))
        write_text(self.out.with_suffix(".deltas.txt"), "\n".join(summary))
        self.phase("differences")
        for name, request in (self.targets or planned).items():
            end, rid, xy = request["eid"], request["rid"], request["points"]
            if (type(end) is not int or end not in events or not isinstance(name, str)
                    or not name or name in traces or not isinstance(xy, list)):
                raise ValueError(f"Invalid study observation: {name}")
            try:
                info = await info_for(end, rid)
                # Keep cold histories in pairs so the GUI can still service heartbeats.
                data = await point_receipt(query, self.stamp, rid, end, info, xy, group_size=2)
                traces[name] = index_trace(data, self.stamp)
                self.receipts[name] = data
            except SessionFailure:
                raise
            except FusionError as exc:
                if self.targets:
                    raise
                for row in rows:
                    if rid in _targets(row["bound"]):
                        row["_issues"][rid] = str(exc)[:180]
        write_text(self.out.with_suffix(".pixels.txt"), pixel_digest(traces, rows))
        self.phase("pixels")


def identical_versions(reads, history):
    """Map repeated reads to the first snapshot only with a continuous, read-only version."""
    aliases = {}
    origin, version = None, None
    for e, group in groupby(history, lambda item: item["eid"]):
        entries = list(group)
        # None denotes the capture's initial contents. A missing field is not that assertion.
        current = entries[0].get("version_eid")
        if (current is not None and (type(current) is not int or not 0 <= current <= e)
                or any(item["type"] != "read" or not item["usage"].endswith("_Resource")
                       or "version_eid" not in item or item["version_eid"] != current for item in entries)):
            origin = None
            continue
        if version != current:
            origin = None
        if e not in reads:
            continue
        if origin is None:
            origin, version = e, current
        elif e > origin:
            aliases[e] = origin
    return aliases


async def same_inputs(query, spec, sizes, written, cache, *, warm=None):
    """Never coalesce across writes, incomplete timelines, differing preview sizes or selections."""
    reads = defaultdict(set)
    for node in spec["nodes"]:
        eid = node["eid"]
        for v in node.get("views", ()):
            rid = v["rid"]
            if v.get("role") == "input" and rid not in written and v["key"] == f"{eid}/{rid}":
                reads[rid].add(eid)
    limits = {r: max(eids) for r, eids in reads.items()
              if len(eids) > 1 and (not warm or not all(warm(eid, r) for eid in eids))}
    budget = spec["sourceCompletion"]["query_budget"]
    left = budget["limit"] - budget["spent"]
    if not limits or left < len(limits)+1:
        return {}
    try:
        with cache.remaining_budget(budget):
            if timeline_mode(unwrap(await query("list_backend_tools"))) != "offset":
                return {}
            timelines = await usage_timelines(query, limits, offsets=True)
    except SessionFailure:
        raise
    except FusionError:
        return {}
    aliases = {}
    for rid, (_, history, error) in timelines.items():
        if error:
            continue
        for eid, first in identical_versions(reads[rid], history).items():
            key, source = f"{eid}/{rid}", f"{first}/{rid}"
            if sizes[key] == sizes[source]:
                aliases[key] = source
    return aliases


def sheet(spec, output):
    """A local inspection aid, never a replacement for the original-resolution viewer."""
    from PIL import Image, ImageDraw, ImageOps

    nodes = spec["nodes"]
    cols = min(4, len(nodes))
    result = Image.new("RGB", (cols*320, ((len(nodes)+cols-1)//cols)*206), "#131821")
    draw = ImageDraw.Draw(result)

    def tile(node):
        view = display_view(node, spec["images"])
        label = f"E{node['eid']}"
        image = None
        if view:
            pic = spec["images"][view["key"]]
            change = view.get("change")
            plane = _plane(spec["masks"], change, "RGB", "A") if change else None
            channels = (change or {}).get("planes", {})
            alpha_only = channels.get("A", (-1, 0))[1] and not channels.get("RGB", (-1, 0))[1]
            stencil = pic.get("stencil") if channels.get("G", (-1, 0))[1] else None
            if stencil:
                plane = _plane(spec["masks"], change, "G")
            with _image(stencil or (alpha_only and pic.get("alpha")) or pic["rgb"]) as image:
                image = image.convert("RGB")
            if plane:
                box = plane.getbbox()
                image = ImageOps.fit(image, plane.size) if plane.size != image.size else image
                if box != (0, 0, *plane.size):
                    image, plane = image.crop(box), plane.crop(box)
                image = Image.composite(image, Image.new("RGB", image.size, "#363e49"), plane)
                label += f"   #{short(view['rid'])}   delta {box[0]},{box[1]}..{box[2]},{box[3]}"
            else:
                label += f"   #{short(view['rid'])}   cumulative"
            if view.get("flipY"):
                image = ImageOps.flip(image)
            image = ImageOps.contain(image, (312, 176))
        return image, label

    # Decode independent previews locally. Only the caller paints the shared sheet.
    with ThreadPoolExecutor(max_workers=3) as pool:
        for i, (image, label) in enumerate(pool.map(tile, nodes)):
            left, top = i%cols*320, i//cols*206
            if image is not None:
                result.paste(image, (left+(320-image.width)//2, top+4+(176-image.height)//2))
            draw.text((left+8, top+183), label, fill="#d5ecff")
    with output.open("xb") as f:
        result.save(f, "PNG", compress_level=1)


def _key_events(spec, data):
    key = {spec[k] for k in ("start", "highlight") if k in spec}
    key.update(int(s.split(":")[0]) for s in data.get("readingPlan", {}).get("required", ()))
    for node in spec["nodes"]:
        if isinstance(node.get("links"), list):
            key.update(link["from"] for link in node["links"] if isinstance(link, dict) and "from" in link)
        guide = node.get("guide")
        if isinstance(guide, dict) and isinstance(guide.get("steps"), list):
            key.update(s[0] for s in guide["steps"] if isinstance(s, list) and s and type(s[0]) is int)
    return key


def _include_study(spec, data):
    """Insert facts-only nodes in execution order. Never synthesize a guide or an effect."""
    if spec["mode"] != "region" or any("range" in n for n in spec["nodes"]):
        raise ValueError("includeStudy requires a region with individual event anchors")
    authored = {n["eid"]: n for n in spec["nodes"]}
    if len(authored) != len(spec["nodes"]) or list(authored) != sorted(authored):
        raise ValueError("Study anchors must be unique and increasing")
    rows = {r["eid"]: r for r in data["actions"]}
    if missing := _key_events(spec, data) - authored.keys():
        raise ValueError(f"Author the key events explicitly: {sorted(missing)}")
    added = rows.keys() - authored.keys()
    chapter = next((n["chapter"] for n in spec["nodes"] if n.get("chapter")), None)
    nodes = []
    for eid in sorted(rows):
        if eid in authored:
            node = authored[eid]
            chapter = node.get("chapter") or chapter
        else:
            row = rows[eid]
            bound = row["bound"]
            title = tr("Compute dispatch", "计算调度") if row["type"] == "Dispatch" else tr("Draw", "绘制")
            if bound.get("uav"):
                count = len(bound["uav"])
                title += tr(f" · {count} UAV{'s' if count > 1 else ''} bound", f" · 绑定 {count} 个 UAV")
            elif bound.get("rt"):
                count = len(bound["rt"])
                title += tr(f" · {count} color attachment{'s' if count > 1 else ''}", f" · {count} 个颜色附件")
            elif bound.get("depth"):
                title += tr(" · Depth/stencil attachment", " · 深度模板附件")
            node = dict(eid=eid, title=title)
            if chapter:
                node["chapter"] = chapter
        nodes.append(node)
    spec["nodes"] = nodes
    return added


def apply_study(spec, data, programs):
    """Fill comparison neighbours and quotations only. Meanings and causal claims come from the author."""
    if data.get("schema") != "rdc-study/1":
        raise ValueError("--study expects a completed study receipt")
    spec.setdefault("flipOutputs", data["flipOutputs"])
    valid = {r["eid"]: r for r in data["actions"]}
    for node in spec["nodes"]:
        eid = node["eid"]
        if eid not in valid:
            raise ValueError(f"E{eid}: not in selected study")
        original = {v["rid"] for v in node.get("views", ())}
        for v in data["comparisons"].get(str(eid), ()):
            if v["rid"] not in original:
                view = dict(v)
                bound = valid[eid].get("bound") or {}
                # Only relabel generated comparisons; keep authored views and custom labels intact.
                label = view.get("label", "")
                if view.get("slot") == 0 and label in ("Color attachment 0", "颜色附件 0"):
                    view["label"] = tr("Color attachment 0", "颜色附件 0")
                elif view["rid"] == bound.get("depth"):
                    base, _, suffix = label.partition(" · ")
                    if (base in ("Depth writable", "Depth read-only", "Depth / Stencil", "深度可写", "深度只读", "深度 / 模板")
                            and suffix in ("", "Stencil writable", "Stencil writes disabled", "模板可写", "模板禁写")):
                        view["label"] = depth_label(bound)
                node.setdefault("views", []).append(view)
        if "code" in node:
            node["code"] = [expand_steps(eid, c, programs) if "parts" in c else c for c in node["code"]]
    if spec.get("mode") == "region":
        _expand_story(spec["nodes"])
    include = spec.pop("includeStudy", False)
    if type(include) is not bool:
        raise ValueError("includeStudy must be a boolean")
    return _include_study(spec, data) if include else set()


def _expand_story(nodes):
    """Reuse authored sentences only. No automatic state or resource list becomes a tour step."""
    by_id = {n["eid"]: n for n in nodes}
    for n in nodes:
        if isinstance(n.get("story"), str):
            n["story"] = ["", n["story"], ""]
    for n in nodes:
        guide = n.get("guide")
        if not isinstance(guide, dict) or not isinstance(guide.get("steps"), list):
            continue
        for i, step in enumerate(guide["steps"]):
            if type(step) is int and step in by_id:
                step = [step, by_id[step].get("title")]
            if isinstance(step, list) and len(step) == 2 and type(step[0]) is int:
                story = by_id.get(step[0], {}).get("story")
                if not isinstance(story, list) or len(story) != 3 or not story[1]:
                    raise ValueError(f"E{n['eid']}: guide step E{step[0]} needs an authored story[1]")
                guide["steps"][i] = [*step, story[1]]


def _isolated(views, targets):
    return all(any(v.get("rid") == rid and v.get("role") != "input"
                   and v.get("isolate") and v.get("before") for v in views) for rid in targets)


def study_scope(data, spec):
    """Compare against the selection, not just the resulting nodes. Subset reports remain legal."""
    nodes = {n["eid"]: n for n in spec["nodes"]}
    missing, slots, resources = [], {}, {}
    for row in data["actions"]:
        eid = row["eid"]
        if eid not in nodes:
            missing.append(eid)
            continue
        seen = {(str(v.get("slot")), v["rid"]) for v in nodes[eid].get("views", ()) if v.get("role") != "input"}
        expected = (row.get("bound") or {}).get("rt_slots") or {}
        absent = [int(s) for s, rid in expected.items() if (str(s), rid) not in seen]
        if absent:
            slots[eid] = sorted(absent)
        unseen = set(known_outputs(row)) - {rid for _, rid in seen}
        if unseen:
            resources[eid] = sorted(unseen)
    return dict(selected=len(data["actions"]), missing_nodes=missing, missing_rt_slots=slots,
                missing_output_views=resources)


def fill_operations(spec, data, programs):
    """Only an explicit null requests the static summary. Unfinished drafts still fail validation."""
    rows = {r["eid"]: r for r in data["actions"]}
    key = _key_events(spec, data)
    planned = {}
    for node in spec["nodes"]:
        eid, story = node["eid"], node.get("story")
        if not isinstance(story, list) or len(story) != 3 or story[1] is not None:
            continue
        op = ordinary_operation(rows[eid], programs)
        if (not op or eid in key or any(node.get(k) for k in
                ("guide", "materials", "links", "focusSources", "boundaries", "range", "code", "reads", "writes"))
                or not _isolated(node.get("views", ()), op[2])):
            raise ValueError(f"E{eid}: write story[1] manually; automatic sampling and output descriptions "
                             "require a routine draw with complete evidence")
        story[1] = op[0]
        planned[eid] = op
    return planned


def confirm_operations(planned, spec, rows, programs):
    for node in spec["nodes"]:
        eid = node["eid"]
        if eid not in planned:
            continue
        _, inputs, outputs = planned[eid]
        io = node.get("io", {})
        views = {v["rid"]: v for v in node.get("views", ()) if v.get("role") != "input"}
        if (ordinary_operation(rows[eid], programs) != planned[eid]
                or any(not any(s.get("state") in ("code", "observed") and s.get("binding") == binding
                               and s.get("symbol") == symbol and s.get("sid") == sid
                               for s in io.get("inputs", {}).get(rid, {}).get("slots", ()))
                       for rid, binding, symbol, sid in inputs)
                or not _isolated(views.values(), outputs)
                or any(io.get("outputs", {}).get(rid, {}).get("state") not in ("written", "unchanged", "preview", "quiet")
                       or not (views[rid].get("change") or {}).get("planes") for rid in outputs)):
            raise ValueError(f"E{eid}: final inputs or per-channel differences do not support the proposed "
                             "operation; review them and write story[1] manually")


def _input_facts(bound, inputs):
    groups = defaultdict(list)
    for rid, item in inputs.items():
        states = {s["state"] for s in item.get("slots", ())}
        if states:
            label = (tr("Observed access", "观测到访问") if "observed" in states else
                     tr("Read in shader code", "有读取代码") if "code" in states else tr("Binding only", "仅见绑定"))
            groups[label].append("#" + short(rid))
    count = sum(map(len, groups.values()))
    summary = [tr(f"The call bound {count} input texture{'s' if count > 1 else ''}",
                  f"记录到 {count} 张输入纹理的绑定")] if count else []
    tests = [label for key, label in (("depth_state", tr("depth", "深度")), ("stencil_state", tr("stencil", "模板")))
             if bound.get("depth") and (bound.get(key) or {}).get("enabled") is True]
    if tests:
        enabled = tr(" and ", "和").join(tests)
        summary.append(tr(f"{enabled} testing was enabled", f"开启了{enabled}测试"))
    details = [label + tr(": ", "的纹理：") + tr(", ", "、").join(ids) for label, ids in groups.items()]
    sentence = tr("; ", "，").join(summary or [tr("No texture input slots were recorded", "没有记录到纹理输入槽位")])
    return sentence[:1].upper() + sentence[1:] + tr(".", "。"), tr("; ", "；").join(details)


def _output_facts(node, bound):
    slots = bound.get("rt_slots") or {}
    targets = [(f"RT{s}", rid) for s, rid in sorted(slots.items(), key=lambda pair: int(pair[0]))]
    targets.extend((tr("Color target", "颜色目标"), rid) for rid in bound.get("rt", ()) if rid not in slots.values())
    uavs = dict.fromkeys(bound.get("uav", ()))
    for stage in bound.get("stages", {}).values():
        for usage, _, _, rid in stage["slots"]:
            if usage == "uav":
                uavs[rid] = None
    targets.extend(("UAV", rid) for rid in uavs)
    depth = bound.get("depth")
    if depth:
        targets.append((tr("Depth attachment", "深度附件"), depth))

    views = {v["rid"]: v for v in node.get("views", ()) if v.get("role") != "input"}
    changes, other = defaultdict(list), defaultdict(list)
    changed, depth_channels, sampled, visible = [], [], [], []
    unresolved = False
    separator = tr(", ", "、")
    quiet = tr("No change in preview", "预览未见变化")
    for name, rid in targets:
        readonly = rid == depth and (bound.get("depth_state") or {}).get("write") is False
        suffix = tr(", depth read-only", "，深度只读") if readonly else ""
        target = name + tr(" (#", "（#") + short(rid) + suffix + tr(")", "）")
        item = node["io"]["outputs"].get(rid, {})
        view = views.get(rid, {})
        planes = (view.get("change") or {}).get("planes")
        if item.get("state") in ("preview", "quiet"):
            values = channel_counts(planes, depth=rid == depth)
            channels = separator.join(k for k, n in values.items() if n)
            if channels:
                visible.append(channels if rid == depth else name + tr(" ", " 的 ") + channels)
            other[tr(f"Preview changed: {channels}", f"的{channels}预览有变化") if channels else quiet].append(target)
        elif planes and item.get("state") in ("written", "unchanged") and not item.get("sampleChannels"):
            before = view.get("deltaFrom", view.get("before"))
            values = channel_counts(planes, depth=rid == depth)
            changes[before].append(target + tr(" ", "") + separator.join(f"{k} {n:,}" for k, n in values.items()))
            channels = [k for k, n in values.items() if n]
            if rid == depth:
                depth_channels.extend(k + tr(" values", "值") for k in channels)
            elif channels:
                components = tr(" and ", " 和 ").join(channels)
                changed.append(tr(f"{name} {components} values", f"{name} 的 {components} 值"))
        elif channels := item.get("sampleChannels"):
            other[tr(f"{channels} changed at sampled points", f"抽查点的 {channels} 值发生变化")].append(target)
            sampled.append(tr(f"{name} {channels} values", f"{name} 的 {channels} 值"))
        else:
            if planes:
                unresolved = True
            label = item.get("label", tr("Binding only", "仅见绑定"))
            if rid == depth and not item and bound.get("stencil_writable") is False:
                label = tr("Stencil writes disabled", "模板禁写")
            other[label].append(target)
    details = [tr(f"Changed pixels vs. E{eid}: ", f"对比 E{eid}，变化像素数：") + tr("; ", "；").join(items)
               for eid, items in changes.items()]
    details.extend(separator.join(items) + tr(": ", "") + label for label, items in other.items())
    if len(changed) > 1:
        changed = [tr(f"Stored values in {len(changed)} output attachments", f"{len(changed)} 个输出附件的存储值")]
    if changed or depth_channels:
        result = separator.join(changed + depth_channels) + tr(" changed.", "发生变化。")
    elif visible:
        subjects = tr("multiple output attachments", "多个输出附件") if len(visible) > 2 else separator.join(visible)
        result = tr(f"The preview shows changes in {subjects}.", f"预览中，{subjects}发生变化。")
    elif sampled:
        subjects = separator.join(sampled)
        result = tr(f"At the sampled points, {subjects} changed.", f"在抽查点，{subjects}发生变化。")
    elif unresolved:
        result = tr("The attachment differences cannot be attributed to this call.", "无法把附件差分归到这次调用。")
    elif quiet in other:
        result = tr("The previews show no change across the draw.", "对照绘制前后，预览未见变化。")
    elif changes:
        result = tr("The compared channel values did not change.", "已比较的通道值没有变化。")
    else:
        result = tr("No attachment changes could be confirmed.", "没有可确认的附件变化。")
    return result, details


def _describe_change(draft, node, bound, images):
    view = display_view(node, images)
    if not view or node["io"]["outputs"].get(view["rid"], {}).get("state") not in ("written", "preview"):
        return
    planes = (view.get("change") or {}).get("planes", {})
    for channel, count in channel_counts(planes, depth=view["rid"] == bound.get("depth")).items():
        if count:
            slot = f"RT{view['slot']} " if "slot" in view else ""
            preview = view["change"].get("basis") == "preview"
            title = slot + channel + (tr(" preview changed", " 预览变化") if preview else
                                      tr(f" changed at {count:,} pixel{'s' if count != 1 else ''}", f" 改变 {count:,} 个像素"))
            draft["title"] = node["title"] = title
            draft["displayRid"] = node["focusRid"] = view["rid"]
            return


def fill_study_facts(recipe, report, *, series=None, added=()):
    """Fill only author gaps from the final assessed views, never from an earlier replay or a recipe claim."""
    counts = dict(note=0, input=0, result=0)
    by_eid = {n["eid"]: n for n in report["nodes"]}
    for draft in recipe["nodes"]:
        node = by_eid[draft["eid"]]
        story = draft.get("story")
        note = draft.get("note", "")
        if not note.strip() or story and (not story[0].strip() or not story[2].strip()):
            if "io" not in node:
                raise ValueError(f"E{node['eid']}: automatic report text requires this event's bindings")
            anchor = next(op for op in node["ops"] if op["eid"] == node["eid"])
            if node["eid"] in added:
                _describe_change(draft, node, anchor["bound"], report["images"])
                counts["supplementary"] = counts.get("supplementary", 0) + 1
            first, inputs = _input_facts(anchor["bound"], node["io"]["inputs"])
            last, outputs = _output_facts(node, anchor["bound"])
            if not note.strip():
                if anchor.get("type") == "Draw" and (text := pipeline(anchor["bound"])):
                    outputs.insert(0, tr("Pipeline settings: ", "管线设置：") + text)
                if inputs:
                    outputs.append(inputs)
                note = tr(". ", "。").join(outputs) + tr(".", "。") if outputs else last
                if series and node["eid"] in series:
                    note += " " + series[node["eid"]]
                counts["note"] += 1
            if story:
                if story[1].rstrip()[-1] not in "，。！？；：,.!?;:":
                    last = tr(". ", "。") + last
                for i, key, text in ((0, "input", first), (2, "result", last)):
                    if not story[i].strip():
                        story[i] = text
                        counts[key] += 1
                node["story"] = story
        extra = draft.pop("extraNote", "")
        node.pop("extraNote", None)
        node["note"] = draft["note"] = note + (" " + extra if extra.strip() else "")
    return counts
