"""Fill missing draw evidence under the same query budget as upstream discovery."""
import base64
import io
from bisect import bisect_left
from collections import defaultdict

from language import tr
from attachments import stencil_may_write
from changes import UnsupportedComparison, mask_alpha
from contributions import frame_input, known_outputs, requested_sources
from draw_io import shader_inputs, witnesses
from fusion import (FusionError, SessionFailure, StaleEvidence, actions, check_view, read_many,
                    replay_epoch, samples, supports, unwrap)
from overview import mrt_unwritten_reason
from pixels import group_fragments, index_trace
from probes import GROUP, trace_rounds


def auto_trace_names(end, rid):
    return f"Auto trace E{end} · {rid}", f"自动取证 E{end} · {rid}"


def _plain(info):
    return all(info.get(k) == 1 for k in ("depth", "arraysize", "ms_samples", "mips"))


def _source_lines(packet, eid, stage, sid):
    if not isinstance(packet, dict):
        return
    data = unwrap(packet)
    if not isinstance(data, dict):
        return
    file, shader, meta = data.get("file"), data.get("shader"), packet.get("meta") or {}
    if (type(data.get("eid")) is not int or data["eid"] != eid or data.get("stage") != stage
            or not isinstance(shader, dict) or shader.get("sid") != sid or data.get("kind", "source") != "source"
            or not isinstance(meta, dict) or meta.get("truncated") or data.get("truncated")
            or data.get("complete") is False or data.get("errors")
            or not isinstance(file, dict) or file.get("truncated") is not False):
        return
    lines = file.get("lines")
    if isinstance(lines, list) and all(isinstance(s, dict) and s.get("line") == i and isinstance(s.get("text"), str)
                                       for i, s in enumerate(lines, 1)):
        return [s["text"] for s in lines]


async def _shader_sources(query, active, programs):
    """Reuse one program per SID and stage, but resolve its bound resources separately at each EID."""
    shared = {(stage, p["sid"]): p for (_, stage), p in programs.items() if p.get("_source")}
    missing, needs = {}, []
    for row in active:
        eid, bound = row["eid"], row["bound"]
        for stage, packet in bound["stage_textures"].items():
            sid = bound["shaders"].get(stage)
            if (not sid or not packet["complete"] or packet.get("errors")
                    or not any(t["usage"] == "srv" for t in packet["textures"])):
                continue
            current = programs.get((eid, stage))
            if current and current.get("sid") != sid:
                raise ValueError(f"E{eid}: {stage} receipt conflicts with bound program")
            if current and current.get("_source"):
                continue
            needs.append((row, stage, sid))
            if (stage, sid) not in shared:
                missing.setdefault((stage, sid), eid)

    cache = getattr(query, "cache", None)
    requests = []
    for (stage, sid), eid in missing.items():
        args = dict(event_id=eid, stage=stage, mode="source", offset=0, max_lines=10000)
        # A subset report may choose a different representative draw for the same
        # static program. Keep one pointer to its validated packet, not another copy.
        origin = cache.get("source_event", [stage, sid]) if cache else None
        if origin is not None and cache.contains("get_shader_info", dict(args, event_id=origin)):
            args["event_id"] = origin
        requests.append(args)
    keys = iter(missing)
    async for args, item in read_many(query, "get_shader_info", requests):
        stage, sid = next(keys)
        try:
            lines = _source_lines(unwrap(item), args["event_id"], stage, sid)
            if not lines:
                if cache:
                    cache.invalidate("get_shader_info", args)
                raise FusionError(tr("No complete source available for verification", "未取得可核对的完整源文件"))
            shared[stage, sid] = dict(sid=sid, _source=lines)
            if cache and args["event_id"] == missing[stage, sid]:
                cache.put("source_event", [stage, sid], args["event_id"])
        except (SessionFailure, StaleEvidence):
            raise
        except FusionError as exc:
            shared[stage, sid] = str(exc)[:150]

    for row, stage, sid in needs:
        source = shared[stage, sid]
        if isinstance(source, str):
            row.setdefault("_source_gaps", {})[stage] = source
        elif not programs.get((row["eid"], stage)):
            programs[row["eid"], stage] = source
        else:
            # A reading's line references belong to the reconstruction, not a debug source file.
            row.setdefault("_sources", {})[stage] = source


async def _descriptor_reads(query, row, *, pages=None):
    """DescriptorAccess can be purely static. Never treat a listed descriptor as executed."""
    eid = row["eid"]
    cache, epoch = getattr(query, "cache", None), replay_epoch(query)
    key = dict(event_id=eid, category="srv", evidence="all", view="full")
    cached = cache.get("descriptor_reads:1", key) if cache else None
    if cached and (not epoch or cached["epoch"] == epoch) and (pages is None or "pages" in cached):
        if pages is not None:
            pages.extend(cached["pages"])
        return {tuple(r) for r in cached["reads"]}
    if not await supports(query, "get_descriptor_access", "descriptor_access_v1"):
        raise FusionError(tr("No dynamic access evidence in this window or matching shader read instruction", "当前窗口无动态访问证据，且没有匹配的 Shader 读取代码"))
    epoch = replay_epoch(query)
    if not epoch:
        raise FusionError(tr("Missing replay epoch; descriptor evidence was not merged", "缺少回放代次，未合并描述符证据"))
    result, scan, offset = set(), 0, 0
    while True:
        data = unwrap(await query("get_descriptor_access", **key, expected_epoch=epoch,
                                  scan_offset=scan, offset=offset, limit=128))
        if (not isinstance(data, dict) or data.get("schema_version") != 1
                or data.get("event_id") != eid or data.get("replay_epoch") != epoch
                or data.get("offset") != offset or data.get("scan_offset") != scan
                or not isinstance(data.get("items"), list) or "next_offset" not in data
                or "next_scan_offset" not in data or type(data.get("complete")) is not bool):
            raise FusionError(tr("Descriptor event, replay epoch or page mismatch", "描述符事件、回放代次或分页不匹配"))
        if pages is not None:
            pages.append(data)
        if data.get("dynamic_supported") is not True:
            if pages is not None:
                detail = data.get("dynamic_reason") or tr("No dynamic access record", "无动态访问记录")
                raise FusionError(tr("Only static bindings available: ", "只提供静态绑定：") + tr("; ", "；").join(map(str, [detail, *(data.get("missing") or [])])))
            raise FusionError(tr("Only static bindings available; no matching shader read instruction", "回放只提供静态绑定，未找到匹配的 Shader 读取代码"))
        if data.get("missing") != [] or data.get("errors") != []:
            raise FusionError(tr("Incomplete descriptor mapping; access unconfirmed", "描述符映射不完整，未判为已访问"))
        for item in data["items"]:
            if not isinstance(item, dict):
                raise FusionError(tr("Incomplete descriptor entry", "描述符条目不完整"))
            loc, resource = item.get("location") or {}, item.get("resource") or {}
            if (item.get("accessed") is True and item.get("evidence_kind") == "dynamic_event"
                    and loc.get("category") == "srv" and not item.get("unresolved")
                    and all(type(loc.get(k)) is int and loc[k] >= 0 for k in ("binding", "set_or_space", "array_element"))
                    and resource.get("rid")):
                result.add((loc.get("stage"), loc.get("set_or_space"), loc["binding"],
                            loc.get("array_element"), resource["rid"]))
        cursor, window = data["next_offset"], data["next_scan_offset"]
        if cursor is not None:
            if type(cursor) is not int or not data["items"] or cursor != offset + len(data["items"]):
                raise FusionError(tr("Discontinuous descriptor pages", "描述符续页不连续"))
            offset = cursor
        elif window is not None:
            if type(window) is not int or window <= scan:
                raise FusionError(tr("Descriptor scan made no progress", "描述符扫描没有推进"))
            scan, offset = window, 0
        elif data["complete"]:
            break
        else:
            raise FusionError(tr("Incomplete descriptor results", "描述符结果不完整"))
    if cache:
        record = dict(epoch=epoch, reads=list(result))
        if pages is not None:
            record["pages"] = pages
        cache.put("descriptor_reads:1", key, record)
    return result


async def _previous(query, eid, events, coverage):
    pos = bisect_left(events, eid)
    if pos and any(lo <= events[pos-1] < eid <= hi for lo, hi in coverage):
        return events[pos-1]
    if eid > 1 and not any(lo == 1 and hi >= eid for lo, hi in coverage):
        # Region reports without a scan never trigger a full-frame scan for one missing neighbour.
        rows = await actions(query, max(1, eid - 256), eid-1)
        return max((a["eid"] for a in rows if a["type"] != "Marker" and a["eid"] < eid), default=None)


def _changed_point(mask):
    """Pick a pixel *inside* the changed area, including hollow or very thin silhouettes."""
    from PIL import Image

    with Image.open(io.BytesIO(base64.b64decode(mask.split(",", 1)[1])), formats=["PNG"]) as image:
        plane = mask_alpha(image)
    left, top, right, bottom = plane.getbbox()
    for y in ((top+bottom)//2, top):
        line = plane.crop((left, y, right, y+1)).tobytes()
        x = line.find(b"\xff", len(line)//2)
        if x < 0:
            x = line.rfind(b"\xff")
        if x >= 0:
            return left+x, y


def _color_targets(row, node, proven):
    """Auto comparisons are optional. Explicit before/isolate and interval sliders stay untouched."""
    views = {v["rid"]: v for v in node.get("views", ())}
    slots = row["bound"].get("rt_slots") or {}
    return [(int(slot), rid) for slot, rid in slots.items()
            if not mrt_unwritten_reason(row, int(slot), rid)
            and not views.get(rid, {}).get("isolate") and (row["eid"], rid) not in proven]


async def _deltas(query, row, wanted, events, coverage, info_for, compare, prefetch):
    if not wanted:
        return
    eid = row["eid"]
    slots = row["bound"].get("rt_slots") or {}
    try:
        previous = await _previous(query, eid, events, coverage)
    except SessionFailure:
        raise
    except FusionError as exc:
        row["_issues"].update(dict.fromkeys((r for _, r in wanted), str(exc)[:200]))
        return

    async def measure(slot, rid, info):
        try:
            delta = dict(deltaFrom=previous, change=await compare(eid, rid, previous, info))
            if slot is None:
                row["_ds_delta"] = delta
            else:
                row.setdefault("_deltas", {})[slot] = delta
        except SessionFailure:
            raise
        except (FusionError, ValueError) as exc:
            if slot is None and not isinstance(exc, (FusionError, UnsupportedComparison)):
                raise
            row["_issues"][rid] = tr("Comparison unavailable: ", "缺少可用的差分：") + str(exc)[:160]

    # With a tight budget, finish each slot before spending on the next texture's metadata.
    cache = getattr(query, "cache", None)
    group = prefetch and (not cache or cache.fits_budget(3 * len(wanted)))
    targets = []
    for slot, rid in wanted:
        if not previous:
            row["_issues"][rid] = tr("No immediately preceding action for comparison", "未找到可对照的紧邻动作")
            continue
        if slot is not None and list(slots.values()).count(rid) > 1:
            row["_issues"][rid] = tr("Multiple attachments share this resource. Cannot identify the written view.", "多附件共用资源，无法区分写入视图")
            continue
        try:
            info = await info_for(eid, rid)
            if not _plain(info):
                row["_issues"][rid] = tr("Specify a subresource for targets other than single-layer, single-mip, single-sample 2D textures", "非单层、单 mip、单采样的 2D 目标，需指定子资源")
                continue
        except SessionFailure:
            raise
        except (FusionError, ValueError) as exc:
            row["_issues"][rid] = tr("Comparison unavailable: ", "缺少可用的差分：") + str(exc)[:160]
            continue
        if slot is None:
            # The probe planner still needs the dimensions of a read-only test surface.
            bound = row["bound"]
            if (bound.get("depth_state") or {}).get("write") is False and not stencil_may_write(bound):
                continue
        if group:
            targets.append((slot, rid, info))
        else:
            await measure(slot, rid, info)

    # A failed batch cannot safely be retried as individual exports.
    if targets:
        await prefetch(eid, previous, [rid for _, rid, _ in targets])
    for slot, rid, info in targets:
        await measure(slot, rid, info)


def _plans(active, anchors, proven):
    """At most one observation per resource. Share it across contributing anchors and tests."""
    plans, writers, consumers = {}, defaultdict(list), defaultdict(set)
    for row in active:
        b, eid = row["bound"], row["eid"]
        node = anchors[eid]
        requested = requested_sources(node)
        named = {link["rid"] for link in node.get("links", ())}
        textures = {t["rid"] for packet in b["stage_textures"].values()
                    for t in packet["textures"] if t["usage"] == "srv"}
        needed = set()
        for branch in row.get("follow", ()):
            rid = branch["rid"]
            if rid in node.get("boundaries", {}) or requested is not None and (rid not in requested or rid in named):
                continue
            if frame_input(row, branch):
                continue
            if (requested is not None or writers[rid] or rid == b.get("depth")
                    or branch.get("candidates") and (rid in textures or rid in b["rt"])):
                needed.add(rid)
                consumers[rid].add(eid)
        for rid in dict.fromkeys(known_outputs(row)):
            slots = [int(s) for s, r in b.get("rt_slots", {}).items() if r == rid]
            if slots and all(mrt_unwritten_reason(row, slot, rid) for slot in slots):
                continue
            view = next((v for v in anchors[eid].get("views", ()) if v["rid"] == rid), {})
            if not slots and rid != b.get("depth") and not view and not any(
                    t["rid"] == rid and t["usage"] == "uav"
                    for packet in b["stage_textures"].values() for t in packet["textures"]):
                continue  # Summary-only UAVs can be buffers.
            writers[rid].append(eid)
            if ((eid, rid) not in proven and not view.get("isolate")
                    and not any(s in row.get("_deltas", {}) for s in slots)):
                needed.add(rid)
        for rid in sorted(needed):
            plans[rid] = eid
    return plans, writers, consumers


def _choose(rid, end, writers, consumers, rows, traces, infos, selection, masks, proven):
    info = infos[rid]
    width, height = info["width"], info["height"]
    points = {}
    if selection and selection["rid"] == rid and selection["eid"] <= end:
        points.update(dict.fromkeys(samples(selection, width, height)))
    prior = {e for e in writers if e <= end}
    missing = {e for e in consumers if rid == rows[e]["bound"].get("depth") or rid in rows[e]["bound"]["rt"]}
    readers = consumers - missing
    seen = set()
    for trace in traces.values():
        if trace["rid"] == rid and trace["end"] >= end:
            for xy, sample in trace["points"].items():
                if sample["complete"] and not sample.get("conflicts"):
                    seen.add(xy)
                    points.pop(xy, None)
                    if missing:
                        missing.difference_update(group_fragments(sample))
                    writes = sample["changes"].get("color")
                    if readers and writes:
                        readers = {e for e in readers if e <= writes[0]}
                    for channel in ("color", "depth", "stencil"):
                        prior.difference_update(e for e in sample["changes"].get(channel, ()) if (e, rid) in proven)
            if seen and not prior and not missing and not readers and not points:
                return []
    # Same-size MRTs share raster coordinates. Other resource coordinates are never inferred.
    for e in sorted(prior | missing, reverse=True):
        row = rows[e]
        siblings = set(row["bound"].get("rt", ()))
        deltas = {row["bound"]["rt_slots"][str(s)]: d for s, d in row.get("_deltas", {}).items()}
        for sibling, data in sorted(deltas.items(), key=lambda pair: pair[0] != rid):
            if (infos[sibling]["width"], infos[sibling]["height"]) == (width, height):
                for idx, count in data["change"]["planes"].values():
                    if count and idx >= 0:
                        p = _changed_point(masks[idx])
                        if p:
                            points[p] = None
                        break
        for trace in traces.values():
            if trace["rid"] not in siblings or (trace["info"]["width"], trace["info"]["height"]) != (width, height):
                continue
            p = next((xy for xy, s in trace["points"].items() if s["complete"] and not s.get("conflicts")
                      and e in s["changes"].get("color", ())), None)
            if p:
                points[p] = None
        if len(points) >= 4:
            break
    for x, y in ((2, 2), (1, 1), (3, 3), (1, 3)):
        points[(width*x//4, height*y//4)] = None
    return [point for point in points if point not in seen][:4]


async def supplement(query, active, anchors, traces, spec, programs, rows, coverage,
                     selection, infos, masks, compare, *, prefetch=None, study=None, all_deltas=False):
    """Collect local evidence and only those upstream samples the report will actually use."""
    async def info_for(eid, rid):
        if rid not in infos:
            infos[rid] = await check_view(query, eid, rid)
        return infos[rid]

    events = sorted(r["eid"] for r in rows if r["type"] != "Marker")
    by_id = {r["eid"]: r for r in active}
    proven, _ = witnesses(traces, by_id)
    await _shader_sources(query, active, programs)
    draws = [r for r in active if r["type"] == "Draw"]
    colors = {r["eid"]: _color_targets(r, anchors[r["eid"]], {} if all_deltas else proven) for r in draws}
    depth = {r["eid"]: [(None, r["bound"]["depth"])] for r in draws if study and r["bound"].get("depth")}
    # One info read and two snapshots per target. Preserve color-first priority when capped.
    cache = getattr(query, "cache", None)
    if depth and (not cache or cache.fits_budget(3 * (sum(map(len, colors.values())) + len(depth)))):
        for eid, target in depth.items():
            colors[eid].extend(target)
        depth.clear()
    for row in active:
        row["_issues"] = {}
        await _deltas(query, row, colors.get(row["eid"]), events, coverage, info_for, compare, prefetch)
        audit = None
        if study and "in_tex" in row["bound"].get("truncated_fields", ()):
            audit = study.descriptors[str(row["eid"])] = dict(pages=[])
        if audit is not None or any(i["state"] == "bound" for group in shader_inputs(row, programs).values() for i in group):
            try:
                row["_observed"] = await _descriptor_reads(query, row, pages=audit["pages"] if audit else None)
            except SessionFailure:
                raise
            except FusionError as exc:
                row["_access_gap"] = str(exc)[:220]
                if audit:
                    audit["reason"] = row["_access_gap"]

    if study:
        for eid, target in depth.items():
            await _deltas(query, by_id[eid], target, events, coverage, info_for, compare, prefetch)
        await study.probe(query, active, anchors, traces, events, info_for, infos, masks)
        proven, _ = witnesses(traces, by_id)
    plans, writers, consumers = _plans(active, anchors, proven)
    mask_urls = list(masks)
    for rid, end in sorted(plans.items(), key=lambda item: item[1]):
        try:
            info = await info_for(end, rid)
            if not _plain(info):
                raise FusionError(tr("Ambiguous subresource or sample; no points selected automatically", "子资源或采样不唯一，未自动推断取点位置"))
            xy = _choose(rid, end, writers[rid], consumers[rid], by_id, traces, infos, selection, mask_urls, proven)
            if not xy:
                continue
            receipt = await point_receipt(query, spec["capture"], rid, end, info, xy)
            trace = index_trace(receipt, spec["capture"])
            # Existing recipes may cite an automatic trace in either language.
            names = auto_trace_names(end, rid)
            cited = ((link.get("proof") or {}).get("trace") for node in anchors.values()
                     for link in node.get("links", ()) if link["rid"] == rid)
            name = next((ref for ref in cited if ref in names), tr(*names))
            if study:
                study.receipts[name] = receipt
            traces[name] = trace
            bad = [s for s in trace["points"].values() if not s["complete"] or s.get("conflicts")]
            if bad:
                raise FusionError(tr("Incomplete spot check: ", "抽查不完整：") + str(bad[0].get("probe_error") or bad[0].get("conflicts")
                                                      or bad[0].get("pixel_history_error") or tr("Missing history", "历史缺失"))[:160])
            observed, _ = witnesses({name: trace}, by_id)
            for e in writers[rid]:
                if e <= end and (e, rid) not in proven and (e, rid) not in observed:
                    issues = by_id[e]["_issues"]
                    note = tr(f"Points checked: {len(xy)}. Write unconfirmed; check the covered area.", f"抽查 {len(xy)} 点未确认本次写入，需核对覆盖区域。")
                    issues[rid] = tr("; ", "；").join(filter(None, (issues.get(rid), note)))
        except SessionFailure:
            raise
        except FusionError as exc:
            for e in set(writers[rid]) | {end}:
                current = by_id[e]
                has_delta = any(current["bound"]["rt_slots"][str(s)] == rid for s in current.get("_deltas", ()))
                if e == end or (e, rid) not in proven and not has_delta:
                    issues = by_id[e]["_issues"]
                    issues[rid] = tr("; ", "；").join(filter(None, (issues.get(rid), str(exc)[:200])))


async def point_receipt(query, stamp, rid, end, info, xy, *, group_size=GROUP):
    """Use original texture pixels; a display flip never changes a history coordinate."""
    w, h = info["width"], info["height"]
    if (not xy or not _plain(info) or any(len(p) != 2 or not all(type(c) is int for c in p)
                                         or not (0 <= p[0] < w and 0 <= p[1] < h) for p in xy)):
        raise ValueError(f"E{end}: expected original pixel coordinates on a single 2D target")
    sel = dict(schema="rdc-mark/1", origin="top-left", capture=stamp, rid=rid, eid=end,
               width=w, height=h, mip=0, slice=0, sample=0, flipY=False,
               marks=[dict(tool="point", points=[[(xy[0][0]+.5)/w, (xy[0][1]+.5)/h]])])
    target = dict(event_id=end, resource_id=rid, mip=0, slice_index=0, sample=0)
    result = await trace_rounds(query, target, info, sel, xy[1:], None, group_size=group_size)
    return dict(result, selection=sel, capture=stamp, texture=info)
