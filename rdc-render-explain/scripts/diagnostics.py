"""State-only diagnosis of a specific Draw's depth/stencil attachment."""
from language import tr
from attachments import has_stencil, stencil_label
from fusion import (FusionError, SessionFailure, StaleEvidence, UNSUPPORTED, full_evidence,
                    replay_epoch, supports)

SUBRESOURCE = dict(mip=0, slice_index=0, sample=0)


def needs_state(bound, aspect):
    if not bound.get("depth") or aspect == "stencil" and not has_stencil(bound):
        return False
    state = bound.get(aspect + "_state") or {}
    if type(state.get("enabled")) is not bool:
        return True
    if not state["enabled"]:
        return False
    if aspect == "depth":
        return state.get("func") is None
    faces = [state.get("front"), state.get("back")] if {"front", "back"} & state.keys() else [state]
    return any(not f or not ("function" in f or "func" in f)
               or not {"reference", "ref"}.intersection(f.keys() | state.keys())
               or not {"compareMask", "read_mask"}.intersection(f.keys() | state.keys()) for f in faces)


def _checked_state(data, rid):
    target = data.get("target") or {}
    if (data.get("status") != "ok" or target.get("rid") != rid or target.get("kind") != "depth_stencil"
            or any((data.get("subresource") or {}).get(k) != v for k, v in SUBRESOURCE.items())):
        raise FusionError(tr("Diagnostics did not confirm the same depth/stencil attachment and subresource", "诊断未确认同一深度 / 模板附件与子资源"))
    missing = data["missing"]
    if (data["errors"] or not data["complete"] and not missing
            or any(m.get("scope") not in ("state.blend", "state.raster") for m in missing)):
        raise FusionError(tr("Unreliable depth/stencil state in diagnostics: ", "诊断缺少可信的深度 / 模板状态：") + str(data["errors"] or missing)[:160])
    state = data.get("state") or {}
    return {k: state[k] for k in ("depth", "stencil")
            if isinstance(state.get(k), dict) and type(state[k].get("enabled")) is bool}


def _combine(old, new):
    """Missing fields may be filled, but known per-face settings cannot be replaced."""
    result = dict(old)
    for key, value in new.items():
        prior = old.get(key)
        if isinstance(prior, dict) and isinstance(value, dict):
            result[key] = _combine(prior, value)
        elif prior is None:
            result[key] = value
        elif value is not None and prior != value:
            raise FusionError(tr(f"Diagnostic {key} state conflicts with the original binding", f"诊断与原绑定的 {key} 状态矛盾"))
    return result


async def diagnose(query, row, *, expected_epoch=None):
    """Fill absent state only. Never request overlay files, picks, or duplicate histories."""
    b = row.get("bound") or {}
    rid = b.get("depth")
    if row.get("type") != "Draw" or not rid:
        return dict(status="skipped", reason=tr("Not a draw with a depth/stencil attachment", "不是带深度 / 模板附件的绘制"))
    target = dict(event_id=row["eid"], resource_id=rid, **SUBRESOURCE)
    cache = getattr(query, "cache", None)
    key = dict(target, view="full")
    epoch = expected_epoch or replay_epoch(query)
    data = cache.get("diagnose_draw:1", key) if cache else None
    if data and epoch and data.get("replay_epoch") != epoch:
        data = None
    snapshot = data is not None
    try:
        if expected_epoch and replay_epoch(query) not in (None, expected_epoch):
            raise StaleEvidence(tr("The current window and pixel evidence have different replay epochs", "当前窗口与像素证据的回放代次不同"))
        if not data:
            if not await supports(query, "diagnose_draw", "draw_diagnostics_v1"):
                return dict(status="unsupported", reason=tr("This window does not support diagnose_draw. Original bindings retained.", "当前窗口不支持 diagnose_draw，保留原绑定"))
            epoch = epoch or replay_epoch(query)
            data = await full_evidence(query, "diagnose_draw", target, epoch)
        states = _checked_state(data, rid)
        if not states:
            raise FusionError(tr("No usable depth/stencil state in diagnostics", "诊断没有可用的深度 / 模板状态"))
        epoch = data.get("replay_epoch")
        if not epoch:
            raise FusionError(tr("Diagnostics lack a reliable replay_epoch and were not merged with other evidence", "诊断缺少可靠的 replay_epoch，未与其他证据合并"))
        if b.get("diagnostic_epoch", epoch) != epoch:
            raise StaleEvidence(tr("Diagnostic state belongs to another replay epoch", "诊断状态属于不同回放代次"))
        additions = {}
        for aspect, state in states.items():
            name = aspect + "_state"
            old = b.get(name) or {}
            combined = _combine(old, state)
            if needs_state(b, aspect):
                additions[name] = combined
        if additions:
            b.update(additions, diagnostic_epoch=epoch)
        if not snapshot and cache and data["complete"] and not data["missing"]:
            cache.put("diagnose_draw:1", key, data)
        return dict(status="ok", rid=rid, replay_epoch=epoch, snapshot=snapshot,
                    filled=list(additions), depth=b.get("depth_state"), missing=data["missing"],
                    stencil=stencil_label(b) if has_stencil(b) else None)
    except SessionFailure:
        raise
    except StaleEvidence:
        return dict(status="stale",
                    reason=tr("Diagnostics and pixel evidence have different replay epochs. Collect fresh evidence.",
                              "诊断与像素证据的回放代次不同，需重新取证"))
    except FusionError as exc:
        return dict(status="unsupported" if exc.code in UNSUPPORTED else "incomplete", reason=str(exc)[:250])
