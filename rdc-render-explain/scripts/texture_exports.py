"""Same-event texture exports. Only group cache misses, never retry a sent export."""
from fusion import FusionError, StaleEvidence, replay_epoch, supports, unwrap


MAX_ITEMS = 8  # Fusion export_textures_v1


def cached_preview(cache, eid, rid):
    """Both encodings carry the same display pixels. Do not open a GUI for a cached source."""
    if cache:
        for fmt in ("PNG", "TGA"):
            if cache.contains("export_texture", dict(event_id=eid, resource_id=rid, format=fmt)):
                return fmt


async def temporary_preview(query, eid, rid, path):
    if path.suffix != ".png":
        return path
    fmt = cached_preview(getattr(query, "cache", None), eid, rid)
    if fmt is None:
        fmt = "TGA" if await supports(query, "export_textures", "export_textures_tga_v1") else "PNG"
    return path.with_suffix("." + fmt.lower())


async def _batch(query, eid, files, cache):
    items = [dict(resource_id=rid, format=path.suffix[1:].upper(), output_path=str(path.absolute()))
             for rid, path in files]
    reply = await query("export_textures", event_id=eid, items=items)
    data = unwrap(reply)
    rows = data.get("items") if isinstance(data, dict) else None
    meta = reply.get("meta") or {}
    if (not isinstance(rows, list) or len(rows) != len(files) or meta.get("truncated")
            or type(meta.get("replay_seeks")) is not int or meta["replay_seeks"] != 1):
        raise FusionError(f"E{eid}: incomplete or unpositioned texture batch")
    epoch = replay_epoch(query)
    if epoch and data.get("replay_epoch") != epoch:
        raise StaleEvidence(f"E{eid}: texture replay changed", "STALE_EVIDENCE")
    # A partial or misordered batch must not seed the per-image cache.
    for (rid, path), item, row in zip(files, items, rows):
        if (not isinstance(row, dict) or row.get("ok") is False or row.get("error") or row.get("rid") != rid
                or row.get("format") != item["format"] or not isinstance(row.get("path"), str)
                or path.is_symlink() or not path.is_file() or not path.stat().st_size
                or not path.samefile(row["path"])):
            raise FusionError(f"E{eid}: wrong texture in batch for {rid}")
    if cache:
        cache.save_textures(eid, items)


async def export_textures(query, eid, files, *, batches_only=False):
    """Write fresh (RID, path) pairs. Optional DDS prefetch leaves single reads to raw_plane."""
    cache = getattr(query, "cache", None)
    pending, singles, batched = [], [], []
    for rid, path in files:
        key = dict(event_id=eid, resource_id=rid, format=path.suffix[1:].upper())
        if cache and cache.contains("export_texture", key):
            singles.append((rid, path))  # Existing export_texture path restores cached files exclusively.
        else:
            pending.append((rid, path))
    tga = any(path.suffix == ".tga" for _, path in pending)
    if tga and not await supports(query, "export_textures", "export_textures_tga_v1"):
        raise FusionError("TGA previews require export_textures_tga_v1")
    if tga or len(pending) > 1 and await supports(query, "export_textures", "export_textures_v1"):
        for i in range(0, len(pending), MAX_ITEMS):
            chunk = pending[i:i + MAX_ITEMS]
            if len(chunk) == 1 and chunk[0][1].suffix != ".tga":
                singles.extend(chunk)
            else:
                await _batch(query, eid, chunk, cache)
                batched.extend(chunk)
    else:
        singles.extend(pending)
    if not batches_only:
        for rid, path in singles:
            result = unwrap(await query("export_texture", event_id=eid, resource_id=rid,
                                        output_path=str(path), format=path.suffix[1:].upper(), compute_hash=False))
            if not path.is_file() or not path.samefile(result["path"]) or result.get("rid") != rid:
                raise ValueError(f"Wrong image returned for EID {eid}, {rid}")
    return batched
