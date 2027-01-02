"""Event-local texture evidence. Only contributions.review_sources can create an EID link."""
import re
import struct
from collections import Counter, defaultdict

from language import tr
from attachments import (TEST, color_target, comparison_name, old_color_needed, ps_written_slots,
                         stencil_label, stencil_may_write)
from contributions import binding_gaps, known_outputs
from evidence import USAGE
from overview import WORK, empty_work, mrt_unwritten_reason
from pixels import component, failed, group_fragments


# Static evidence needs a declaration and an actual texture operation in the same program.
# Reflection, comments, the authored reading and names such as "t3_Mask" are not evidence.
_TEXTURE = re.compile(r"\bTexture(?:1D|2D|3D|Cube)(?:MS)?(?:Array)?\s*(?:<[^;{}]+?>)?\s+"
                      r"(\w+)\s*:\s*register\s*\(\s*t(\d+)\s*(?:,\s*space(\d+)\s*)?\)\s*;")
_READ = re.compile(r"(?<![\w.:])(\w+)\s*\.\s*(Sample(?:Bias|Level|Grad|Cmp(?:LevelZero|Level)?)?|"
                   r"Gather(?:Cmp)?(?:Red|Green|Blue|Alpha)?|Load)\s*\(")


def _plain_shader(lines):
    text = "\n".join(lines)
    text = re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"', lambda m: " " + "\n"*m[0].count("\n"),
                  text, flags=re.S)
    # Preprocessor conditions cannot be resolved from an arbitrary source excerpt.
    if re.search(r"(?m)^\s*#\s*(if|ifdef|ifndef|define)\b", text):
        return ""
    return text


def shader_reads(lines, *, names_by_slot=None):
    """Return only unambiguous registers. Don't infer array elements or dynamic execution."""
    text = _plain_shader(lines)
    declarations = [(name, (int(space or 0), int(slot))) for name, slot, space in _TEXTURE.findall(text)]
    names = Counter(name for name, _ in declarations)
    registers = Counter(key for _, key in declarations)
    symbols = {name: key for name, key in declarations if names[name] == registers[key] == 1}
    if names_by_slot is not None:
        names_by_slot.update((key, name) for name, key in symbols.items())
    result = {}
    for match in _READ.finditer(text):
        name, op = match.groups()
        if name in symbols and symbols[name] not in result:
            result[symbols[name]] = (op, text.count("\n", 0, match.start()) + 1)
    return result


def scope(tex):
    loc = tex.get("location") or {}
    return loc.get("set_or_space", loc.get("space", 0)), loc.get("slot"), loc.get("array_element", 0)


def shader_inputs(row, programs):
    """Bind code to the current event's SID, stage, slot, space and resource, not another use of the SID."""
    b, eid = row["bound"], row["eid"]
    result = defaultdict(list)
    for stage, packet in b.get("stage_textures", {}).items():
        entries = [t for t in packet["textures"] if t["usage"] == "srv"]
        if not entries:
            continue
        sid = b["shaders"].get(stage)
        program = row.get("_sources", {}).get(stage) or programs.get((eid, stage)) or {}
        reads = {}
        if sid and sid == program.get("sid") and program.get("_source"):
            if "_reads" not in program:
                program["_texture_names"] = {}
                program["_reads"] = shader_reads(program["_source"], names_by_slot=program["_texture_names"])
            reads = program["_reads"]
        counts = Counter(scope(t)[:2] for t in entries)
        for tex in entries:
            rid = tex["rid"]
            space, slot, element = scope(tex)
            name = stage.upper() + (f" t{slot}" if type(slot) is int else " SRV")
            if space:
                name += f" space{space}"
            if element:
                name += f"[{element}]"
            op = reads.get((space, slot))
            stable = (packet.get("complete") and not packet.get("errors")
                      and (packet.get("eid"), packet.get("stage")) == (eid, stage))
            item = dict(binding=name, state="bound", label=tr("Bound only", "仅绑定"),
                        reason=tr("Binding confirmed, but no sample or read evidence matches this slot.",
                                  "绑定已知，缺少与槽位对应的采样或读取证据"))
            if not stable:
                item["reason"] = tr("Incomplete texture slots for this shader stage", "着色阶段的纹理槽不完整")
            elif (op and counts[space, slot] == 1 and element == 0
                  and all(type(i) is int and i >= 0 for i in (space, slot, element))):
                method, line = op
                item.update(state="code", label=tr("Load instruction", "读取代码") if method == "Load" else tr("Sample instruction", "采样代码"),
                            reason=f"{method} · HLSL L{line}", method=method, line=line, sid=sid,
                            stage=stage, symbol=program["_texture_names"][space, slot],
                            resourceName=tex.get("resource_name") or "")
            if stable and (stage, space, slot, element, rid) in row.get("_observed", ()):
                item.update(state="observed", label=tr("Observed read", "已观测读取"),
                            reason=tr("Replay recorded descriptor access at this event, not the individual fragment.",
                                      "回放记录到本事件访问该描述符，未定位到具体片元。"))
            elif stable and item["state"] == "bound":
                issue = row.get("_source_gaps", {}).get(stage)
                reason = row.get("_access_gap") or item["reason"]
                item["reason"] = reason + (tr(f"; source: {issue}", f"；源码：{issue}") if issue else "")
            result[rid].append(item)
    return result


def ordinary_operation(row, programs):
    """Summarize static reads and fixed state. Only the author can designate an ordinary draw."""
    b = row.get("bound") or {}
    if (row.get("type") != "Draw" or not b.get("shaders") or binding_gaps(b) or b.get("uav") != []
            or any(t["usage"] != "srv" for p in b["stage_textures"].values() for t in p["textures"])):
        return
    ps = programs.get((row["eid"], "ps")) or {}
    if not ps.get("_source") or not ps.get("sid") or ps["sid"] != b["shaders"].get("ps"):
        return
    text = _plain_shader(ps["_source"])
    # Decline control flow, indirection and nontrivial math. No claims about dataflow,
    # screen coverage or the purpose of a pass follow from a static texture instruction.
    if (not text or re.search(r"\b(?:if|else|switch|for|while|discard|clip|Interlocked\w*)\b|[?#/%+&|^-]", text)
            or re.search(r"\[(?!\s*\d+u?\s*\])", text)):
        return
    reads = [(rid, s) for rid, slots in shader_inputs(row, programs).items() for s in slots]
    if (not reads or any(s.get("stage") != "ps" or s.get("method") not in ("Sample", "SampleLevel", "Load")
                         or s.get("sid") != ps["sid"] for _, s in reads)
            or Counter(_READ.findall(text)) != Counter((s["symbol"], s["method"]) for _, s in reads)):
        return
    methods = {s["method"] for _, s in reads}
    # Accept entry/helper definitions and type conversions, not unknown math intrinsics.
    functions = set(re.findall(r"\b(\w+)\s*\([^;{}]*\)\s*(?::\s*\w+\s*)?\{", text))
    calls = set(re.findall(r"\b(\w+)\s*\(", text)) - methods - functions
    if any(not re.fullmatch(r"register|packoffset|as(?:float|uint|int)|(?:float|half|uint|int)[1-4]?", f) for f in calls):
        return
    slots = ps_written_slots(b)
    if slots is None or len(slots) > 1 or {str(i) for i in slots} != set(b.get("rt_slots") or {}):
        return
    outputs, effects = [], []
    depth = b.get("depth")
    signature = {s.lower() for s in b["ps_outputs"]}
    if len(signature) != len(slots) + bool(depth):
        return
    if depth:
        state = b.get("depth_state") or {}
        if (not signature.intersection({"sv_depth", "gl_fragdepth"}) or not state.get("enabled")
                or not state.get("write") or state.get("func") != "AlwaysTrue"
                or (b.get("stencil_state") or {}).get("enabled") is not False):
            return
        outputs.append(depth)
        effects.append(tr("depth comparison always passes and depth writes are enabled", "深度比较设为始终通过，允许写入深度"))
    for slot in slots:
        target = color_target(b, slot)
        if (target.get("enabled") is not False or target.get("logic_enabled") is not False
                or target.get("write_mask") != 15 or (b.get("blend") or {}).get("alpha_to_coverage") is not False):
            return
        outputs.append(b["rt_slots"][str(slot)])
        effects.append(tr("the color output is not blended with the previous target color", "颜色输出不与目标原色混合"))
    if not outputs or set(b.get("rt") or []) != set((b.get("rt_slots") or {}).values()):
        return
    inputs = [(rid, s["binding"], s["symbol"], s["sid"]) for rid, s in reads]
    operations = {"Load": tr("texel loads by coordinate", "按坐标读取纹素"),
                  "SampleLevel": tr("explicit LOD sampling", "按指定层级采样")}
    ops = [operations.get(m, tr("texture sampling", "纹理采样")) for m in sorted(methods)]
    if "*" in text:
        ops.append(tr("multiplication", "乘法运算"))
    text = tr("The pixel shader includes " + ", ".join(ops) + "; " + ", ".join(effects) + ".",
              "像素着色器中有" + "、".join(ops) + "；" + "，".join(effects) + "。")
    return text, inputs, outputs


# Only the flat float4 layout emitted by Ruri has a direct index -> byte offset
# here. Packed members, descriptor arrays and other spaces need reflection.
_BLOCK = re.compile(r"\bcbuffer\s+\w+\s*:\s*register\s*\(\s*b(\d+)\s*(?:,\s*space0\s*)?\)\s*"
                    r"\{\s*float4\s+(\w+)\s*\[\s*(\d+)u?\s*\]\s*:\s*packoffset\s*\(\s*c0\s*\)\s*;\s*\}")


def constant_layout(row, programs):
    """One literal use per lane. A dynamic subscript never expands the whole buffer."""
    eid = row["eid"]
    blocks, uses, gaps = {}, {}, []
    for stage, sid in (row["bound"].get("shaders") or {}).items():
        p = programs.get((eid, stage))
        if not p or not p.get("profile") or not p.get("_source"):
            continue
        if p["sid"] != sid:
            gaps.append(tr(f"{stage.upper()} shader does not match this binding", f"{stage.upper()} Shader 与本次绑定不符"))
            continue
        text = _plain_shader(p["_source"])
        slots = Counter(int(n) for n in re.findall(r"\bregister\s*\(\s*b(\d+)\s*(?:,\s*space0\s*)?\)", text))
        declarations = list(_BLOCK.finditer(text))
        # A local array shadowing a block member cannot be resolved by name.
        names = Counter(re.findall(r"\b(?:float|half|uint|int|bool)[1-4]?\s+(\w+)\s*\[", text))
        if not text or len(declarations) < len(re.findall(r"\bregister\s*\(\s*b\d+\b", text)):
            gaps.append(tr(f"Cannot statically resolve the {stage.upper()} constant layout or preprocessor conditions", f"{stage.upper()} 含无法静态定位的常量布局或预处理条件"))
        for m in declarations:
            slot, name, count = int(m[1]), m[2], int(m[3])
            label = f"{stage.upper()} b{slot}"
            if slots[slot] != 1 or names[name] != 1 or not 0 < count <= 4096:
                gaps.append(tr(f"{label}: ambiguous slot, symbol or array length", f"{label} 的槽位、符号或数组长度不明确"))
                continue
            blocks[stage, slot] = dict(stage=stage, sid=sid, symbol=name, binding=f"b{slot}",
                                       count=count, line=text.count("\n", 0, m.start(2))+1)
            refs = uses[stage, slot] = {}
            access = re.compile(r"(?<![\w.:])" + re.escape(name) + r"\s*\[\s*"
                                r"(?:(0|[1-9]\d{0,3})[uU]?\s*\](?:\s*\.\s*([xyzw]{1,4})\b)?"
                                r"(?!\s*[.\[]))?")
            for hit in access.finditer(text):
                if hit.start() == m.start(2):
                    continue
                if hit[1] is None or int(hit[1]) >= count:
                    gaps.append(tr(f"{label}: dynamic or unresolved index or component", f"{label} 含动态或无法定位的下标或分量"))
                    continue
                for lane in hit[2] or "xyzw":
                    key = f"{hit[1]}.{lane}"
                    if key not in refs:
                        refs[key] = (text.count("\n", 0, hit.start()) + 1, hit[0])
    return blocks, uses, list(dict.fromkeys(gaps))


def constant_extent(block, bound):
    """The descriptor can be larger than the resource. Only their intersection is readable."""
    if (not isinstance(bound, dict) or bound.get("descriptorType") != "ConstantBuffer"
            or type(bound.get("arrayElement")) is not int or bound["arrayElement"] != 0
            or not isinstance(bound.get("rid"), str) or not re.fullmatch(r"ResourceId::[1-9]\d*", bound["rid"])
            or not all(type(bound.get(k)) is int and bound[k] >= 0
                       for k in ("byteOffset", "byteSize", "bufferSize", "blockByteSize"))
            or bound["blockByteSize"] != 16 * block["count"]):
        return 0
    return min(bound["byteSize"], bound["blockByteSize"], bound["bufferSize"] - bound["byteOffset"])


def lane_offset(key):
    index, lane = key.split(".")
    return int(index)*16 + "xyzw".index(lane)*4


def constant_lane(block, bound, key, use, bits, fmt="float", **extra):
    index, lane = key.split(".")
    code = {"float": "f", "uint": "I", "int": "i"}[fmt]
    value = struct.unpack(">"+code, bytes.fromhex(bits))[0]
    return dict(stage=block["stage"], sid=block["sid"], binding=f"{block['binding']}[{index}].{lane}",
                line=use[0], symbol=block["symbol"], reference=use[1], rid=bound["rid"], format=fmt,
                value=format(value, ".7g") if fmt == "float" else str(value), bits=bits,
                byteOffset=bound["byteOffset"], laneOffset=bound["byteOffset"]+lane_offset(key), **extra)


def constant_registers(eid, blocks, uses, samples):
    """Link measured lanes to literal HLSL accesses without sharing values by SID."""
    result, seen, physical = [], {}, {}
    if not isinstance(samples, list):
        raise ValueError(f"E{eid}: expected a list of constant samples")
    for i, sample in enumerate(samples):
        if (not isinstance(sample, dict) or not isinstance(sample.get("bound"), dict)
                or type(sample.get("slot")) is not int or not isinstance(sample.get("stage"), str)
                or not isinstance(sample.get("inference", ""), str)):
            raise ValueError(f"E{eid}: malformed constant sample at constants[{i}]")
        stage, slot = sample["stage"], sample["slot"]
        block = blocks.get((stage, slot))
        b, offset, raw = sample["bound"], sample.get("offset"), sample.get("hex")
        lane, fmt = sample.get("component"), sample.get("format", "float")
        error = f"E{eid}:{stage} b{slot}: invalid constant sample at constants[{i}]"
        if not block or sample.get("eid") != eid or sample.get("sid") != block["sid"]:
            raise ValueError(error + " (check EID, SID and HLSL declaration)")
        extent = constant_extent(block, b)
        if extent < 16:
            size, declared = b.get("blockByteSize"), 16 * block["count"]
            if size != declared:
                raise ValueError(f"{error}.bound.blockByteSize: {size!r}, HLSL declares {declared} bytes")
            raise ValueError(error + " (invalid binding or size)")
        if (lane not in ("x", "y", "z", "w") or fmt not in ("float", "uint", "int")
                or not isinstance(raw, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", raw)
                or type(offset) is not int):
            raise ValueError(error)
        relative = offset - b["byteOffset"]
        index = relative // 16
        if relative < 0 or relative % 16 or relative+16 > extent:
            raise ValueError(error + " (offset or size)")
        register = (b["rid"], b["byteOffset"])
        if seen.setdefault((stage, slot), register) != register:
            raise ValueError(error + " (conflicting binding)")
        key = f"{index}.{lane}"
        use = uses[stage, slot].get(key)
        if not use:
            raise ValueError(error + " (no static reference to this lane)")
        # The annotation selects one lane, but the sample measured all four.
        data = bytes.fromhex(raw)
        for start in range(0, 16, 4):
            bits = data[start:start+4][::-1].hex()
            if physical.setdefault((b["rid"], offset + start), bits) != bits:
                raise ValueError(error + " (conflicting bytes)")
        bits = physical[b["rid"], offset + 4*"xyzw".index(lane)]
        result.append(constant_lane(block, b, key, use, bits, fmt, inference=sample.get("inference", "")))
    return result + list(blocks.values()), physical


def _changed(fs, key, fmt, bound):
    """Require a continuous series and at least one permitted net change for this channel."""
    start = last = component(fs[0].get("preMod"), key, fmt)
    for f in fs:
        before = component(f.get("preMod"), key, fmt)
        after = component(f.get("postMod"), key, fmt)
        if before is None or after is None or before != last:
            return False
        if before != after:
            if key == "stencil":
                if (f.get("directShaderWrite") or set(failed(f)) - {"stencilTestFailed", "depthTestFailed"}
                        or not stencil_may_write(bound, f, before ^ after)):
                    return False
            elif failed(f) or key == "depth" and (bound.get("depth_state") or {}).get("write") is False:
                return False
        last = after
    return start != last


def witnesses(traces, anchors):
    """One reliable net change per event/resource. Do not count intermediate or rejected colors."""
    hits, tests = {}, {}
    for name, trace in traces.items():
        rid, fmt = trace["rid"], trace["info"]["format"]
        for xy, sample in trace["points"].items():
            if not sample["complete"] or sample.get("conflicts"):
                continue
            for eid, fs in group_fragments(sample).items():
                if eid not in anchors or any(f.get("serialization_error") for f in fs):
                    continue
                b = anchors[eid].get("bound") or {}
                epoch = trace.get("replay_epoch")
                if (b.get("diagnostic_epoch") and (epoch or trace["sampling"].get("method") == "probe_pixels")
                        and epoch != b["diagnostic_epoch"]):
                    continue
                ref = f"{name} · ({xy[0]}, {xy[1]})"
                if rid == b.get("depth"):
                    keys = ("depth", "stencil")
                    depth = b.get("depth_state") or {}
                    if depth.get("enabled") and comparison_name(depth.get("func")) in TEST and any(
                            not set(failed(f)) - {"depthTestFailed"} and not f.get("directShaderWrite")
                            and type(f.get("depthTestFailed")) is bool
                            and component(f.get("preMod"), "depth", fmt) is not None for f in fs):
                        tests.setdefault((eid, rid), ref + tr(" · Depth comparison ", " · 深度比较 ") + str(depth["func"]))
                else:
                    layout = fmt.upper().removeprefix("DXGI_FORMAT_").split("_")[0]
                    slots = [int(k) for k, r in b.get("rt_slots", {}).items() if r == rid]
                    mask = color_target(b, slots[0]).get("write_mask") if len(slots) == 1 else None
                    keys = [ch for i, ch in enumerate("RGBA") if ch in layout and (mask is None or mask & (1 << i))]
                if (eid, rid) in hits:
                    continue
                changed = []
                for key in keys:
                    if eid in sample["changes"].get(key, ()) and _changed(fs, key, fmt, b):
                        changed.append({"depth": tr("Depth", "深度"), "stencil": tr("Stencil", "模板")}.get(key, key))
                if changed:
                    channels = (tr(", ", "、") if rid == b.get("depth") else "").join(changed)
                    hits[eid, rid] = dict(sampleChannels=channels, reason=tr(f"{ref} · {channels} changed", f"{ref} · {channels} 前后值不同"))
    return hits, tests


def _entry(state, label, reason, **extra):
    return dict(state=state, label=label, reason=reason, **extra)


def channel_counts(planes, *, depth):
    # The aggregate RGB mask on a DSV is not a colour measurement.
    channels = (("R", tr("Depth", "深度")), ("G", tr("Stencil", "模板"))) if depth else (("RGB", "RGB"), ("A", "A"))
    return {label: planes[key][1] for key, label in channels if key in planes}


def _output(row, view, witness):
    rid, slot, b = view["rid"], view.get("slot"), row["bound"]
    if empty_work(row["name"]):
        return _entry("disabled", tr("Empty draw", "空绘制"), tr("Indirect arguments indicate no work ran.", "间接参数表明没有执行工作。"))
    planes = (view.get("change") or {}).get("planes")
    if rid not in known_outputs(row) and rid != b.get("depth"):
        return _entry("unknown", tr("Not bound", "不在绑定中"), tr("This event has no output binding for the resource.", "该事件的输出绑定中没有这个资源。"))
    if slot is not None:
        slots = b.get("rt_slots") or {}
        if slots.get(str(slot)) != rid or list(slots.values()).count(rid) != 1:
            return _entry("unknown", tr("Ambiguous view", "视图不唯一"),
                          tr("The resource cannot be mapped uniquely to this color attachment.", "无法把资源唯一对应到这个颜色附件。"))
        mask = color_target(b, slot).get("write_mask")
        if planes and mask is not None and any(planes.get(ch, [0, 0])[1] and not mask & (1 << i)
                                               for i, ch in enumerate("RGBA")):
            return _entry("unknown", tr("Conflicting evidence", "证据冲突"),
                          tr("A write-masked channel changed. Check the subresource and replay.", "被写掩码禁用的通道出现变化，需核对子资源与回放。"))
        off = mrt_unwritten_reason(row, slot, rid)
        if off:
            if witness or planes and any(n for _, n in planes.values()):
                return _entry("unknown", tr("Conflicting evidence", "证据冲突"),
                              tr("The attachment changed despite writes being disabled.", "附件未启用写入，但检测到了变化。"))
            cause = tr("The color write mask is zero", "颜色写掩码为 0") if mask == 0 else tr("The pixel shader has no matching output", "像素着色器没有对应输出")
            return _entry("disabled", tr("Not written", "未写入"), cause + tr("; the preview shows retained contents.", "；预览是保留的内容。"))
    elif rid == b.get("depth"):
        state = b.get("depth_state") or {}
        if state.get("write") is False and not stencil_may_write(b):
            return _entry("disabled", tr("Read-only", "只读"), tr("No depth or stencil writes.", "不写深度或模板。"))
    if planes:
        values = channel_counts(planes, depth=rid == b.get("depth"))
        from_eid = view.get("deltaFrom", view.get("before"))
        if view["change"].get("basis") == "preview":
            visible = tr(", ", "、").join(k for k, n in values.items() if n)
            if visible:
                return _entry("preview", tr("Preview changed", "预览有变化"),
                              tr(f"{visible} changed relative to the preview at E{from_eid}.", f"与 E{from_eid} 的预览相比，{visible} 有变化。"))
            if witness:
                return _entry("written", tr("Write confirmed at sample", "抽查已写入"), **witness)
            return _entry("quiet", tr("No visible change", "预览未见变化"),
                          tr("The preview can hide small differences, so it cannot rule out a write.", "预览可能略去细微差异，不能据此判断是否写入。"))
        counts = [f"{label} {count:,}" for label, count in values.items()]
        reason = tr(f"Changed pixels by raw channel bits vs. the preceding action E{from_eid}: " + ", ".join(counts) + ".",
                    f"对比紧邻动作 E{from_eid} 的原始通道位：" + "，".join(counts) + " 像素变化。")
        if any(n for _, n in planes.values()):
            return _entry("written", tr("Written", "已写入"), reason)
        if witness:
            return _entry("unknown", tr("Conflicting evidence", "证据冲突"), tr("No difference detected, but a sampled value changed. Check the subresource and replay.", "差分为零，但抽查点有变化，需核对子资源与回放。"))
        return _entry("unchanged", tr("Unchanged", "值未变"), reason + tr(" Identical values do not rule out a write.", "相同值不能证明没有执行写入。"))
    if witness:
        return _entry("written", tr("Write confirmed at sample", "抽查已写入"), **witness)
    return _entry("unknown", tr("Bound target", "目标绑定"), view.get("comparisonNote") or
                  row.get("_issues", {}).get(rid) or tr("Cannot confirm a write without a comparison to the preceding action or a pixel change.", "缺少紧邻动作的差分或像素变化，无法判断本次写入。"))


def _input_sources(row, node, programs):
    b = row["bound"]
    sources = shader_inputs(row, programs)
    for v in node.get("views", ()):
        if v.get("role") == "input":
            sources.setdefault(v["rid"], [])
    for rid in node.get("reads", ()):
        sources.setdefault(rid, [])
    if b.get("depth") and ((b.get("depth_state") or {}).get("enabled") or
                           (b.get("stencil_state") or {}).get("enabled")):
        sources.setdefault(b["depth"], [])
    return sources


def check_materials(node, row, programs, *, pending_sources=()):
    if not node.get("materials"):
        return
    # A verified source can add a read (e.g. the previous blend destination).
    unbound = set(node["materials"]).difference(pending_sources)
    if row and row["type"] in WORK and row.get("bound"):
        unbound.difference_update(_input_sources(row, node, programs))
    if unbound:
        raise ValueError(f"E{node['eid']}: materials must refer to this event's inputs: {sorted(unbound)}")


def _inputs(row, node, programs, tests):
    checks = defaultdict(list)
    for c in node.get("checks", ()):
        checks[c["rid"]].append(c)
    b = row["bound"]
    sources = _input_sources(row, node, programs)
    result = {}
    for rid, items in sources.items():
        claims = checks[rid]
        verified = [c for c in claims if c["status"] == "verified"]
        if items:
            best = next((x for x in items if x["state"] == "observed"),
                        next((x for x in items if x["state"] == "code"), items[0]))
            reason = tr("; ", "；").join(f"{x['binding']} · {x['reason']}" for x in items)
            entry = _entry(best["state"], best["label"], reason, slots=items)
            if best["state"] != "bound" and any(x["state"] == "bound" for x in items):
                entry.update(state="partial", label=tr("Read code for some slots", "部分有读取代码") if best["state"] == "code" else tr("Access at some slots", "部分有访问"))
        elif (row["eid"], rid) in tests:
            entry = _entry("tested", tr("Depth test", "深度测试"), tests[row["eid"], rid])
        elif rid == b.get("depth"):
            depth, stencil = b.get("depth_state") or {}, b.get("stencil_state") or {}
            modes = []
            if depth.get("enabled"):
                modes.append(tr("Depth comparison: ", "深度比较 ") + (comparison_name(depth.get("func")) or tr("unknown function", "函数未知")))
            if stencil.get("enabled"):
                modes.append(tr("Stencil test: ", "模板测试 ") + stencil_label(b))
            entry = (_entry("configured", tr("Test settings", "测试配置"), tr("; ", "；").join(modes)) if modes else
                     _entry("bound", tr("Test attachment", "测试附件"),
                            tr("Depth/stencil attachment bound; no enabled tests observed.", "绑定深度 / 模板附件，未见启用的测试。")))
        elif rid in b.get("rt", ()):
            enabled = any(color_target(b, int(s)).get("enabled") for s, r in b.get("rt_slots", {}).items() if r == rid)
            entry = (_entry("configured", tr("Blending enabled", "混合开启"), tr("Blending is enabled. The previous color’s weight depends on the blend equation.", "混合状态已开启，原颜色的实际权重取决于混合公式。"))
                     if enabled else _entry("bound", tr("Prior target value", "目标原值"), tr("Color target bound; no blending with the previous value recorded.", "颜色目标已绑定，未见使用原值的混合记录。")))
        else:
            entry = _entry("bound", tr("Bound only", "仅绑定"),
                           tr("No matching shader stage and read instruction found for this input.", "未取得与此输入对应的着色阶段及读取指令。"))
        if verified and entry["state"] in ("bound", "configured"):
            entry.update(state="verified", label=USAGE[verified[0]["use"]],
                         reason=tr("; ", "；").join(c["reason"] for c in verified))
        if any(c.get("external") for c in claims):
            entry["external"] = True
        result[rid] = entry
    return result


def assess(spec, rows, traces, programs):
    """Local states cannot confer a verified dependency. Emit the same gaps to HTML and CLI."""
    selected = {n["eid"]: rows[n["eid"]] for n in spec["nodes"] if n["eid"] in rows}
    hits, tests = witnesses(traces, selected)
    gaps, counts = [], Counter()
    for node in spec["nodes"]:
        eid = node["eid"]
        row = selected.get(eid, {})
        if node.get("constants") and (row.get("type") not in WORK or not row.get("bound")):
            raise ValueError(f"E{eid}: constant samples need this event's shader bindings")
        if row.get("type") not in WORK:
            continue
        b = row.get("bound")
        if not b:
            gaps.append(dict(eid=eid, reason=row.get("error") or tr("Missing bindings prevent verification of this event’s inputs and outputs.", "该事件缺少绑定，无法核实输入输出。")))
            continue
        inputs = _inputs(row, node, programs, tests)
        outputs = {}
        for view in node.get("views", ()):
            if view.get("role") == "input":
                continue
            rid = view["rid"]
            state = _output(row, view, hits.get((eid, rid)))
            if (state["state"] in ("written", "preview") and view.get("slot") is not None
                    and not old_color_needed(b, view["slot"])):
                state["overwrite"] = True
            outputs[rid] = state
        for rid in [*known_outputs(row), *node.get("writes", ())]:
            if rid not in outputs:
                outputs[rid] = _output(row, dict(rid=rid), hits.get((eid, rid)))
        node["io"] = dict(inputs=inputs, outputs=outputs)
        for side, collection in node["io"].items():
            for rid, item in collection.items():
                counts[item["state"]] += 1
                if item["state"] in ("bound", "unknown", "partial") or (
                        item["state"] in ("unchanged", "quiet") and node.get("sourceScope") not in ("local", "focused")):
                    gaps.append(dict(eid=eid, rid=rid, side=side, reason=item["reason"]))
        for reason in dict.fromkeys(node.get("sourceGaps", []) + binding_gaps(b)):
            gaps.append(dict(eid=eid, reason=reason))
        for check in node.get("checks", ()):
            if check.get("status") == "open" or check.get("error"):
                reason = row.get("_issues", {}).get(check["rid"])
                # An output probe on the same RID is not the named input witness.
                if reason and not check.get("reference") and reason not in check["reason"]:
                    check["reason"] += tr("; ", "；") + reason
                gaps.append(dict(eid=eid, rid=check["rid"], side="upstream", reason=check["reason"]))
    spec["quality"] = dict(status="partial" if gaps else "complete", resources=dict(counts), gaps=gaps)
