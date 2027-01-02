"""Check a claimed relationship against raw, explicitly named trace and binding records."""
from attachments import TEST, color_target, comparison_name, ps_written_slots, stencil_dependency, stencil_may_write
from pixels import FAILURES, component, failed, group_fragments
from language import Labels, tr

USAGE = Labels({
    "retained": ("Retained color", "底图留存"),
    "blend": ("Destination blending", "目标混合"),
    "depth": ("Depth test", "深度测试"),
    "stencil": ("Stencil test", "模板测试"),
    "resource": ("Resource read", "资源级读取"),
})


def _output_slots(bound, rid):
    return [int(k) for k, r in (bound.get("rt_slots") or {}).items() if r == rid]


def _change(events, source, end, keys, fmt):
    """Require a net change at the producer, and continuity up to the consumer's input."""
    def value(item, side):
        v = tuple(component(item.get(side), k, fmt) for k in keys)
        return v if None not in v else None

    def missing(event, item, side):
        key = keys[0]
        channel = {"stencil": tr("Stencil", "模板"), "depth": tr("Depth", "深度")}.get(key, "".join(keys))
        when = tr("pre-event", "前") if side == "preMod" else tr("post-event", "后")
        raw = (item.get(side) or {}).get(key)
        unknown = key == "stencil" and type(raw) is int and raw < 0
        return tr(f"E{event}: unknown {when} value for {channel}" + (f" ({raw})" if unknown else ""),
                  f"E{event} 证据不完整：{channel}{when}值" + (f"为 {raw}（未知）" if unknown else "未知"))

    writers = events.get(source, [])
    if not writers:
        return "open", tr("Pixel history shows no producer event at this point.", "历史没有记录该点的生产事件")
    if keys != ["stencil"] and all(failed(f) for f in writers):
        reasons = dict.fromkeys(FAILURES[k] for f in writers for k in failed(f))
        return "excluded", tr("All producer fragments were rejected: ", "写入端所有片元被拒绝：") + tr(", ", "、").join(reasons)
    start, previous = value(writers[0], "preMod"), value(writers[-1], "postMod")
    if previous is None or start is None:
        return "open", tr("Missing before or after values for the target channels.", "证据不完整：缺少目标通道的执行前后值")
    if start == previous:
        return "open", tr("The value did not change at this point, so the difference cannot identify its source.",
                          "该点前后值相同，不能由差分确定来源")
    if keys != ["stencil"]:
        last = start
        for writer in writers:
            after = value(writer, "postMod")
            if (writer.get("serialization_error") or value(writer, "preMod") != last
                    or after is None or failed(writer) and last != after):
                return "open", tr("Producer fragment records are discontinuous or contradict test results.",
                                  "生产端片元记录不连续或与测试结果冲突")
            last = after
    for event, batch in events.items():
        if not source < event <= end:
            continue
        for item in batch:
            before = value(item, "preMod")
            if before is None:
                return "open", missing(event, item, "preMod")
            if before != previous:
                return "open", tr(f"E{event}: the initial value does not match the previous result.",
                                  f"E{event} 前值不连续")
            if event == end:
                return None, previous
            after = value(item, "postMod")
            if after is None:
                return "open", missing(event, item, "postMod")
            if after != previous:
                return "open", tr(f"E{event} changed the value. Check coverage, blending or copies.",
                                  f"E{event} 介入，需核对覆盖、混合或复制")
    return None, previous


def _resource_read(row, producer, branch, proof, rid, info):
    """Resource use is not evidence that a particular shader lane sampled a given pixel."""
    eid, src = row["eid"], producer["eid"]
    stage, slot = proof.get("stage"), proof.get("slot")
    if stage not in ("vs", "ps", "cs", "hs", "ds", "gs") or type(slot) is not int or slot < 0:
        raise ValueError(f"E{eid}: resource proof needs a shader stage and integer t-slot")
    packet = row["bound"].get("stage_textures", {}).get(stage) or {}
    match = [t for t in packet.get("textures", ()) if t["usage"] == "srv"
             and (t.get("location") or {}).get("slot") == slot]
    if not packet.get("complete") or packet.get("errors") or len(match) != 1 or match[0]["rid"] != rid:
        return "open", tr("The input slot is incomplete, refers to another resource or has multiple array elements.",
                          "读取槽不完整、指向其他资源或存在多个数组元素")
    if any(info.get(k) != 1 for k in ("mips", "arraysize", "depth", "ms_samples")):
        return "open", tr("The resource has multiple subresources. The exact slice, mip or sample is unknown.",
                          "多子资源读取缺少精确的层、mip 或采样映射")
    before = producer.get("bound") or {}
    if branch.get("usage_complete"):
        uses = branch["uses"]
    elif before.get("next_complete"):
        uses = [u for u in before["next_uses"] if u["src"] == rid]
    else:
        return "open", tr("The resource usage timeline has gaps.", "缺少连续的资源使用记录")
    seen = False
    for use in uses:
        name = use["usage"].split(".")[-1]
        if use["eid"] == eid and name == stage.upper() + "_Resource":
            seen = True
        if src < use["eid"] < eid and not name.endswith(("_Resource", "Barrier")):
            return "open", tr(f"E{use['eid']}: {name} may have changed the resource version.",
                              f"E{use['eid']} 的 {name} 可能改变资源版本")
    if not seen:
        return "open", tr("Only a binding was found. No usage was recorded for this stage.", "只有绑定，未找到该阶段的实际使用记录")
    return "verified", tr(f"{stage.upper()} t{slot} used this resource version. The sample coordinates are unknown.",
                          f"{stage.upper()} t{slot} 使用此资源版本；未证明具体采样坐标")


def test_sample(link, row, traces):
    """Only spend a diagnostic query if a test record could settle this claim."""
    proof = link.get("proof") or {}
    use, rid = proof.get("use"), link["rid"]
    if use not in ("depth", "stencil") or rid != row["bound"].get("depth"):
        return None
    trace = traces.get(proof.get("trace"))
    if not trace or trace["rid"] != rid or trace["end"] < row["eid"]:
        return None
    point = trace["points"].get(tuple(proof.get("xy", [])))
    if not point or not point["complete"] or use in point["conflicts"]:
        return None
    events = group_fragments(point)
    if row["eid"] not in events or _change(events, link["from"], row["eid"], [use], trace["info"]["format"])[0]:
        return None
    return trace


def _target_read(row, rid, use, keys, batch, writers):
    if not batch:
        return "open", tr("No consumer fragments were recorded at this point.", "消费点没有片元记录")
    bound = row["bound"]
    if use in ("depth", "stencil"):
        state = bound.get(use + "_state") or {}
        if bound.get("depth") != rid or state.get("enabled") is not True:
            return "open", tr("The test attachment or enable state is unconfirmed.", "未确认测试附件或使能状态")
        if use == "stencil":
            return stencil_dependency(bound, writers, batch)
        func = comparison_name(state.get("func"))
        if func not in TEST:
            return "open", tr("The test may not depend on stored depth.", "未确认测试依赖旧深度")
        value = component(writers[-1].get("postMod"), "depth", "")
        for frag in batch:
            if component(frag.get("preMod"), "depth", "") != value:
                break
            if (not frag.get("directShaderWrite") and not frag.get("serialization_error")
                    and type(frag.get("depthTestFailed")) is bool and not set(failed(frag)) - {"depthTestFailed"}):
                outcome = tr("failed", "被拒绝") if frag["depthTestFailed"] else tr("passed", "通过")
                return "verified", tr(f"The fragment {outcome} the {func} test against stored depth.",
                                      f"深度参与 {func} 测试，片元{outcome}")
            if component(frag.get("postMod"), "depth", "") != value:
                break
        return "open", tr("The evidence does not show whether the test read this component.", "无法确认该测试读取了对应分量")
    slots = _output_slots(bound, rid)
    if len(slots) != 1:
        return "open", tr("The consumer color target could not be uniquely identified.", "消费端未确认唯一的颜色目标")
    if use == "retained":
        if not all(f.get("preMod", {}).get("col") is not None for f in batch):
            return "open", tr("The original color at the consumer point is missing.", "缺少消费点的原颜色")
        return "verified", tr("The value was preserved at this point. This does not establish a shader read.",
                              "该点前后值保留，不代表 Shader 读取")
    if all(failed(f) for f in batch):
        return "excluded", tr("All consumer fragments were rejected before blending.", "消费端所有片元被拒绝，未混合")
    target = color_target(bound, slots[0])
    if target.get("enabled") is False or target.get("write_mask") == 0:
        return "excluded", tr("Blending or color writes were disabled.", "混合未启用或颜色写入关闭")
    if not target.get("enabled") or target.get("logic_enabled"):
        return "open", tr("The blend state is incomplete or a logic operation is enabled.", "混合状态不完整或启用了逻辑运算")
    for key in keys:
        params = target.get("alpha" if key == "A" else "color") or {}
        if not (target.get("write_mask", 0) & (1 << "RGBA".index(key))):
            return "open", tr("The write mask excludes the selected channel.", "所选通道有写掩码")
        if params.get("dst") != "One" or params.get("op") not in ("Add", "Subtract", "RevSubtract"):
            return "open", tr("The blend factors or operation do not establish how the original color contributed.",
                              "混合因子或运算方式不足以确定原颜色的贡献")
    return "verified", tr(f"Fixed-function blending on RT{slots[0]} used the original value with destination factor One.",
                          f"RT{slots[0]} 的固定功能混合使用原值，目标因子 One")


def proof_point(eid, rid, proof, traces):
    """Resolve a citation without inferring anything about the producer or consumer."""
    if not isinstance(proof, dict) or not isinstance(proof.get("use"), str) or proof["use"] not in USAGE:
        raise ValueError(f"E{eid}: unknown relationship proof")
    name, xy, use = proof.get("trace"), proof.get("xy"), proof["use"]
    if (not isinstance(name, str) or name not in traces or not isinstance(xy, list)
            or len(xy) != 2 or any(type(x) is not int for x in xy)):
        raise ValueError(f"E{eid}: supply --trace and reference a recorded xy point")
    trace = traces[name]
    sample = trace["points"].get(tuple(xy))
    if not sample or trace["rid"] != rid or trace["end"] < eid:
        raise ValueError(f"E{eid}: point, RID or observation EID contradicts the trace")
    channel = proof.get("channel", use if use in ("depth", "stencil") else "RGB")
    if channel not in ("RGB", "R", "G", "B", "A", "depth", "stencil") or (
            use in ("depth", "stencil") and channel != use or
            use in ("blend", "retained") and channel in ("depth", "stencil")):
        raise ValueError(f"E{eid}: wrong proof channel")
    return trace, sample, channel


def verify(link, row, producer, branch, traces, is_output):
    """Return a narrow claim. A reason string or a matching candidate alone is insufficient."""
    proof = link.get("proof")
    if proof is None:
        return "open", tr("No evidence reference was supplied beyond text or a binding.", "仅有文字或绑定，缺少取证引用"), ""
    src, eid, rid = link["from"], row["eid"], link["rid"]
    trace, sample, channel = proof_point(eid, rid, proof, traces)
    name, xy, use = proof["trace"], proof["xy"], proof["use"]
    keys = [channel] if channel in ("depth", "stencil") else list(channel)
    ref = (f"{name} · ({xy[0]}, {xy[1]}) · {channel} · mip 0 / slice 0 / sample 0"
           f" · E{src} → E{eid} · {USAGE[use]}")
    if not sample["complete"]:
        return "open", tr("Pixel history is incomplete.", "像素历史不完整"), ref
    if any(k in sample.get("conflicts", ()) for k in keys):
        return "open", tr("The sampled value differs from the final pixel history value. Check the channel and sampling method.",
                          "取点与像素历史末值不一致，需复核通道和取样方式"), ref
    if not row.get("bound") or not producer or not producer.get("bound"):
        return "open", tr("Detailed producer or consumer bindings are missing.", "缺少生产或消费端的精查绑定"), ref
    if not is_output:
        return "open", tr("The producer output target is unconfirmed.", "生产端未确认该输出目标"), ref
    for entry in branch.get("uses", ()):
        kind = entry["usage"].split(".")[-1]
        if src < entry["eid"] < eid and kind in ("Clear", "Discard", "CopyDst", "ResolveDst", "CPUWrite", "GenMips"):
            return "open", tr(f"E{entry['eid']}: {kind} may have reset the contents. Check coverage.",
                              f"E{entry['eid']} 的 {kind} 可能重置内容，需核对覆盖范围"), ref
    producer_bound = producer["bound"]
    if channel in ("depth", "stencil"):
        epoch = trace.get("replay_epoch")
        diagnosed = {b["diagnostic_epoch"] for b in (row["bound"], producer_bound) if b.get("diagnostic_epoch")}
        if len(diagnosed) > 1 or (diagnosed and epoch and epoch not in diagnosed):
            return "open", tr("Diagnostics and history came from different replay epochs. Collect fresh evidence.",
                              "诊断与历史的回放代次不一致，需重新取证"), ref
        if diagnosed and not epoch and trace.get("sampling", {}).get("method") == "probe_pixels":
            return "open", tr("Pixel history lacks a reliable replay epoch and cannot be combined with diagnostics.",
                              "像素历史无可靠回放代次，不能与诊断拼接"), ref
        if producer_bound.get("depth") != rid:
            return "open", tr("The producer did not bind the same depth/stencil attachment.",
                              "生产端未绑定相同的深度 / 模板附件"), ref
        if channel == "depth" and (producer_bound.get("depth_state") or {}).get("write") is False:
            return "open", tr("The producer disabled depth writes.", "生产端禁止深度写入"), ref
    elif rid in producer_bound.get("rt", ()):
        slots = _output_slots(producer_bound, rid)
        if len(slots) != 1 or rid in producer_bound.get("uav", ()):
            return "open", tr("The producer color attachment is ambiguous.", "生产端颜色附件无法唯一对应"), ref
        outputs = ps_written_slots(producer_bound)
        mask = color_target(producer_bound, slots[0]).get("write_mask")
        if (outputs is not None and slots[0] not in outputs or
                mask is not None and not any(mask & (1 << "RGBA".index(k)) for k in keys)):
            return "open", tr("The producer output signature or write mask conflicts with the selected channels.",
                              "生产端输出签名或写掩码与所选通道冲突"), ref
    events = group_fragments(sample)
    fmt = trace["info"]["format"]
    status, value = _change(events, src, eid, keys, fmt)
    if status:
        return status, value, ref
    if keys == ["stencil"]:
        last = None
        for writer in events[src]:
            a = component(writer.get("preMod"), "stencil", fmt)
            b = component(writer.get("postMod"), "stencil", fmt)
            if a is None or b is None or writer.get("serialization_error"):
                return "open", tr("Producer stencil evidence is incomplete.", "生产端模板证据不完整"), ref
            if last is not None and last != a:
                return "open", tr("Stencil values do not match across consecutive producer fragments.",
                                  "生产端片元间模板前后值不连续"), ref
            last = b
            if a != b and (set(failed(writer)) - {"depthTestFailed", "stencilTestFailed"}
                           or writer.get("directShaderWrite") or not stencil_may_write(producer_bound, writer, a ^ b)):
                return "open", tr("The stencil change conflicts with the producer write mask, operation or fragment records.",
                                  "模板变化与生产端写掩码、操作或片元记录不一致"), ref
    batch = events.get(eid, [])
    if use == "resource":
        status, reason = _resource_read(row, producer, branch, proof, rid, trace["info"])
    else:
        if use == "retained":
            for f in batch:
                after = tuple(component(f.get("postMod"), k, fmt) for k in keys)
                if None in after or failed(f) and after != value:
                    return "open", tr("The final value at the consumer point is missing or contradicts the test result.",
                                      "消费点后值缺失或与测试结果矛盾"), ref
                if after != value:
                    return "excluded", tr("The selected channel values changed at this point instead of being preserved.",
                                          "该点所选通道数值已改变，不是原值留存"), ref
        status, reason = _target_read(row, rid, use, keys, batch, events[src])
    return status, reason, ref
