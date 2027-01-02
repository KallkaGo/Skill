"""Event-local CBuffer evidence: reflect bindings, read bounded spans, retain used bits only."""
import base64
import re
from collections import defaultdict

from language import tr
from draw_io import constant_extent, constant_lane, constant_layout, constant_registers, lane_offset
from fusion import (FusionError, QueryLimit, SessionFailure, StaleEvidence, UNSUPPORTED,
                    binding_packet, read_many, unwrap)


_BOUND = ("rid", "descriptorType", "arrayElement", "byteOffset", "byteSize", "bufferSize")


def _reflection(packet, stage, sid):
    if (packet.get("stage") != stage or packet.get("shader_id") != sid
            or (packet.get("shader") or {}).get("sid") != sid):
        raise ValueError(tr("Stage or shader mismatch", "阶段或 Shader 不匹配"))
    descriptors = packet["bindings"]["cbv"]
    blocks = packet["cbufs"]
    if (not isinstance(descriptors, list) or not isinstance(blocks, list)
            or packet["bind"]["cbv"] != len(blocks)
            or any(not isinstance(d, dict) or type(d.get("slot")) is not int for d in descriptors + blocks)):
        raise ValueError(tr("Incomplete constant bindings or reflection", "常量绑定或反射不完整"))
    return descriptors, blocks


def _binding(reflection, slot):
    descriptors, blocks = reflection
    matches = [b for b in blocks if b["slot"] == slot]
    bound = [d for d in descriptors if d["slot"] == slot]
    if len(matches) != 1 or len(bound) != 1:
        return None
    declaration, descriptor = matches[0], bound[0]
    index = declaration.get("block_index")
    if (type(index) is not int or index < 0 or index >= len(blocks)
            or type(descriptor.get("accessIndex")) is not int or descriptor["accessIndex"] != index
            or sum(b.get("block_index") == index for b in blocks) != 1):
        return None
    # Only the declared block size is used, never reflected member previews.
    return dict({k: descriptor.get(k) for k in _BOUND}, blockByteSize=declaration.get("size"))


def _bytes(packet, args, size):
    length = args["length"]
    if (packet.get("rid") != args["resource_id"] or packet.get("offset") != args["offset"]
            or packet.get("buffer_length") != size
            or any(packet.get(k) != length for k in ("length", "returned_bytes", "requested_length"))):
        raise ValueError(tr("Buffer ID, range or returned length mismatch", "缓冲区标识、范围或返回长度不匹配"))
    data = base64.b64decode(packet["base64"], validate=True)
    if len(data) != length:
        raise ValueError(tr("Incomplete buffer data", "缓冲区字节不完整"))
    return data


async def _read(query, tool, requests):
    """Do not turn a replay restart into a local missing value."""
    for i in range(0, len(requests), 16):
        chunk = requests[i:i+16]
        if tool in getattr(query, "unsupported", ()):
            for args in chunk:
                yield args, None, tr(f"This replay does not support {tool}", f"当前回放不支持 {tool}")
            continue
        async for args, item in read_many(query, tool, chunk):
            try:
                raw = unwrap(item)
                if not isinstance(raw, dict) or not isinstance(raw.get("meta"), dict):
                    raise FusionError("missing envelope", "INCOMPLETE")
                packet = unwrap(raw)
                if (not isinstance(packet, dict) or raw["meta"].get("truncated") is not False or packet.get("truncated")
                        or packet.get("errors") or packet.get("complete") is False):
                    raise FusionError("truncated", "INCOMPLETE")
                if type(packet.get("eid")) is not int or packet["eid"] != args["event_id"]:
                    raise FusionError("wrong event", "WRONG_EVENT")
            except (SessionFailure, StaleEvidence):
                raise
            except FusionError as exc:
                if exc.code in UNSUPPORTED and hasattr(query, "unsupported"):
                    query.unsupported.add(tool)
                if exc.code in ("INCOMPLETE", "WRONG_EVENT") and getattr(query, "cache", None):
                    query.cache.invalidate(tool, args)
                reason = tr("Query limit reached", "达到查询上限") if isinstance(exc, QueryLimit) else tr(f"{tool} read failed ({exc.code or 'unknown error'})", f"{tool} 读取失败（{exc.code or '未知错误'}）")
                yield args, None, reason
            else:
                yield args, packet, None


def _spans(offsets):
    """Stable across budgets so a narrower budget can still reuse a warm cache."""
    start = end = None
    for offset in sorted(offsets):
        if start is None or offset + 16 - start > 65536:
            if start is not None:
                yield start, end
            start = offset
        end = offset + 16
    if start is not None:
        yield start, end


async def _reflections(query, stages):
    # get_bindings already includes actual PS/CS descriptors and reflection.
    # Reuse only a confirmed seek, never an old scan or another draw's shader.
    requests = []
    cache = getattr(query, "cache", None)
    for eid, stage in stages:
        args = dict(event_id=eid, stage=stage, mode="reflect")
        if cache and stage in ("ps", "cs"):
            saved = cache.get("get_bindings", dict(event_id=eid))
            if saved:
                try:
                    shader = binding_packet(saved, eid, require_seek=True).get("shader") or {}
                except (SessionFailure, StaleEvidence):
                    raise
                except FusionError:
                    shader = {}
                if (shader.get("stage") == stage and shader.get("eid") == eid
                        and "bindings" in shader and "cbufs" in shader):
                    yield args, shader, None
                    continue
        requests.append(args)
    async for record in _read(query, "get_shader_info", requests):
        yield record


async def collect_constants(query, rows, programs):
    """One reflection per used event/stage; coalesce shared ranges only within an event."""
    results, stages, pending = {}, defaultdict(dict), defaultdict(lambda: defaultdict(list))
    for row in rows:
        eid = row["eid"]
        if str(eid) in results:
            continue
        blocks, uses, gaps = constant_layout(row, programs)
        results[str(eid)] = dict(eid=eid, blocks=[], gaps=gaps)
        for (stage, slot), refs in uses.items():
            if refs:
                stages[eid, stage][slot] = (blocks[stage, slot], refs)

    # get_cbuffer_data expands array members into a large typed tree, losing
    # raw bit patterns. Reflection provides the same binding without that tree.
    async for args, packet, error in _reflections(query, stages):
        eid, stage = args["event_id"], args["stage"]
        result, slots = results[str(eid)], stages[eid, stage]
        sid = next(iter(slots.values()))[0]["sid"]
        if not error:
            try:
                reflection = _reflection(packet, stage, sid)
            except (KeyError, TypeError, ValueError, AttributeError):
                error = tr("Reflection missing or does not match the bound shader", "反射缺失或与本次 Shader 不符")
        if error:
            result["gaps"].append(f"{stage.upper()} {error}")
            if packet is not None and (cache := getattr(query, "cache", None)):
                cache.invalidate("get_shader_info", args)
            continue
        for slot, (block, refs) in slots.items():
            bound = _binding(reflection, slot)
            extent = constant_extent(block, bound)
            label = f"{stage.upper()} b{slot}"
            if extent < 16:
                size = bound.get("blockByteSize") if bound else None
                declared = 16 * block["count"]
                if type(size) is int and size != declared:
                    result["gaps"].append(tr(f"{label}: HLSL declares {declared} bytes but reflection reports {size}. Cannot read values using this layout.", f"{label} HLSL 声明 {declared} 字节，反射块 {size} 字节，不能按此布局取值"))
                else:
                    result["gaps"].append(tr(f"{label}: ambiguous or missing binding, or size mismatch with the declaration", f"{label} 绑定不唯一、未绑定或大小与声明不符"))
                continue
            record = dict(stage=stage, sid=sid, slot=slot, bound=bound, lanes={})
            result["blocks"].append(record)
            offsets = pending[eid, bound["rid"], bound["bufferSize"]]
            for key in refs:
                line = lane_offset(key) // 16 * 16
                if line + 16 > extent:
                    result["gaps"].append(tr(f"{label}: some references exceed the bound range", f"{label} 部分引用超出绑定范围"))
                    continue
                offsets[bound["byteOffset"] + line].append((record, key))

    spans = {(eid, rid, start): (size, end, offsets) for (eid, rid, size), offsets in pending.items()
             for start, end in _spans(offsets)}
    requests = [dict(event_id=eid, resource_id=rid, offset=start, length=end-start)
                for (eid, rid, start), (_, end, _) in spans.items()]
    async for args, packet, error in _read(query, "get_buffer_contents", requests):
        eid, rid, start = args["event_id"], args["resource_id"], args["offset"]
        size, end, offsets = spans[eid, rid, start]
        if not error:
            try:
                data = _bytes(packet, args, size)
            except (KeyError, TypeError, ValueError):
                error = tr("Buffer ID or raw bytes do not match", "缓冲区标识或原始字节不匹配")
        if error:
            results[str(eid)]["gaps"].append(tr(f"{rid} bytes {start}–{end-1}: {error}", f"{rid} 字节 {start}–{end-1}：{error}"))
            if packet is not None and (cache := getattr(query, "cache", None)):
                cache.invalidate("get_buffer_contents", args)
            continue
        for offset, entries in offsets.items():
            if start <= offset < end:
                for record, key in entries:
                    pos = offset - start + lane_offset(key) % 16
                    record["lanes"][key] = data[pos:pos+4][::-1].hex()
    for result in results.values():
        result["blocks"] = [b for b in result["blocks"] if b["lanes"]]
        result["gaps"] = list(dict.fromkeys(result["gaps"]))
    return results


def merge_constants(row, programs, result, samples):
    """Rebuild labels and values from the current HLSL; reject cross-event or contradictory evidence."""
    eid = row["eid"]
    blocks, uses, _ = constant_layout(row, programs)
    manual, physical = constant_registers(eid, blocks, uses, samples)
    if result is None:
        return manual
    error = f"E{eid}: invalid automatic CBuffer evidence"
    if (not isinstance(result, dict) or type(result.get("eid")) is not int or result["eid"] != eid
            or not isinstance(result.get("blocks"), list)
            or not isinstance(result.get("gaps"), list) or any(not isinstance(g, str) for g in result["gaps"])):
        raise ValueError(error)
    seen, bindings, values = set(), {}, set()
    for item in manual:
        if "bits" in item:
            bindings[item["stage"], item["binding"].split("[")[0]] = (item["rid"], item["byteOffset"])
            values.add((item["stage"], item["binding"]))
    merged = list(manual)
    for record in result["blocks"]:
        if (not isinstance(record, dict) or not isinstance(record.get("stage"), str)
                or type(record.get("slot")) is not int or not isinstance(record.get("lanes"), dict)):
            raise ValueError(error)
        target = stage, slot = record["stage"], record["slot"]
        block, bound = blocks.get(target), record.get("bound")
        extent = constant_extent(block, bound) if block else 0
        if (target in seen or not block or record.get("sid") != block["sid"] or extent < 16):
            raise ValueError(error)
        seen.add(target)
        binding = bound["rid"], bound["byteOffset"]
        if bindings.get((stage, block["binding"]), binding) != binding:
            raise ValueError(f"E{eid}:{stage} b{slot}: conflicting CBuffer binding")
        for key, bits in record["lanes"].items():
            use = uses[target].get(key)
            if (not use or not isinstance(bits, str) or not re.fullmatch("[0-9a-f]{8}", bits)
                    or (lane_offset(key)//16 + 1)*16 > extent):
                raise ValueError(error)
            item = constant_lane(block, bound, key, use, bits, auto=True, inference="")
            if physical.setdefault((bound["rid"], item["laneOffset"]), bits) != bits:
                raise ValueError(f"E{eid}:{stage} {item['binding']}: conflicting CBuffer bits")
            if (stage, item["binding"]) not in values:
                merged.append(item)
    return merged
