"""Prepare a selected multi-draw study. A receipt contains observations, never a finished explanation."""
import base64
import io
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import groupby

from attachments import color_target, stencil_label
from changes import mask_alpha
from collect import _plain, point_receipt
from contributions import known_outputs
from evidence import verify
from fusion import FusionError, SessionFailure, inspect_bindings, timeline_mode, unwrap
from overview import WORK, add_previews, empty_work, selected_rows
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


def repeat_hints(actions):
    """Only name contiguous submissions; identical bindings do not imply identical results."""
    def key(r):
        b = r.get("bound")
        if not b or "in_tex" in b.get("truncated_fields", ()):
            return None
        packets = b["stage_textures"]
        if any(not p["complete"] or p["errors"] for p in packets.values()):
            return None
        return (r["name"], b.get("marker"), b.get("counts"), b["shaders"], b.get("rt_slots"),
                b["rt"], b["depth"], b["uav"], b.get("blend"), b.get("depth_state"),
                {s:p["textures"] for s, p in packets.items()})

    for same, run in groupby(actions, key):
        if same:
            eids = [r["eid"] for r in run]
            if len(eids) >= 3:
                yield f"E{eids[0]}–E{eids[-1]} 连续 {len(eids)} 次：提交量、程序、所列纹理和目标相同，另查常量与中间效果。"


def composite_hints(rows):
    """Follow MRT colour through later blends and returns via a different render target."""
    siblings = defaultdict(set)
    outputs = {}
    for row in rows:
        b = row.get("bound") or {}
        target = b.get("rt_slots", {}).get("0")
        if not target:
            continue
        sampled = {t["rid"] for p in b["stage_textures"].values()
                   for t in p["textures"] if t["usage"] == "srv"}
        if siblings.get(target):
            shared = sampled & siblings[target]
            if shared and color_target(b, 0).get("enabled"):
                reads = ",".join(sorted(map(short, shared)))
                yield f"E{row['eid']} 叠加候选：重新绑定先前的 MRT 附件 {reads}，混合回 {short(target)}。"
            for rid in sorted(sampled & outputs.keys()):
                src, inputs = outputs[rid]
                if target in inputs:
                    yield f"E{src} → E{row['eid']} 回写候选：{short(target)} → {short(rid)} → {short(target)}。"
        for rid in b["rt"]:
            outputs[rid] = row["eid"], sampled
        siblings[target].update(set(b["rt"]) - {target})


def inventory(rows, *, actions=None):
    brief = actions is not None
    lines = ["EID | 提交量 正反面 | Shader | 颜色 / 深度 / UAV | 绑定的纹理（非采样证明）"]
    if brief:
        lines.extend(composite_hints(rows))
        lines.extend(repeat_hints(actions))
    for row in rows:
        b = row.get("bound")
        if not b:
            lines.append(f"E{row['eid']} {row.get('error') or '无绑定'}")
            continue
        programs = " ".join(k+short(v) for k, v in b["shaders"].items() if v)
        rt = ",".join(map(short, b["rt"])) or "-"
        depth = short(b.get("depth"))
        targets = f"{rt} / {depth} / {','.join(map(short,b['uav'])) or '-'}"
        inputs = []
        for stage, packet in b["stage_textures"].items():
            for t in packet["textures"]:
                reg = (t.get("location") or {}).get("slot", "?")
                label = "u" if t["usage"] == "uav" else "t"
                name = (t.get("resource_name") or "").replace("\n", " ")[:70]
                inputs.append(f"{stage}{label}{reg}={short(t['rid'])}" + (f":{name}" if name else ""))
            if not packet["complete"] or packet["errors"]:
                inputs.append(stage+"不完整")
        size = (b.get("counts") or {}).get("idx") or b.get("counts") or "-"
        face = (b.get("rasterizer") or {}).get("cull", "-")
        label = f"E{row['eid']} | {size} 剔{face} | {programs} | {targets} | "
        if brief and len(inputs) > 4:
            inputs = inputs[:4]+[f"…{len(inputs)-4}"]
        color = color_target(b, 0)
        if brief and color.get("enabled") and b["rt"]:
            c = color.get("color") or {}
            label += f"RT0 {c.get('op','?')}({c.get('src','?')},{c.get('dst','?')}) 写掩码{color.get('write_mask','?')} | "
        lines.append(label + " ".join(inputs))
        if not brief:
            state = b.get("depth_state") or {}
            detail = f"深度 {state} 模板 {stencil_label(b)} " if b.get("depth") else ""
            detail += f"RT0 {color}" if color else ""
            if b.get("truncated_fields"):
                detail += f" 摘要截断 {b['truncated_fields']}"
            if detail:
                lines.append("  "+detail)
    return "\n".join(lines)


def write_text(path, content):
    with path.open("x", encoding="utf-8") as f:
        f.write(content)


def _image(url):
    from PIL import Image
    return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))


def _plane(masks, change, *channels):
    for channel in channels:
        idx, count = change["planes"].get(channel, (-1, 0))
        if count and idx >= 0:
            with _image(masks[idx]) as image:
                return mask_alpha(image)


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


def _observations(active, masks, infos, *, regions=None, flip_y=False):
    """Pick hit/control pairs on the primary attachment and matching raster-space DSV.
    A spatial overlap is a measurement, not a proposed resource link.
    """
    from PIL import Image, ImageChops, ImageDraw, ImageOps

    points, ends = defaultdict(dict), {}
    lines, previous = [], None
    if regions and active:
        cols = min(5, len(active))
        atlas = Image.new("RGB", (cols*232, ((len(active)+cols-1)//cols)*150), "#141920")
        draw = ImageDraw.Draw(atlas)
    for i, row in enumerate(active):
        eid, b = row["eid"], row["bound"]
        dsv, rt = b.get("depth"), b.get("rt_slots", {}).get("0")
        for rid in _targets(b):
            ends[rid] = eid
        colors = row.get("_deltas", {})
        ds = row.get("_ds_delta")
        labels = []
        outputs = list(colors.items())
        if ds:
            outputs.append(("DS", ds))
        for slot, delta in outputs:
            counts = delta["change"]["planes"]
            name = "RT"+str(slot) if slot != "DS" else "DS"
            channels = (("D", "R"), ("S", "G")) if slot == "DS" else (("RGB", "RGB"), ("A", "A"))
            labels.append(name+" "+"/".join(f"{label}:{counts[k][1]}" for label, k in channels if k in counts))
        current = _plane(masks, colors[0]["change"], "RGB", "A") if 0 in colors else None
        stencil = _plane(masks, ds["change"], "G") if ds else None
        depth = _plane(masks, ds["change"], "R") if ds else None
        primary = current or stencil or depth
        if regions:
            x, y = i%cols*232, i//cols*150
            label = "no mask"
            if primary:
                label = ("RT0 RGB" if colors[0]["change"]["planes"]["RGB"][1] else "RT0 A") if current else (
                    "stencil" if stencil else "depth")
                tile = ImageOps.contain(primary, (224, 126), Image.Resampling.BOX)
                # Keep thin contours legible in this locator only, never in the actual masks.
                tile = tile.point([0] + [max(144, v) for v in range(1, 256)])
                if flip_y:
                    tile = ImageOps.flip(tile)
                atlas.paste(tile, (x+(232-tile.width)//2, y+(130-tile.height)//2))
            draw.text((x+5, y+131), f"E{eid}   {label}", fill="#d5ecff")
        candidates = {}
        if primary:
            hit = _inside(primary)
            candidates[hit] = None
            labels.append(f"命中{hit} 框{primary.getbbox()}")
            if color_target(b, 0).get("enabled") or stencil and not current:
                control = _control(primary, hit)
                if control:
                    candidates[control] = None
                    labels.append(f"邻近未变{control}")
            if previous and current and previous[1] == dsv and current.size == previous[2].size:
                origin, _, mask = previous
                overlap = ImageChops.darker(current, mask)
                labels.append(f"与 E{origin} 模板变化交集 {overlap.histogram()[255]}")
                for area in (overlap, ImageChops.subtract(mask, current)):
                    p = _inside(area)
                    if p:
                        labels.append(f"{'交集' if area is overlap else '仅前次模板变化'}{p}")
                        candidates[p] = None
            for rid in (rt, dsv):
                if rid in infos and (infos[rid]["width"], infos[rid]["height"]) == primary.size and _plain(infos[rid]):
                    points[rid].update(candidates)
        previous = (eid, dsv, stencil) if stencil and not current else None
        labels.extend(f"{short(k)}:{v}" for k, v in row["_issues"].items())
        lines.append(f"E{eid} "+ " · ".join(labels))
    if regions and active:
        with regions.open("xb") as f:
            atlas.save(f, "PNG", compress_level=1)
    return {f"像素 {rid}": dict(rid=rid, eid=ends[rid], points=list(xy)) for rid, xy in points.items()}, lines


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
                yield f"E{eid} resource:{short(rid)} 图外写入候选 {events}，用 focusSources 核对资源版本和分量。"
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
    lines = ["上游候选（用途:RID ← 先前写入点）。用 focusSources 核实时间线；resource 坐标不是采样位置。"]
    lines.extend(relation_hints(rows, traces))
    lines.append("原始纹理坐标。首片元前值→末片元后值；方括号按片元统计失败标记，— 或省略不代表写入。")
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
                lines.append(prefix+"历史不完整或冲突，不能作为依据")
                continue
            events = []
            for e, group in group_fragments(sample).items():
                before, after = values(group[0].get("preMod")), values(group[-1].get("postMod"))
                reasons = Counter("/".join(FAILURES[k] for k in failed(f)) or "—" for f in group)
                if e not in picked and before == after and not any("Shader" in r for r in reasons):
                    continue
                verdict = "" if reasons == {"—":1} else "["+",".join(
                    r if count == 1 else f"{r}×{count}" for r, count in reasons.items())+"]"
                events.append(f"{e}{verdict}:{before}"+("→"+after if before != after else ""))
            lines.append(prefix + " ".join(events))
    return "\n".join(lines)


def preview_hints(rows):
    """Views we can start while collecting native planes, before pixel evidence is ready."""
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

    def __init__(self, out, stamp, targets, phase, *, flip_y=False):
        self.out, self.stamp, self.targets, self.phase = out, stamp, targets, phase
        self.flip_y = flip_y
        self.receipts, self.views, self.descriptors = {}, {}, {}

    async def probe(self, query, rows, anchors, traces, events, info_for, infos, masks):
        for row in rows:
            eid, b = row["eid"], row["bound"]
            views = []
            dsv = b.get("depth")
            if 0 in row.get("_deltas", {}):
                delta = row["_deltas"][0]
                views.append(dict(rid=b["rt_slots"]["0"], label="颜色附件 0", slot=0,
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
        planned, summary = _observations(rows, list(masks), infos,
                                         regions=self.out.with_suffix(".regions.png"), flip_y=self.flip_y)
        for eid, audit in self.descriptors.items():
            resources = []
            for page in audit["pages"]:
                for item in page["items"]:
                    loc = item.get("location") or {}
                    rid = (item.get("resource") or {}).get("rid")
                    if rid and loc.get("category") == "srv":
                        resources.append(f"{loc.get('stage')} t{loc.get('binding')}={short(rid)}")
            summary.append(f"E{eid} 截断补查（只列描述符，非动态访问证明）：" + " ".join(resources)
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


async def same_inputs(query, spec, sizes, written, cache):
    """Never coalesce across writes, incomplete timelines, differing preview sizes or selections."""
    reads = defaultdict(set)
    for node in spec["nodes"]:
        eid = node["eid"]
        for v in node.get("views", ()):
            rid = v["rid"]
            if v.get("role") == "input" and rid not in written and v["key"] == f"{eid}/{rid}":
                reads[rid].add(eid)
    limits = {r: max(eids) for r, eids in reads.items() if len(eids) > 1}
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
        views = [v for v in node.get("views", ()) if v.get("role") != "input"]
        label = f"E{node['eid']}"
        image = None
        if views:
            view = next((v for v in views if v.get("change") and
                         any(count for _, count in v["change"]["planes"].values())), views[0])
            pic = spec["images"][view["key"]]
            change = view.get("change")
            plane = _plane(spec["masks"], change, "RGB", "A") if change else None
            with _image(pic["rgb"]) as image:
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


def apply_study(spec, data, programs):
    """Fill comparison neighbours and quotations only. Meanings and causal claims come from the author."""
    if data.get("schema") != "rdc-study/1":
        raise ValueError("--study expects a completed study receipt")
    spec.setdefault("flipOutputs", data["flipOutputs"])
    valid = {r["eid"] for r in data["actions"]}
    for node in spec["nodes"]:
        eid = node["eid"]
        if eid not in valid:
            raise ValueError(f"E{eid}: not in selected study")
        original = {v["rid"] for v in node.get("views", ())}
        for v in data["comparisons"].get(str(eid), ()):
            if v["rid"] not in original:
                node.setdefault("views", []).append(dict(v))
        if "code" in node:
            node["code"] = [expand_steps(eid, c, programs) if "parts" in c else c for c in node["code"]]
