"""Effective color targets, depth and stencil write enables and comparisons."""
import operator
import re

from language import tr
from pixels import component, failed

# RenderDoc CompareFunction, not the API-specific D3D or Vulkan numeric constants.
FUNCTIONS = ("Never", "AlwaysTrue", "Less", "LessEqual", "Greater", "GreaterEqual", "Equal", "NotEqual")
TEST = {"Less": operator.lt, "LessEqual": operator.le, "Greater": operator.gt,
        "GreaterEqual": operator.ge, "Equal": operator.eq, "NotEqual": operator.ne}


_SYSTEM_PS_OUTPUTS = {
    "sv_depth", "sv_depthgreaterequal", "sv_depthlessequal",
    "sv_stencilref", "sv_coverage", "gl_fragdepth", "gl_samplemask",
    "gl_fragstencilrefarb",
}
_PS_TARGET_RE = re.compile(r"^(?:sv_target|color)(\d*)$", re.IGNORECASE)


def ps_written_slots(bound):
    """Return exact RT slot indices a PS can output, or None when unknown/ambiguous."""
    shaders = bound.get("shaders")
    if isinstance(shaders, dict) and shaders and not shaders.get("ps"):
        return set()
    ps_outputs = bound.get("ps_outputs")
    if not isinstance(ps_outputs, list):
        return None
    slots = set()
    for name in ps_outputs:
        if not isinstance(name, str):
            return None
        low = name.strip().lower()
        if low in _SYSTEM_PS_OUTPUTS:
            continue
        match = _PS_TARGET_RE.match(low)
        if not match:
            return None
        slots.add(int(match.group(1)) if match.group(1) else 0)
    return slots


def color_target(bound, slot):
    """Resolve independent blending before inspecting a mask or a destination factor."""
    blend = bound.get("blend")
    if not isinstance(blend, dict) or not isinstance(blend.get("targets"), list):
        return {}
    independent = blend.get("independent_blend")
    if independent is False:
        slot = 0
    elif independent is not True and slot:
        return {}
    return next((t for t in blend["targets"] if t.get("slot") == slot), {})


def old_color_needed(bound, slot):
    """Only exclude a proven non-read. Uncovered pixels may still retain their value."""
    target = color_target(bound, slot)
    if target.get("write_mask") == 0:
        return False
    if target.get("logic_enabled") is not False:
        return True
    return target.get("enabled") is not False


def destination_blend(target):
    """Prioritise an explicit colour dependency for inspection; not proof of pixel contribution."""
    color = target.get("color") or {}
    return (target.get("enabled") is True and target.get("logic_enabled") is not True
            and (color.get("dst") not in (None, "Zero")
                 or color.get("src") in ("DstCol", "InvDstCol", "DstAlpha", "InvDstAlpha")
                 or color.get("op") in ("Minimum", "Maximum", "Min", "Max")))


def has_stencil(bound):
    fmt = ((bound.get("depth_meta") or {}).get("fmt") or "").upper()
    # A missing/typeless format is not sufficient to rule stencil out.
    return "S8" in fmt or not fmt.startswith(("D32", "D16", "R16_", "R32_"))


def _faces(state, fragment=None, bound=None):
    if not ("front" in state or "back" in state):
        return [state]
    facing = (fragment or {}).get("frontFacing")
    # Some D3D histories omit frontFacing. Only a surviving triangle with
    # single-sided culling and no topology-changing stage has a known face.
    if (facing is None and bound and fragment and fragment.get("backfaceCulled") is False
            and (bound.get("topology") or "").split(".")[-1] in ("TriangleList", "TriangleStrip")
            and not any(bound.get("shaders", {}).get(s) for s in ("hs", "ds", "gs"))):
        facing = {"Back": True, "Front": False}.get((bound.get("rasterizer") or {}).get("cull"))
    names = ["front" if facing else "back"] if type(facing) is bool else ["front", "back"]
    return [state.get(k) or {} for k in names]


def _mask(face, state, name, alias):
    mask = face.get(name, face.get(alias, state.get(name, state.get(alias))))
    return mask & 255 if type(mask) is int and 0 <= mask <= 0xffffffff else None


def stencil_may_write(bound, fragment=None, changed_bits=0):
    """Unknown is a candidate, never proof. Reject a contradictory write mask or Keep."""
    state = bound.get("stencil_state") or {}
    if not has_stencil(bound) or state.get("enabled") is False:
        return False
    ops = ("failOperation", "depthFailOperation", "passOperation")
    if fragment:
        ops = (ops[0] if fragment.get("stencilTestFailed") else
               ops[1] if fragment.get("depthTestFailed") else ops[2],)
    for face in _faces(state, fragment, bound):
        mask = _mask(face, state, "writeMask", "write_mask")
        if mask == 0 or mask is not None and changed_bits & ~mask:
            continue
        if any(face.get(k) not in (0, "Keep", "StencilOperation.Keep") for k in ops):
            return True
    return False


def comparison_name(func):
    if type(func) is int and 0 <= func < len(FUNCTIONS):
        return FUNCTIONS[func]
    return func.split(".")[-1] if isinstance(func, str) else None


def stencil_may_reject(bound):
    """Only skip a comparison when it cannot reject either face."""
    state = bound.get("stencil_state") or {}
    if not has_stencil(bound) or state.get("enabled") is False:
        return False
    return any(comparison_name(face.get("function", face.get("func"))) != "AlwaysTrue"
               for face in _faces(state))


def _comparison(state, face):
    func = comparison_name(face.get("function", face.get("func")))
    ref = face.get("reference", face.get("ref", state.get("reference", state.get("ref"))))
    mask = _mask(face, state, "compareMask", "read_mask")
    if func not in TEST or not mask or type(ref) is not int or not 0 <= ref <= 0xffffffff:
        return None
    return func, ref & mask, mask


def stencil_label(bound):
    """Readable fixed-function settings; a configuration is not a fragment verdict."""
    state = bound.get("stencil_state") or {}
    if state.get("enabled") is not True:
        return tr("Test disabled · No stencil writes", "测试关闭 · 不写模板") if state.get("enabled") is False else tr("Unknown stencil state", "模板状态未知")
    labels = []
    for face in _faces(state):
        func = comparison_name(face.get("function", face.get("func"))) or tr("Unknown comparison", "比较未知")
        ref = face.get("reference", face.get("ref", state.get("reference", state.get("ref"))))
        read = _mask(face, state, "compareMask", "read_mask")
        write = _mask(face, state, "writeMask", "write_mask")
        parts = [func, tr(f"Reference {ref}", f"参考值 {ref}") if type(ref) is int and ref >= 0 else tr("Unknown reference", "参考值未知")]
        for name, mask in ((tr("Read", "读"), read), (tr("Write", "写"), write)):
            parts.append(tr(f"{name} mask 0x{mask:02X}", f"{name}掩码 0x{mask:02X}") if mask is not None else tr(f"{name} mask unknown", f"{name}掩码未知"))
        labels.append(" · ".join(parts))
    return labels[0] if len(set(labels)) == 1 else tr("Front: ", "正面 ") + labels[0] + tr("; Back: ", "；背面 ") + labels[1]


def stencil_dependency(bound, writers, batch):
    """Prove that this producer's change matters to an observed stencil comparison."""
    state = bound.get("stencil_state") or {}
    if state.get("enabled") is not True or not has_stencil(bound):
        return "open", tr("Cannot confirm whether stencil testing is enabled", "未确认模板测试使能状态")
    if any(str(s).lower().startswith(("sv_stencilref", "gl_fragstencilref")) for s in bound.get("ps_outputs", [])):
        return "open", tr("The shader can override the stencil reference. The fragment’s actual reference is missing.", "Shader 可改写模板参考值，缺少片元实际参考值")
    start = component(writers[0].get("preMod"), "stencil", "")
    end = component(writers[-1].get("postMod"), "stencil", "")
    if start is None or end is None:
        return "open", tr("Incomplete stencil values before or after the write", "模板前后值证据不完整")
    witness = None
    for f in batch:
        # Only fragments which still see this exact version can witness the link.
        value = component(f.get("preMod"), "stencil", "")
        if value is None:
            return "open", tr("Missing initial stencil value for the consuming fragment", "消费片元模板前值证据不完整")
        if value != end:
            break
        flags = set(failed(f))
        if flags - {"stencilTestFailed"}:
            continue
        rejected = f.get("stencilTestFailed")
        if type(rejected) is not bool or f.get("directShaderWrite") or f.get("serialization_error"):
            return "open", tr("No reliable per-fragment stencil test record", "缺少可信的逐片元模板测试记录")
        tests = {_comparison(state, face) for face in _faces(state, f, bound)}
        if None in tests or len(tests) != 1:
            return "open", tr("Invalid stencil function, reference or read mask, or ambiguous face orientation", "模板比较函数、参考值或读掩码无效，或正反面不确定")
        func, ref, mask = tests.pop()
        passed = TEST[func](ref, value & mask)
        if passed == rejected:
            return "open", tr("Stencil comparison conflicts with the fragment test record", "模板比较与片元测试记录冲突")
        if TEST[func](ref, start & mask) != passed:
            result = tr("passed", "通过") if passed else tr("failed", "拒绝")
            witness = tr(f"Stencil {func} (reference & mask = {ref}, read mask 0x{mask:02X}), prior value {value}: test {result}", f"模板 {func}（参考值 & 掩码 = {ref}，读掩码 0x{mask:02X}），前值 {value}，测试{result}")
        after = component(f.get("postMod"), "stencil", "")
        if after is None:
            return "open", tr("Missing final stencil value for the consuming fragment", "消费片元模板后值证据不完整")
        if after != end:
            break
    if witness:
        return "verified", witness
    return "open", tr("No valid comparison was found that depended on this stencil change", "未找到依赖这次模板改写的有效比较记录")
