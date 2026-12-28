"""Build per-channel change masks without reading back a sandboxed HTML canvas."""
import re
import secrets
from contextlib import asynccontextmanager
import struct

from fusion import unwrap
from texture_exports import export_textures


class UnsupportedComparison(ValueError):
    """Valid snapshots, but there is no lossless channel mask for this layout."""


def tag_depth(info):
    """Use the DSV binding, not just a typeless texture format, to identify the planes."""
    fmt = info["format"].upper().removeprefix("DXGI_FORMAT_")
    if not fmt.startswith("S8"):
        info["depthView"] = "DS" if any(x in fmt for x in ("S8", "R24G8", "R32G8X24")) else "D"


def preview_channels(info):
    """Only compare the channels represented by this view, never padded TGA lanes."""
    fmt = info["format"].upper().removeprefix("DXGI_FORMAT_")
    if not all(info.get(k, 1) == 1 for k in ("arraysize", "mips", "ms_samples", "depth")):
        return ""
    if info.get("depthView"):
        return "RG" if info["depthView"] == "DS" else "R"
    if "_UINT" in fmt or "_SINT" in fmt or "_SNORM" in fmt:
        return ""
    layout = fmt.split("_")[0]
    if not re.fullmatch(r"(?:[RGBAX]\d+)+", layout):
        return ""
    return "".join(c for c in "RGBA" if c in layout)


def preview_surface(header, length, size, code):
    """Unambiguous single-plane DX10 export, with no gamma or alpha conversion."""
    width, height = size
    row_bytes = width * (2 if code == 49 else 4)
    if (length != 148 + row_bytes * height or len(header) != 148 or header[:4] != b"DDS "
            or header[84:88] != b"DX10" or struct.unpack_from("<I", header, 4)[0] != 124):
        return False
    h, w, pitch, depth, mips = struct.unpack_from("<5I", header, 12)
    fmt, dimension, flags, layers, alpha = struct.unpack_from("<5I", header, 128)
    return ((w, h) == size and pitch == row_bytes and depth <= 1 and mips <= 1
            and fmt == code and dimension == 3 and not flags & 4 and layers == 1 and alpha in (0, 1))


def byte_layout(code):
    """Each logical channel is a set of (byte offset, bit mask) pairs."""
    try:
        from PIL.DdsImagePlugin import DXGI_FORMAT
        name = DXGI_FORMAT(code).name
    except (ImportError, ValueError) as exc:
        raise UnsupportedComparison("Unknown DXGI layout") from exc
    if name.startswith("D32_FLOAT_S8"):
        channels = "R32G8X24"
    elif name.startswith("D24_UNORM_S8"):
        channels = "R24G8"
    else:
        channels = name.split("_")[0].replace("D", "R")
    if not re.fullmatch(r"(?:[RGBAX]\d+)+", channels):
        raise UnsupportedComparison(f"{name}: use before without isolate for this packed or compressed format")
    layout = {}
    bit = 0
    for channel, width in re.findall(r"([RGBAX])(\d+)", channels):
        stop = bit + int(width)
        while bit < stop:
            take = min(8 - bit % 8, stop - bit)
            if channel != "X":
                layout.setdefault(channel, []).append((bit // 8, ((1 << take) - 1) << (bit % 8)))
            bit += take
    if not layout or bit % 8:
        raise UnsupportedComparison(f"{name}: expected whole bytes per pixel")
    return bit // 8, layout


def trim_recent(recent, previous, eid):
    # Bound scratch space to the two actions being compared, including their MRTs.
    for key in list(recent):
        if key[0] not in (previous, eid):
            recent.pop(key).unlink()


async def prefetch_planes(query, directory, previous, eid, rids, sources, recent, *, previews=None, on_stream=None):
    """Position once per event for native MRT/depth snapshots. Never batch across a draw."""
    if not rids or len(rids) < 2 and not previews:
        return []
    trim_recent(recent, previous, eid)
    cache = getattr(query, "cache", None)
    if cache and not cache.fits_budget(2 * len(rids)):
        return []  # At the limit, preserve the per-attachment order and partial evidence.
    saved = []
    for event in (previous, eid):
        files = [(rid, directory / f"compare-{event}-{secrets.token_hex(6)}.dds") for rid in rids
                 if (event, rid) not in sources and (event, rid) not in recent
                 and not (cache and cache.contains("export_texture", dict(event_id=event, resource_id=rid, format="DDS")))]
        if files and previews:
            files.extend(await previews(event))
        if len(files) > 1:
            for rid, path in await export_textures(query, event, files, batches_only=True, on_stream=on_stream):
                if path.suffix == ".dds":
                    recent[event, rid] = path
                else:
                    saved.append((event, rid, path))
    return saved


@asynccontextmanager
async def raw_plane(query, eid, rid, directory, size, sources, keep_code=None, *, recent=None, after=False):
    path = sources.get((eid, rid))
    temporary = path is None
    if temporary and recent is not None:
        path = recent.pop((eid, rid), None)
    try:
        if path is None:
            path = directory / f"compare-{eid}-{secrets.token_hex(6)}.dds"
            result = unwrap(await query("export_texture", event_id=eid, resource_id=rid, format="DDS",
                                        output_path=str(path), compute_hash=False))
            if not path.samefile(result["path"]) or result["rid"] != rid:
                raise ValueError(f"E{eid}: wrong comparison texture")
        with path.open("rb") as f:
            header = f.read(148)
            if len(header) != 148 or header[:4] != b"DDS ":
                raise ValueError("Incomplete or invalid DDS for change mask")
            if header[84:88] != b"DX10":
                raise UnsupportedComparison("isolate requires DX10 DDS")
            height, width, pitch = struct.unpack_from("<III", header, 12)
            fmt, dimension, flags, layers = struct.unpack_from("<IIII", header, 128)
            stride, layout = byte_layout(fmt)
            if (width, height) != size:
                raise ValueError("Comparison dimensions differ")
            if dimension != 3 or flags & 4 or layers != 1 or pitch != width * stride:
                raise UnsupportedComparison("isolate needs a single, tightly packed 2D target")
            yield f, stride, layout
        # Only a successfully compared, unambiguous UNORM surface can double as a preview.
        if (keep_code and (eid, rid) not in sources
                and preview_surface(header, path.stat().st_size, size, keep_code)):
            if recent is not None:
                recent.pop((eid, rid), None)
            sources[eid, rid] = path
            temporary = False
        elif temporary and after and recent is not None:
            # Reuse as the next native 'before', never as a display-ready image.
            recent[eid, rid] = path
            temporary = False
    finally:
        if temporary:
            path.unlink(missing_ok=True)


def difference(a, b, size, stride, parts):
    from PIL import Image, ImageChops

    union = None
    for offset, bits in parts:
        x, y = a[offset::stride], b[offset::stride]
        if x == y:
            continue
        if bits != 255:
            keep = bytes(v & bits for v in range(256))
            x, y = x.translate(keep), y.translate(keep)
            if x == y:
                continue
        delta = ImageChops.difference(Image.frombuffer("L", size, x, "raw", "L", 0, 1),
                                      Image.frombuffer("L", size, y, "raw", "L", 0, 1))
        union = delta if union is None else ImageChops.lighter(union, delta)
    return union


def channel_masks(deltas):
    """Threshold both sources identically. Alpha never contributes to RGB coverage."""
    from PIL import ImageChops

    rgb = None
    for ch, delta in deltas:
        mask = delta.point([0] + [255] * 255, mode="1") if delta is not None else None
        if ch != "A" and mask is not None:
            rgb = mask if rgb is None else ImageChops.logical_or(rgb, mask)
        yield ch, mask
    yield "RGB", rgb


def packed_planes(before, after, size, stride, layout):
    """Bound native working buffers to a strip, keeping one bit per changed pixel/plane."""
    from PIL import Image, ImageChops

    width, height = size
    pitch = width * stride
    # Short strips keep distant changes from expanding one another's bounds.
    band = max(1, (384 << 10) // pitch)
    row_bytes = (width + 7) // 8
    planes = dict.fromkeys(("RGB", *layout))

    def store(channel, offset, mask):
        if planes[channel] is None:
            planes[channel] = Image.new("L", (row_bytes, height))
        packed = Image.frombytes("L", ((mask.width + 7) // 8, mask.height), mask.tobytes())
        planes[channel].paste(packed, offset)

    for top in range(0, height, band):
        rows = min(band, height-top)
        length = rows * pitch
        a, b = before.read(length), after.read(length)
        if len(a) != length or len(b) != length:
            raise ValueError("Incomplete DDS for change mask")
        if a == b:
            continue
        # Look at every native byte before splitting packed channels. Align the
        # left edge to a mask byte so even an odd-width crop pastes back exactly.
        offset, region = (0, top), (width, rows)
        if a[:stride] == b[:stride] or a[-stride:] == b[-stride:]:
            x = Image.frombuffer("L", (pitch, rows), a, "raw", "L", 0, 1)
            y = Image.frombuffer("L", (pitch, rows), b, "raw", "L", 0, 1)
            left, first, right, last = ImageChops.difference(x, y).getbbox()
            left = (left // stride) & ~7
            right = (right + stride - 1) // stride
            if (right - left) * (last - first) < width * rows * 0.8:
                rect = (left * stride, first, right * stride, last)
                a, b = x.crop(rect).tobytes(), y.crop(rect).tobytes()
                offset, region = (left // 8, top + first), (right - left, last - first)
            del x, y
        deltas = ((ch, difference(a, b, region, stride, parts)) for ch, parts in layout.items())
        for channel, mask in channel_masks(deltas):
            if mask is not None:
                store(channel, offset, mask)
    return {channel: mask.tobytes() if mask is not None else None for channel, mask in planes.items()}


def mask_alpha(image):
    """Return an L plane from a binary palette PNG or a cached mask with explicit alpha."""
    if image.mode == "P" and image.info.get("transparency") == 0:
        return image.point([0] + [255] * 255, mode="L")
    return image.getchannel("A")


async def change_masks(query, directory, pic, previous, *, sources=None, encode=None, keep_code=None, recent=None):
    """Compare native stored channel bits; zero changes do not imply zero work."""
    if pic["ms"] > 1 or pic.get("previewWidth"):
        raise UnsupportedComparison("isolate needs an original-size single-sample target")
    size = pic["width"], pic["height"]
    if sources is None:
        sources = {}
    if recent is not None:
        trim_recent(recent, previous, pic["eid"])
    async with (raw_plane(query, previous, pic["rid"], directory, size, sources, keep_code,
                          recent=recent) as (a, step, layout),
                raw_plane(query, pic["eid"], pic["rid"], directory, size, sources, keep_code,
                          recent=recent, after=True) as (b, step_b, other)):
        if (step, layout) != (step_b, other):
            raise ValueError("Comparison formats differ")
        planes = packed_planes(a, b, size, step, layout)

    for item in encode_masks(planes, size, encode):
        yield item


def preview_record(before, after, channels, encode, *, stencil=False):
    """Compare source-size TGA channels before thumbnailing, false colour or WebP."""
    from PIL import ImageChops

    if before.size != after.size or before.mode != after.mode:
        raise ValueError("Incompatible preview pair")
    extra = {}

    def deltas():
        for ch in channels:
            a, b = before.getchannel(ch), after.getchannel(ch)
            delta = ImageChops.difference(a, b)
            if not delta.getbbox():
                yield ch, None
                continue
            if stencil and ch == "G":
                # A single arrow is valid only if every changed pixel agrees.
                values = [[v for v, n in enumerate(im.histogram(mask=delta)) if n] for im in (a, b)]
                if all(len(v) == 1 for v in values):
                    extra["transition"] = [v[0] for v in values]
            yield ch, delta

    planes = {ch: mask.tobytes() if mask else None for ch, mask in channel_masks(deltas())}
    return mask_record(encode_masks(planes, before.size, encode), basis="preview", **extra)


def mask_record(items, **metadata):
    """Store each encoded mask once. Plane indices are local to this comparison."""
    urls, planes = {}, {}
    for ch, count, url in items:
        planes[ch] = [urls.setdefault(url, len(urls)) if url else -1, count]
    return dict(planes=planes, masks=list(urls), **metadata)


def encode_masks(planes, size, encode):
    from PIL import Image

    encoded = {}
    for ch, bits in planes.items():
        if bits is None:
            yield ch, 0, None
            continue
        if bits not in encoded:
            # Pillow's mode 1 row encoder zero-pads the last byte of each row.
            count = int.from_bytes(bits, "little").bit_count()
            if encode is None:
                mask = Image.frombytes("1", size, bits).convert("L")
                yield ch, count, Image.merge("LA", (Image.new("L", size), mask))
                continue
            # Both palette entries are black; only index 0 is transparent.
            mask = Image.frombytes("P", size, bits, "raw", "P;1")
            mask.putpalette(bytes(6))
            mask.info["transparency"] = 0
            encoded[bits] = (count, encode(mask))
            del mask
        yield ch, *encoded[bits]
