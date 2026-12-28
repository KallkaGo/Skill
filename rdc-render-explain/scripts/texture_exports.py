"""Same-event texture exports. Only group cache misses, never retry a sent export."""
import asyncio
from contextlib import ExitStack
import io
import secrets

from fusion import FusionError, StaleEvidence, replay_epoch, supports, unwrap


MAX_ITEMS = 8  # Fusion export_textures_v1


class MemoryPreview(io.BytesIO):
    """One TGA stream, owned by the encoder after the batch is validated."""
    suffix = ".tga"

    def __init__(self, info, data=b""):
        super().__init__(data)
        self.token = secrets.token_hex(16)
        # RenderDoc emits an 18-byte header and at most one RLE tag per pixel.
        self.limit = 18 + 5 * info["width"] * info["height"]

    def listen(self, stack):
        import _winapi
        from asyncio.windows_utils import PipeHandle

        # A local byte pipe, not an output file. Reserve it before sending the RPC.
        flags = _winapi.PIPE_ACCESS_INBOUND | _winapi.FILE_FLAG_OVERLAPPED | _winapi.FILE_FLAG_FIRST_PIPE_INSTANCE
        reject_remote_clients = 0x08
        pipe = stack.enter_context(PipeHandle(_winapi.CreateNamedPipe(
            r"\\.\pipe\rdc-preview-" + self.token, flags, reject_remote_clients, 1, 0, 256 * 1024, 0, 0)))
        proactor = asyncio.get_running_loop()._proactor
        return asyncio.create_task(self._receive(proactor, proactor.accept_pipe(pipe)))

    async def _receive(self, proactor, connected):
        pipe = await connected
        try:
            while chunk := await proactor.recv(pipe, 256 * 1024):
                if self.tell() + len(chunk) > self.limit:
                    raise FusionError("Oversized TGA preview")
                self.write(chunk)
        except BrokenPipeError:
            pass  # The writer closes the pipe at the end of the image.
        finally:
            pipe.close()
        if self.tell() < 18:
            raise FusionError("Missing TGA preview")
        self.seek(0)


def cached_preview(cache, eid, rid):
    """Both encodings carry the same display pixels. Do not open a GUI for a cached source."""
    if cache:
        for fmt in ("PNG", "TGA"):
            if cache.contains("export_texture", dict(event_id=eid, resource_id=rid, format=fmt)):
                return fmt


async def temporary_preview(query, eid, rid, path, info):
    if path.suffix != ".png":
        return path
    fmt = cached_preview(getattr(query, "cache", None), eid, rid)
    if fmt is None and await supports(query, "export_textures", "export_textures_memory_v1"):
        return MemoryPreview(info)
    if fmt is None:
        fmt = "TGA" if await supports(query, "export_textures", "export_textures_tga_v1") else "PNG"
    return path.with_suffix("." + fmt.lower())


async def _batch(query, eid, files, cache):
    items = [dict(resource_id=rid, format="TGA", preview_id=path.token) if isinstance(path, MemoryPreview)
             else dict(resource_id=rid, format=path.suffix[1:].upper(), output_path=str(path.absolute()))
             for rid, path in files]
    readers = []
    with ExitStack() as stack:
        try:
            for _, path in files:
                if isinstance(path, MemoryPreview):
                    readers.append(path.listen(stack))
            reply = await query("export_textures", event_id=eid, items=items)
            if readers:
                # SaveTexture has already closed every writer before replying.
                await asyncio.wait_for(asyncio.gather(*readers), timeout=5)
        finally:
            if readers:
                for task in readers:
                    task.cancel()
                await asyncio.gather(*readers, return_exceptions=True)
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
                or row.get("format") != item["format"]):
            raise FusionError(f"E{eid}: wrong texture in batch for {rid}")
        if isinstance(path, MemoryPreview):
            if row.get("preview_id") != path.token or "path" in row:
                raise FusionError(f"E{eid}: wrong preview stream for {rid}")
        elif (not isinstance(row.get("path"), str) or path.is_symlink() or not path.is_file()
              or not path.stat().st_size or not path.samefile(row["path"])):
            raise FusionError(f"E{eid}: wrong texture in batch for {rid}")
    if cache:
        cache.save_textures(eid, [item for item in items if "output_path" in item])


async def export_textures(query, eid, files, *, batches_only=False, on_stream=None):
    """Deliver each validated batch before opening another set of preview pipes."""
    cache = getattr(query, "cache", None)
    pending, singles, batched = [], [], []
    for rid, path in files:
        key = dict(event_id=eid, resource_id=rid, format=path.suffix[1:].upper())
        if not isinstance(path, MemoryPreview) and cache and cache.contains("export_texture", key):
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
                for rid, target in chunk:
                    if on_stream and isinstance(target, MemoryPreview):
                        await on_stream(eid, rid, target)
                    else:
                        batched.append((rid, target))
    else:
        singles.extend(pending)
    if not batches_only:
        for rid, path in singles:
            result = unwrap(await query("export_texture", event_id=eid, resource_id=rid,
                                        output_path=str(path), format=path.suffix[1:].upper(), compute_hash=False))
            if not path.is_file() or not path.samefile(result["path"]) or result.get("rid") != rid:
                raise ValueError(f"Wrong image returned for EID {eid}, {rid}")
    return batched
