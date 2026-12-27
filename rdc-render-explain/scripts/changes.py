"""Build per-channel change masks without reading back a sandboxed HTML canvas."""
import re
from contextlib import asynccontextmanager
import struct

from fusion import unwrap


class UnsupportedComparison(ValueError):
    """Valid snapshots, but there is no lossless channel mask for this layout."""


def preview_surface(header, length, size, code):
    """Unambiguous single-plane DX10 export, with no gamma or alpha conversion."""
    width, height = size
    if (length != 148 + width * height * 4 or len(header) != 148 or header[:4] != b"DDS "
            or header[84:88] != b"DX10" or struct.unpack_from("<I", header, 4)[0] != 124):
        return False
    h, w, pitch, depth, mips = struct.unpack_from("<5I", header, 12)
    fmt, dimension, flags, layers, alpha = struct.unpack_from("<5I", header, 128)
    return ((w, h) == size and pitch == width * 4 and depth <= 1 and mips <= 1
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


@asynccontextmanager
async def raw_plane(query, eid, rid, directory, size, sources, keep_code=None):
    path = sources.get((eid, rid))
    temporary = path is None
    try:
        if temporary:
            path = directory / f"compare-{eid}-{len(sources)}.dds"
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
        if temporary and keep_code and preview_surface(header, path.stat().st_size, size, keep_code):
            sources[eid, rid] = path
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
    return union.point([0] + [255] * 255, mode="1") if union is not None else None


def packed_planes(before, after, size, stride, layout):
    """Bound native working buffers to a strip, keeping one bit per changed pixel/plane."""
    from PIL import ImageChops

    width, height = size
    pitch = width * stride
    band = max(1, (2 << 20) // pitch)
    row_bytes = (width + 7) // 8
    planes = dict.fromkeys(("RGB", *layout))

    def store(channel, top, mask):
        if planes[channel] is None:
            planes[channel] = bytearray(height * row_bytes)
        planes[channel][top * row_bytes:(top + mask.height) * row_bytes] = mask.tobytes()

    for top in range(0, height, band):
        rows = min(band, height-top)
        length = rows * pitch
        a, b = before.read(length), after.read(length)
        if len(a) != length or len(b) != length:
            raise ValueError("Incomplete DDS for change mask")
        if a == b:
            continue
        rgb = None
        for channel, parts in layout.items():
            mask = difference(a, b, (width, rows), stride, parts)
            if mask is None:
                continue
            store(channel, top, mask)
            if channel != "A":
                rgb = mask if rgb is None else ImageChops.logical_or(rgb, mask)
        if rgb is not None:
            store("RGB", top, rgb)
    return planes


async def change_masks(query, directory, pic, previous, *, sources=None, encode=None, keep_code=None):
    """Compare native stored channel bits; zero changes do not imply zero work."""
    from PIL import Image

    if pic["ms"] > 1 or pic.get("previewWidth"):
        raise UnsupportedComparison("isolate needs an original-size single-sample target")
    size = pic["width"], pic["height"]
    if sources is None:
        sources = {}
    async with (raw_plane(query, previous, pic["rid"], directory, size, sources, keep_code) as (a, step, layout),
                raw_plane(query, pic["eid"], pic["rid"], directory, size, sources, keep_code) as (b, step_b, other)):
        if (step, layout) != (step_b, other):
            raise ValueError("Comparison formats differ")
        planes = packed_planes(a, b, size, step, layout)

    encoded = {}
    for ch, packed in planes.items():
        if packed is None:
            yield ch, 0, None
            continue
        bits = bytes(packed)
        if bits not in encoded:
            mask = Image.frombytes("1", size, bits).convert("L")
            count = mask.histogram()[255]
            matte = Image.merge("LA", (Image.new("L", size), mask))
            if encode is None:
                yield ch, count, matte
                continue
            encoded[bits] = (count, encode(matte))
            del mask, matte
        yield ch, *encoded[bits]
