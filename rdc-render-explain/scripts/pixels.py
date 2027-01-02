"""Interpret recorded fragments. A value change is not a final visibility test."""
from collections import defaultdict
from math import isclose

from language import Labels

FAILURES = Labels({
    "backfaceCulled": ("Back-face culling", "背面剔除"),
    "depthClipped": ("Depth clipping", "深度裁剪"),
    "viewClipped": ("Viewport clipping", "视口裁剪"),
    "scissorClipped": ("Scissor test", "剪裁测试"),
    "sampleMasked": ("Sample mask", "采样掩码"),
    "shaderDiscarded": ("Shader discard", "Shader 丢弃"),
    "depthTestFailed": ("Depth test failed", "深度测试失败"),
    "stencilTestFailed": ("Stencil test failed", "模板测试失败"),
    "depthBoundsFailed": ("Depth bounds test failed", "深度范围测试失败"),
    "predicationSkipped": ("Skipped by predication", "条件执行跳过"),
})


def failed(fragment):
    return [key for key in FAILURES if fragment.get(key) is True]


def pixel_changes(items, fmt=""):
    """List transitions in recorded fragments, including multiple fragments in one event."""
    changes = {}
    for item in items:
        rejected = failed(item)
        for key in ("R", "G", "B", "A", "depth", "stencil"):
            # A failed depth/stencil test can still update stencil via its fail op.
            if rejected and (key != "stencil" or not set(rejected) <= {"depthTestFailed", "stencilTestFailed"}):
                continue
            a = component(item.get("preMod"), key, fmt)
            b = component(item.get("postMod"), key, fmt)
            if a is None or b is None or a == b:
                continue
            for changed in (key, "color") if key in "RGBA" else (key,):
                ids = changes.setdefault(changed, [])
                if not ids or ids[-1] != item["eventId"]:
                    ids.append(item["eventId"])
    return changes


def history_complete(history):
    return bool(history and "items" in history and history.get("offset", 0) == 0
                and history.get("next_offset") is None and history.get("complete", True)
                and len(history["items"]) == history.get("total", len(history["items"])))


def annotate(sample, fmt):
    history = sample.get("pixel_history")
    sample["complete"] = history_complete(history) and not sample.get("probe_error")
    if history:
        items = history["items"]
        sample["changes"] = pixel_changes(items, fmt)
        sample["tests"] = [{"eid": f["eventId"], "failed": failed(f)} for f in items if failed(f)]
    return sample


def component(mod, key, fmt):
    """Read one actual channel; never use a missing or sentinel depth as a match."""
    if not mod:
        return None
    if key in ("depth", "stencil"):
        value = mod.get(key)
        if key == "stencil":
            return value if type(value) is int and 0 <= value <= 255 else None
        return value if type(value) in (float, int) and value >= 0 else None
    color = mod.get("col")
    if isinstance(color, dict):
        name = "uintValue" if "UINT" in fmt else "intValue" if "SINT" in fmt else "floatValue"
        color = color.get(name)
    i = "RGBA".index(key)
    if isinstance(color, list) and i < len(color) and type(color[i]) in (float, int):
        return color[i]
    return None


def group_fragments(sample):
    events = defaultdict(list)
    for f in sample.get("pixel_history", {}).get("items", []):
        events[f["eventId"]].append(f)
    return events


def observation_conflicts(sample, fmt):
    """Compare the final native color only when the two queries have the same interpretation."""
    layout, _, kind = fmt.partition("_")
    if not layout.startswith(("R", "B")) or kind not in ("UNORM", "SNORM", "FLOAT", "UINT", "SINT"):
        return []
    items = sample["pixel_history"]["items"]
    if not items:
        return []
    picked = {"col": sample.get("pick_pixel", {}).get("value")}
    final = items[-1].get("postMod")
    conflicts = []
    for key in "RGBA":
        if key not in layout:
            continue
        a, b = component(picked, key, fmt), component(final, key, fmt)
        if a is None or b is None:
            continue
        if a != b and (kind in ("UINT", "SINT") or not isclose(a, b, rel_tol=1e-5, abs_tol=1e-7)):
            conflicts.append(key)
    return conflicts


def check_sample(sample, rid, end, width, height, fmt=""):
    x, y = sample["x"], sample["y"]
    if type(x) is not int or type(y) is not int or not (0 <= x < width and 0 <= y < height):
        raise ValueError("Trace point outside texture")
    for tool in ("pick_pixel", "pixel_history"):
        record = sample.get(tool)
        if record and (record.get("rid"), record.get("x"), record.get("y")) != (rid, x, y):
            raise ValueError(f"{tool}: trace location mismatch")
    last = 0
    for f in sample.get("pixel_history", {}).get("items", []):
        eid = f.get("eventId")
        if type(eid) is not int or not 0 < eid <= end or eid < last:
            raise ValueError("Pixel history is out of order or beyond observation EID")
        last = eid
    annotate(sample, fmt)
    local = observation_conflicts(sample, fmt) if sample["complete"] else []
    sample["conflicts"] = list(dict.fromkeys([*sample.get("conflicts", ()), *local]))
    return sample


def index_trace(data, capture):
    """Refer only to samples in an explicitly supplied receipt, not paths in the recipe."""
    sel, info = data["selection"], data["texture"]
    rid = sel["rid"]
    width, height = info["width"], info["height"]
    if (data["capture"] != capture or sel.get("capture") != capture or info["rid"] != rid
            or sel.get("schema") != "rdc-mark/1" or sel.get("origin") != "top-left"
            or [sel.get(k) for k in ("mip", "slice", "sample")] != [0, 0, 0]
            or info.get("ms_samples", 1) > 1 or (sel["width"], sel["height"]) != (width, height)
            or type(sel["eid"]) is not int or sel["eid"] <= 0):
        raise ValueError("Trace capture, target, dimensions or subresource mismatch")
    points = {}
    for sample in data["samples"]:
        check_sample(sample, rid, sel["eid"], width, height, info["format"])
        xy = sample["x"], sample["y"]
        if xy in points:
            raise ValueError(f"Duplicate trace point: {xy}")
        points[xy] = sample
    return dict(rid=rid, end=sel["eid"], info=info, points=points, sampling=data.get("sampling", {}),
                replay_epoch=data.get("replay_epoch"))
