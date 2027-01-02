"""Build offline frame/region reports and query selections via the installed Fusion MCP."""
import argparse
import asyncio
import base64
import colorsys
from copy import copy
from bisect import bisect_left, bisect_right
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, nullcontext
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import time
import zlib
from collections import Counter, deque
from pathlib import Path

from changes import (UnsupportedComparison, change_masks, mask_record, prefetch_planes,
                     preview_channels, preview_record, preview_surface, tag_depth)
from collect import auto_trace_names, supplement
from constant_reads import collect_constants, merge_constants
from contributions import check_boundaries, follow
from diagnostics import diagnose, needs_state
from draw_io import assess, check_materials, scope
from effect_focus import prepare_focus
from evidence import proof_point
from fusion import (FusionError, RestartAnalysis, SessionFailure, actions, check_view, connect, identity,
                    inspect_bindings, read_many, samples, scan, selected_actions, supports, trace, unwrap)
from language import current, report_language, tr
from mesh import export_projection
from overview import (FULL_FRAME, WORK, bind_views, empty_work, first_look_node, frame_events, mrt_unwritten_reason, overview,
                      rid_may_be_written, selected_rows)
from pixels import index_trace
from readings import (STAGES, attach_programs, load_readings, programs_from, reader_spec, reading,
                      shader_batch, shader_digest, shaders, share_programs)
from replay_cache import ReplayCache
from sources import complete_sources, local_receipts, merge_details, report_branches
from study import (Study, apply_study, confirm_operations, fill_operations, fill_study_facts,
                   inventory, locate, preview_hints, same_inputs,
                   series_notes, sheet, study_rows, study_scope, write_text)
from texture_exports import MemoryPreview, cached_preview, export_textures, preview_pairs, temporary_preview
from upstream import needs_detail, walk


@contextmanager
def replay_folder(parent, prefix=".rdc-work-"):
    """A separate GUI process must also be able to create exports here."""
    if os.name != "nt":
        with tempfile.TemporaryDirectory(dir=parent, prefix=prefix) as tmp:
            yield Path(tmp)
        return
    # Python 3.13 gives TemporaryDirectory a private Windows ACL. Inherit the
    # chosen output directory's ACL instead; never change an existing ACL.
    base = parent.resolve(strict=True)
    tmp = base / (prefix + secrets.token_hex(12))
    tmp.mkdir()
    try:
        yield tmp
    finally:
        if tmp.exists():
            if tmp.resolve() != tmp or tmp.parent != base or tmp.is_symlink():
                raise OSError(f"Refusing to clean up redirected export directory: {tmp}")
            shutil.rmtree(tmp)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def matching(path, stamp):
    obj = read_json(path)
    if obj.get("capture") != stamp:
        raise ValueError(f"{path.name} belongs to a different or modified capture")
    return obj


def trace_files(paths, stamp):
    result = {}
    for path in paths:
        if path.name in result:
            raise ValueError("Use distinct trace filenames")
        result[path.name] = index_trace(matching(path, stamp), stamp)
    return result


PICTURE_CHANNELS = ("rgb", "alpha", "stencil")


def _dedup_spec(spec):
    """Deduplicate identical embedded image/mask URLs into a single-file texture pool."""
    images = spec.get("images") or {}
    masks = spec.get("masks") or []
    urls = [pic[ch] for pic in images.values() for ch in PICTURE_CHANNELS if isinstance(pic.get(ch), str)]
    urls.extend(m for m in masks if isinstance(m, str))
    pool = {url: i for i, url in enumerate(dict.fromkeys(urls))}
    if len(pool) == len(urls):
        return spec, None
    new_images = {k: dict(pic) for k, pic in images.items()}
    for pic in new_images.values():
        for ch in PICTURE_CHANNELS:
            if isinstance(pic.get(ch), str):
                pic[ch] = pool[pic[ch]]
    new_masks = [pool.get(m, m) for m in masks]
    return dict(spec, images=new_images, masks=new_masks), list(pool)


def report_parts(spec, *, combined=False):
    assets = Path(__file__).resolve().parents[1] / "assets"

    def inline(*names):
        return "\n".join((assets / name).read_text(encoding="utf-8") for name in names)

    template = inline("viewer.html")
    if current.get() == "zh":
        template = template.replace('<html lang="en">', '<html lang="zh-CN">', 1)
    # Keep scripts inert when viewer.html is opened without a capture.
    header, content = template.split('<template id="report-body">\n')
    body, footer = content.rsplit("</template>\n", 1)
    template = header[:header.index("<body>")] + "<body>\n" + body + footer
    chart = not combined and spec["mode"] in ("overview", "region")
    template = template.replace("/*RDC_STYLES*/", inline("viewer.css", "reader.css"))
    template = template.replace("__RDC_GRAPH__", inline("graph.js") if chart else "")
    # The scripts share one lexical scope. Initialize the viewer first, then bind controls before startViewer().
    scripts = inline("viewer.js", "draw_details.js", "media.js", "effect_focus.js",
                     "draw_compare.js", "shader.js", "flow.js", "reader.js")
    template = template.replace("__RDC_SCRIPTS__", scripts)
    spec = reader_spec(spec)
    spec["lang"] = current.get()
    emit_spec, pool = (spec, None) if combined else _dedup_spec(spec)
    prefix, suffix = template.split("__RDC_DATA__")
    encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if pool is not None:
        tag = '<script id="report" type="application/json">'
        before_tag, after_tag = prefix.split(tag, 1)
        yield before_tag
        yield '<script id="report-textures">const rdcTextures='
        for part in encoder.iterencode(pool):
            yield part.replace("<", r"\u003c")
        yield ";</script>\n"
        yield tag
        yield after_tag
    else:
        yield prefix
    # A single non-ASCII title should not widen every embedded PNG to UCS-2/4.
    for part in encoder.iterencode(emit_spec):
        yield part.replace("<", r"\u003c")
    yield suffix


def render(spec, *, combined=False):
    return "".join(report_parts(spec, combined=combined))


def positive(n):
    if type(n) is not int or n < 1:
        raise ValueError(f"Expected a positive integer, got {n!r}")
    return n


def validate(spec, programs, *, auto_facts=False):
    spec.pop("quality", None)
    spec.pop("shaderPrograms", None)
    if spec["mode"] not in ("frame", "region", "mark") or not spec["title"].strip():
        raise ValueError("Expected mode and title")
    if not spec["nodes"]:
        raise ValueError("No stages")
    if "flipOutputs" in spec and type(spec["flipOutputs"]) is not bool:
        raise ValueError("flipOutputs must be a boolean")
    if "guideIntro" in spec and not isinstance(spec["guideIntro"], str):
        raise ValueError("guideIntro must be text")
    seen = {}
    guided = set()
    for node in spec["nodes"]:
        eid = positive(node["eid"])
        start, end = node.get("range", [eid, eid])
        if (seen and eid <= next(reversed(seen))) or not positive(start) <= eid <= positive(end):
            raise ValueError(f"EID {eid}: anchors must increase and lie inside their range")
        for key in ("reads", "writes"):
            ids = node.get(key, [])
            if not isinstance(ids, list) or not all(isinstance(r, str) and r for r in ids):
                raise ValueError(f"EID {eid}: {key} must contain resource ID strings")
        links = node.get("links", [])
        if not isinstance(links, list) or any(not isinstance(link, dict) or not isinstance(link.get("rid"), str)
                                              or not isinstance(link.get("why"), str) or "from" not in link for link in links):
            raise ValueError(f"E{eid}: links require from, rid and why")
        check_boundaries(node)
        if not isinstance(node.get("constants", []), list):
            raise ValueError(f"E{eid}: expected a list of constant samples in constants")
        focus = node.get("focusSources", [])
        if not isinstance(focus, list) or any(
                not isinstance(f, dict) or set(f) != {"rid", "use"} or
                not isinstance(f["rid"], str) or not f["rid"].strip() or
                f["use"] not in ("depth", "stencil", "blend", "resource") for f in focus):
            raise ValueError(f"EID {eid}: focusSources needs rid and use (depth/stencil/blend/resource)")
        if focus:
            claims = {f["rid"] for f in focus}
            if claims.intersection(node.get("boundaries", {})) or claims.intersection(
                    link["rid"] for link in node.get("links", [])):
                raise ValueError(f"EID {eid}: choose focusSources, links or boundaries per RID")
        note = node.get("note", "")
        if not node["title"].strip() or not isinstance(note, str) or (not auto_facts and not note.strip()):
            raise ValueError(f"EID {eid}: missing explanation")
        if "extraNote" in node and (not auto_facts or not isinstance(node["extraNote"], str)):
            raise ValueError(f"E{eid}: extraNote requires text and a region report with --study")
        if "displayRid" in node and (not isinstance(node["displayRid"], str) or not node["displayRid"].strip()):
            raise ValueError(f"E{eid}: displayRid must name an output preview")
        if "story" in node:
            story = node["story"]
            if (not isinstance(story, list) or len(story) != 3
                    or not all(isinstance(s, str) for s in story)
                    or not story[1].strip() or not auto_facts and not all(s.strip() for s in story)):
                raise ValueError(f"E{eid}: story needs three phrases: input, operation, visible result")
        materials = node.get("materials", {})
        if not isinstance(materials, dict) or any(
                not isinstance(s, str) or not s.strip() for s in materials.values()):
            raise ValueError(f"E{eid}: materials maps input resource IDs to short explanations")
        if "guide" in node:
            chapter, guide = node.get("chapter"), node["guide"]
            if not isinstance(chapter, str) or not chapter.strip():
                raise ValueError(f"EID {eid}: guide requires a chapter")
            if not isinstance(guide, dict) or not all(
                    isinstance(guide.get(k), str) and guide[k].strip() for k in ("title", "note")):
                raise ValueError(f"EID {eid}: guide requires a title and a short note")
            if chapter in guided:
                raise ValueError(f"EID {eid}: choose only one guide stage per chapter")
            guided.add(chapter)
        for link in node.get("links", []):
            source = seen.get(positive(link["from"]))
            if not source or source["eid"] >= eid or not link["why"].strip():
                raise ValueError(f"EID {eid}: link must explain an earlier stage")
            if link["rid"] not in source.get("writes", []) or link["rid"] not in node.get("reads", []):
                raise ValueError(f"EID {eid}: link RID must appear in producer writes and consumer reads")
        slots = set()
        for view in node.get("views", []):
            if (not isinstance(view.get("rid"), str) or not view["rid"] or not view["label"].strip()
                    or type(view.get("flipY", False)) is not bool):
                raise ValueError(f"EID {eid}: invalid view")
            if "slot" in view:
                slot = view["slot"]
                if type(slot) is not int or slot < 0 or slot in slots:
                    raise ValueError(f"EID {eid}: invalid or duplicate color slot")
                slots.add(slot)
            if "gain" in view and positive(view["gain"]) > 256:
                raise ValueError(f"EID {eid}: preview gain must be 1–256")
            if view.get("role", "output") not in ("input", "output"):
                raise ValueError(f"EID {eid}: expected an input or output view")
            if view.get("role") == "input" and ("slot" in view or view["rid"] in node.get("writes", [])):
                raise ValueError(f"EID {eid}: an output is not a pre-event input; use before on the output")
            if "thumb" in view:
                positive(view["thumb"])
            if "before" in view and positive(view["before"]) >= eid:
                raise ValueError(f"EID {eid}: need an earlier comparison event")
            if type(view.get("isolate", False)) is not bool or (
                    view.get("isolate") and ("before" not in view or view.get("role") == "input" or "thumb" in view)):
                raise ValueError(f"EID {eid}: isolate requires an original-size output and before")
            view.pop("change", None)
            view.pop("focusBoxes", None)
            view.pop("deltaFrom", None)
            view.pop("comparisonNote", None)
            view.pop("unwritten", None)
            view.pop("reusedFrom", None)
        for field in ("checks", "sourceGaps", "sourceScope", "observations", "followed", "stops", "ops", "io",
                      "registers", "constantGaps", "textureSlots"):
            node.pop(field, None)
        for code in node.get("code", []):
            if "reading" in code:
                reading(eid, code, programs)
                continue
            if any(k in code for k in ("steps", "inference", "fixed")):
                raise ValueError(f"E{eid}: use reading for annotated shader computations")
            if code.get("mode", "code") not in ("code", "disasm", "source"):
                raise ValueError("Expected code, source or disasm")
            if not positive(code["first"]) <= positive(code["focus"]) <= positive(code["last"]):
                raise ValueError(f"EID {eid}: code focus outside excerpt")
            if code["last"] - code["first"] >= 120:
                raise ValueError("Choose up to 120 relevant lines per excerpt")
        seen[eid] = node
    if guided and any(not isinstance(n.get("chapter"), str) or not n["chapter"].strip() for n in spec["nodes"]):
        raise ValueError("Assign a chapter to every stage when using a guide")
    for eid, node in seen.items():
        guide = node.get("guide", {})
        if "steps" not in guide:
            continue
        steps = guide["steps"]
        if spec["mode"] != "region" or not isinstance(steps, list) or not steps:
            raise ValueError(f"E{eid}: guide.steps needs a sequence of region steps")
        ids = []
        for step in steps:
            if (not isinstance(step, list) or len(step) != 3 or type(step[0]) is not int or
                    step[0] not in seen or not all(isinstance(s, str) and s.strip() for s in step[1:])):
                raise ValueError(f"E{eid}: expected [event ID, label, explanation] for each guide step")
            ids.append(step[0])
        if ids != sorted(set(ids)) or eid not in ids or positive(guide.get("focus", eid)) not in ids:
            raise ValueError(f"E{eid}: guide steps must be ordered and include the lead and any focus event")
    if "start" in spec and spec["start"] not in seen:
        raise ValueError("start must be a stage anchor EID")
    if "highlight" in spec and (spec["mode"] != "region" or
                                not seen.get(positive(spec["highlight"]), {}).get("story")):
        raise ValueError("highlight must point to a region step with a story")


def encoded(image, *, fmt="png"):
    out = io.BytesIO()
    if fmt == "webp" and image.mode == "RGB":
        image.save(out, format="WEBP", quality=88, method=1)
        return "data:image/webp;base64," + base64.b64encode(out.getbuffer()).decode("ascii")
    image.save(out, format="PNG", compress_level=3 if image.mode == "RGB" else 6)
    if image.mode == "P" and out.tell() > 4096:
        # Sparse change masks favour runs, but patterned masks can favour ordinary deflate.
        runs = io.BytesIO()
        image.save(runs, format="PNG", compress_level=6, compress_type=zlib.Z_RLE)
        if runs.tell() < out.tell():
            out = runs
    if fmt == "webp" and image.mode == "L" and out.tell() > 256:
        # Alpha is an independent data plane, never a lossy colour preview.
        lossless = io.BytesIO()
        image.save(lossless, format="WEBP", lossless=True, quality=20, method=1)
        if lossless.tell() < out.tell():
            return "data:image/webp;base64," + base64.b64encode(lossless.getbuffer()).decode("ascii")
    return "data:image/png;base64," + base64.b64encode(out.getbuffer()).decode("ascii")


# Fusion's normalised PNG path can erase integer masks. Read the first
# subresource of the unconverted DX10 DDS instead (DXGI code, channels, bytes).
UINT_FORMATS = {"R8_UINT": (62, 1, 1), "R8G8_UINT": (50, 2, 1), "R8G8B8A8_UINT": (30, 4, 1),
                "R32_UINT": (42, 1, 4), "R32G32_UINT": (17, 2, 4)}

# For these single-surface layouts only, native UNORM bytes already are the
# preview channels. Require the actual DXGI code even for a typeless resource.
UNORM_PREVIEWS = {"R8G8_UNORM": (49, "RG"), "R8G8_TYPELESS": (49, "RG"),
                  "R8G8B8A8_UNORM": (28, "RGBA"), "R8G8B8A8_TYPELESS": (28, "RGBA"),
                  "B8G8R8A8_UNORM": (87, "BGRA"), "B8G8R8A8_TYPELESS": (87, "BGRA")}


def preview_code(info):
    if info["format"] in UNORM_PREVIEWS and all(
            info.get(k) == 1 for k in ("depth", "arraysize", "ms_samples", "mips")):
        return UNORM_PREVIEWS[info["format"]][0]


def cached_surface(cache, event, rid, info, directory, index, *, origin=None):
    # Reuse an unscaled source, not a thumbnail or a lossy report image.
    if not cache:
        return None
    if _source_ext(info) == "png":
        source = origin or event
        fmt = cached_preview(cache, source, rid)
        if fmt == "TGA":
            # Older caches stored raw previews. Decode in memory, never recreate the file.
            return MemoryPreview(info, cache.get("export_texture", dict(event_id=source, resource_id=rid, format=fmt)))
        if fmt and origin:
            path = directory / f"preview-{index}.{fmt.lower()}"
            if cache.restore_texture(dict(event_id=source, resource_id=rid, format=fmt), path):
                return path
    code = preview_code(info)
    if not code:
        return None
    path = directory / f"native-{index}.dds"
    if not cache.restore_texture(dict(event_id=event, resource_id=rid, format="DDS"), path):
        return None
    with path.open("rb") as fp:
        header = fp.read(148)
    if preview_surface(header, path.stat().st_size, (info["width"], info["height"]), code):
        return path
    path.unlink()


def uint_image(path, info):
    from PIL import Image

    width, height = info["width"], info["height"]
    fmt, channels, size = UINT_FORMATS[info["format"]]
    stride = channels * size
    pitch = width * stride
    with path.open("rb") as file:
        header = file.read(148)
        fields = [int.from_bytes(header[i:i+4], "little") for i in (4, 12, 16, 20, 128, 132)]
        if (len(header) != 148 or header[:4] != b"DDS " or header[84:88] != b"DX10"
                or fields != [124, height, width, pitch, fmt, 3]):
            raise ValueError(f"{path.name}: expected a matching, tightly packed 2D UINT DDS")
        data = file.read(pitch * height)
    if len(data) != pitch * height:
        raise ValueError(f"{path.name}: truncated DDS")
    dims = (width, height)
    zero = Image.new("L", dims)
    planes = [Image.frombytes("L", dims, data[(i+1)*size-1::stride]) for i in range(channels)]
    if channels == 4:
        return Image.merge("RGBA", planes)
    return Image.merge("RGB", [*planes, *([zero] * (3 - channels))])


def _stencil_palette():
    # Index is the stencil byte, not a draw-local rank. Keep orange for change overlays.
    colors = [22, 28, 38]
    for value in range(1, 256):
        hue = ((value * 0.61803398875) % 1 * 0.83 + 0.14) % 1
        rgb = colorsys.hsv_to_rgb(hue, 0.64 + 0.12 * (value % 2), 0.97 - 0.12 * (value % 3))
        colors.extend(round(255 * v) for v in rgb)
    return bytes(colors)


STENCIL_PALETTE = _stencil_palette()
# Lift small reversed-Z values with the same curve on both sides of the draw.
DEPTH_GRAY = [round(255 * (v / 255) ** 0.25) for v in range(256)]


def pack_picture(image, info, eid, rid, thumb=None, *, image_format="png"):
    from PIL import Image

    if image.size != (info["width"], info["height"]):
        raise ValueError(f"{rid}: preview and base mip dimensions differ")
    pic = dict(eid=eid, rid=rid, width=image.width, height=image.height,
               fmt=info["format"], ms=info.get("ms_samples", 1))
    depth = info.get("depthView")
    if depth:
        plane = image.getchannel("R") if "R" in image.getbands() else image.convert("L")
        rgb = plane.point(DEPTH_GRAY)
    else:
        # Split before scaling: premultiplied alpha would destroy RGB at A=0.
        rgb = image if image.mode == "RGB" and not thumb else image.convert("RGB")
    if thumb and max(image.size) > thumb:
        rgb.thumbnail((thumb, thumb), Image.Resampling.NEAREST if depth else Image.Resampling.LANCZOS)
        pic.update(previewWidth=rgb.width, previewHeight=rgb.height)
    pic.update(rgb=encoded(rgb, fmt="png" if depth else image_format), alpha=None)
    if depth:
        pic["depthGray"] = True
        if depth == "DS" and "G" in image.getbands():
            indices = image.getchannel("G")
            if indices.size != rgb.size:
                indices = indices.resize(rgb.size, Image.Resampling.NEAREST)
            colors = {str(v): "#" + STENCIL_PALETTE[v*3:v*3+3].hex()
                      for v, count in enumerate(indices.histogram()) if count}
            indices.putpalette(STENCIL_PALETTE)
            pic.update(stencil=encoded(indices), stencilValues=colors)
    elif "A" in image.getbands():
        alpha = image.getchannel("A")
        lo, hi = alpha.getextrema()
        if lo == hi:
            alpha = Image.new("L", (1, 1), lo)
        elif alpha.size != rgb.size:
            alpha = alpha.resize(rgb.size, Image.Resampling.LANCZOS)
        pic["alpha"] = encoded(alpha, fmt=image_format)
    return pic


def _source_ext(info):
    uint = info["format"] in UINT_FORMATS and info.get("depth", 1) == 1 and info.get("ms_samples", 1) == 1
    return "dds" if uint else "png"


def _source_path(directory, index, eid, info):
    return directory / f"{index:03d}-eid{eid}.{_source_ext(info)}"


async def export_source(query, eid, rid, directory, index, info, *, temporary=False):
    if temporary:
        path = cached_surface(getattr(query, "cache", None), eid, rid, info, directory, index)
        if path:
            return path
    path = _source_path(directory, index, eid, info)
    if temporary and path.suffix == ".png" and await supports(query, "export_textures", "export_textures_memory_v1"):
        path = MemoryPreview(info)
    await export_textures(query, eid, [(rid, path)])
    return path


async def export_previews(query, eid, files, *, shared, on_stream=None):
    if not files:
        return
    if not shared:
        await export_textures(query, eid, files, on_stream=on_stream)
        return
    # Keep partial exports out of the shared media directory, including on another drive.
    with replay_folder(files[0][1].parent) as tmp:
        staged = [(rid, tmp / path.name) for rid, path in files]
        await export_textures(query, eid, staged)
        for (_, source), (_, dest) in zip(staged, files):
            source.replace(dest)


def open_source(path, info):
    from PIL import Image

    if isinstance(path, MemoryPreview):
        with path:
            image = Image.open(path, formats=["TGA"])
            if image.size != (info["width"], info["height"]):
                raise ValueError("Preview and base mip dimensions differ")
            image.load()
            return image
    if path.suffix == ".tga":
        # A solid RLE image from SaveTexture can occupy just 23 bytes. Pillow
        # probes a 26-byte optional footer; BytesIO clamps that seek to the start.
        source = io.BytesIO(path.read_bytes()) if path.stat().st_size < 26 else path
        return Image.open(source, formats=["TGA"])
    if path.suffix != ".dds":
        return Image.open(path, formats=["PNG"])
    if info["format"] in UINT_FORMATS:
        return uint_image(path, info)
    # The native comparison has validated dimensions, pitch, format and payload.
    mode = UNORM_PREVIEWS[info["format"]][1]
    size = info["width"], info["height"]
    with path.open("rb") as f:
        f.seek(148)
        data = f.read(size[0] * size[1] * len(mode))
    if mode == "RG":
        return Image.merge("RGBA", (Image.frombytes("L", size, data[::2]), Image.frombytes("L", size, data[1::2]),
                                    Image.new("L", size, 0), Image.new("L", size, 255)))
    return Image.frombuffer("RGBA", size, data, "raw", mode, 0, 1)


def encode_source(path, info, event, rid, thumb, image_format, shared_png):
    from PIL import Image

    with path if isinstance(path, Image.Image) else open_source(path, info) as im:
        if shared_png is not None:
            tmp = shared_png.with_name(f".tmp-{event}-{secrets.token_hex(4)}.png")
            try:
                im.save(tmp, format="PNG", compress_level=1)
                tmp.replace(shared_png)
            finally:
                tmp.unlink(missing_ok=True)
        return pack_picture(im, info, event, rid, thumb, image_format=image_format)


async def source_image(query, eid, rid, directory, index, info):
    return open_source(await export_source(query, eid, rid, directory, index, info, temporary=True), info)


def picture_key(eid, rid, info, thumb, image_format):
    from PIL import __version__ as pillow

    if thumb and max(info["width"], info["height"]) <= thumb:
        thumb = None
    key = [info.get("depthView", 1), pillow, eid, rid, info["format"], info["width"], info["height"],
           info.get("depth", 1), info.get("ms_samples", 1), thumb]
    if image_format != "png":
        key.append(image_format)
    if info.get("arraysize", 1) != 1 or info.get("mips", 1) != 1:
        key.extend([info.get("arraysize"), info.get("mips")])
    return key


def surface_key(eid, rid, info):
    # The proof is about the original display surface, independent of encoding.
    return picture_key(eid, rid, info, None, "png")


def warm_preview(cache, key, event, rid, info):
    return cache and (cache.contains("report_png", key)
                      or cache.contains("preview_origin", surface_key(event, rid, info)))


async def picture(query, eid, rid, directory, index, *, for_marking, thumb=None, cache=None, info=None, dds=None,
                  image_format="png", executor=None, archive=True):
    if info is None:
        info = await check_view(query, eid, rid)
    if for_marking and info.get("ms_samples", 1) > 1:
        raise ValueError("MSAA: select a resolved texture, or query pick_pixel/pixel_history with an explicit sample")
    if thumb and max(info["width"], info["height"]) <= thumb:
        thumb = None
    key = picture_key(eid, rid, info, thumb, image_format)
    pic = cache.get("report_png", key) if cache else None
    if archive or pic is None:
        path = await export_source(query, eid, rid, directory, index, info, temporary=not archive)
        if dds is not None and path.suffix == ".dds":
            dds[eid, rid] = path
    if pic is None:
        def _encode():
            with open_source(path, info) as image:
                return pack_picture(image, info, eid, rid, thumb, image_format=image_format)

        if executor is not None:
            loop = asyncio.get_running_loop()
            pic = await loop.run_in_executor(executor, _encode)
        else:
            pic = _encode()
        if cache:
            cache.put("report_png", key, pic)
    return pic


async def excerpt(query, eid, code, programs):
    if "reading" in code:
        return reading(eid, code, programs)
    if code.get("mode") == "disasm":
        return None
    args = dict(event_id=eid, stage=code["stage"], mode=code.get("mode", "code"),
                offset=code["first"] - 1, max_lines=code["last"] - code["first"] + 1)
    if "file_index" in code:
        args["file_index"] = code["file_index"]
    packet = unwrap(await query("get_shader_info", **args))
    # Legacy 'code' requests may resolve to assembly when no source exists.
    if packet.get("kind", args["mode"]) != "source":
        return None
    lines = packet["file" if args["mode"] == "source" else "code"]["lines"]
    if (packet["eid"] != eid or packet["stage"].lower() != code["stage"]
            or [row["line"] for row in lines] != list(range(code["first"], code["last"] + 1))):
        raise ValueError(f"EID {eid}: check stage and exact line range in get_shader_info")
    return dict(stage=code["stage"], kind=packet.get("kind", args["mode"]), sid=packet["shader"]["sid"],
                file=(packet.get("file") or {}).get("filename"),
                focus=code["focus"], lines=lines, why=code.get("why", ""))


def picture_sizes(nodes, selection):
    """One snapshot per event/resource at the largest requested resolution."""
    sizes = {}
    for node in nodes:
        for v in node.get("views", []):
            for event in (node["eid"], v.get("before")):
                if event is None:
                    continue
                key = f"{event}/{v['rid']}"
                size = v.get("thumb")
                if selection and (selection["eid"], selection["rid"]) == (event, v["rid"]):
                    size = None
                old = sizes.setdefault(key, size)
                sizes[key] = max(old, size) if old and size else None
    return sizes


def comparison_key(previous, eid, rid, info):
    from PIL import __version__ as pillow

    return [2, pillow, previous, eid, rid, info["format"], info["width"], info["height"], info.get("ms_samples", 1)]


def register_masks(record, masks):
    # A cached mask's ordinal belongs to this comparison, not to a previous report.
    slots = [masks.setdefault(url, len(masks)) for url in record["masks"]]
    planes = {ch: [slots[i] if i >= 0 else -1, count] for ch, (i, count) in record["planes"].items()}
    return dict(planes=planes, **{k: record[k] for k in ("basis", "transition") if k in record})


_SAFE_SLUG = re.compile(r"[^A-Za-z0-9_-]+")


def _merge_ranges(ranges):
    ordered = sorted((a, b) for a, b in ranges if a <= b)
    merged = []
    for a, b in ordered:
        if merged and a <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def _uses_unchanged(uses, prev_eid, eid, rid, row_evidence):
    for use in uses:
        ueid = use["eid"]
        if not prev_eid < ueid < eid:
            continue
        name = use["usage"].split(".")[-1]
        if name.endswith(("_Resource", "Barrier")):
            continue
        ev_row = row_evidence.get(ueid)
        if not ev_row or rid_may_be_written(ev_row, rid):
            return False
    return True


def _rid_unchanged_between(prev_eid, eid, rid, rows_sorted, row_eids, row_evidence, covered_ranges):
    """True only when timeline or contiguous action evidence proves rid was untouched in (prev_eid, eid)."""
    prev_bound = (row_evidence.get(prev_eid) or {}).get("bound") or {}
    if prev_bound.get("next_complete"):
        uses = [u for u in prev_bound.get("next_uses") or () if u.get("src") == rid]
        if _uses_unchanged(uses, prev_eid, eid, rid, row_evidence):
            return True
    cur_follow = (row_evidence.get(eid) or {}).get("follow") or ()
    branch = next((b for b in cur_follow if b.get("rid") == rid and b.get("usage_complete")), None)
    if branch and _uses_unchanged(branch.get("uses") or (), prev_eid, eid, rid, row_evidence):
        return True
    if any(a <= prev_eid and eid <= b for a, b in covered_ranges):
        lo = bisect_right(row_eids, prev_eid)
        hi = bisect_left(row_eids, eid)
        return all(not rid_may_be_written(row_evidence.get(r["eid"], r), rid) for r in rows_sorted[lo:hi])
    return False


async def _batch_texture_infos(query, rids):
    infos = {}
    ordered = list(dict.fromkeys(rids))
    if not ordered:
        return infos
    requests = [dict(resource_id=rid) for rid in ordered]
    async for args, item in read_many(query, "get_texture_info", requests):
        rid = args["resource_id"]
        info = unwrap(unwrap(item))
        if info["rid"] != rid:
            raise ValueError(f"Texture mismatch for {rid}")
        infos[rid] = info
    return infos


def texture_slots(row):
    """Only a complete packet can distinguish an empty slot from an unobserved one."""
    result = {}
    for stage, packet in row["bound"].get("stage_textures", {}).items():
        if (not packet.get("complete") or packet.get("errors")
                or (packet.get("eid"), packet.get("stage")) != (row["eid"], stage)):
            continue
        slots = {}
        for tex in packet["textures"]:
            prefix = {"srv": "t", "uav": "u"}.get(tex["usage"])
            if not prefix:
                continue
            space, slot, element = scope(tex)
            if (tex.get("stage", stage) != stage or not tex.get("rid")
                    or not all(type(i) is int and i >= 0 for i in (space, slot, element))):
                break
            key = f"{prefix}{slot}" + (f"[{element}]" if element else "") + (f" space{space}" if space else "")
            if key in slots:
                break
            slots[key] = dict(rid=tex["rid"], name=tex.get("resource_name") or "")
        else:
            result[stage] = slots
    return result


def constant_status(spec):
    nodes = spec["nodes"]
    return dict(constant_lanes=sum(r.get("value") is not None for n in nodes for r in n.get("registers", ())),
                automatic_lanes=sum(bool(r.get("auto")) for n in nodes for r in n.get("registers", ())),
                constant_gaps={n["eid"]: n["constantGaps"] for n in nodes if n.get("constantGaps")})


async def build(query, spec, output, selection, index, programs, details=(), traces=None, **options):
    with replay_folder(output.parent) as tmp, ExitStack() as stack:
        return await _build(query, spec, output, selection, index, programs, details, traces, tmp, stack, **options)


def _report_action(row):
    # Bare scan bindings can belong to the previous draw. Keep the action but
    # require a confirmed seek or an inspect receipt before reusing its pipeline.
    bound = row.get("bound")
    if bound and "stage_textures" not in bound and bound.get("replay_confirmed") is not True:
        return {k: v for k, v in row.items() if k != "bound"}
    return row


def _row_evidence(indexed, details):
    result = dict(indexed)
    for detail in details:
        eid = detail["eid"]
        base = indexed.get(eid)
        if base and (base["type"] != detail["type"] or base["name"] != detail["name"]):
            continue
        if detail.get("bound") or not result.get(eid, {}).get("bound"):
            result[eid] = detail
    return result


def _registers(node, row, programs, samples, checked):
    """Reuse the local merge only for this event, its bound shaders and the same automatic receipt."""
    eid = node["eid"]
    shaders = row["bound"].get("shaders")
    result = samples.get(str(eid))
    old = checked.get(eid)
    if old and old[0] == shaders and old[1] is result:
        return old[2]
    registers = merge_constants(row, programs, result, node.get("constants", []))
    checked[eid] = shaders, result, registers
    return registers


def _check_anchor(node, row, programs, samples, checked, selection, spec, *, local=False):
    """Check before automatic deltas. Do not add provisional views or reads to the recipe."""
    eid = node["eid"]
    if "constants" in node or str(eid) in samples:
        _registers(node, row, programs, samples, checked)
    selected = selection and selection["eid"] == eid
    if not (node.get("views") or node.get("code") or node.get("materials") or node.get("boundaries")
            or node.get("displayRid") or selected):
        return
    if local:
        stages = row["bound"]["stage_textures"]
        if any(not stages.get(s, {}).get("complete") or stages[s].get("errors") for s in row["bound"]["shaders"]):
            return  # Missing texture stages may still supply an input.
    pending = report_branches(row, node) if node.get("materials") or node.get("boundaries") else {}
    check_boundaries(node, pending)
    preview = dict(node, views=[dict(v) for v in node.get("views", ())])
    # Automatic collection follows active anchors, so the DSV is included even in frame mode.
    bind_views(preview, row, inspected=True, include_depth=True, flip_outputs=spec.get("flipOutputs"))
    if "displayRid" in node and not any(v["rid"] == node["displayRid"] and v.get("role") != "input"
                                       for v in preview.get("views", ())):
        raise ValueError(f"E{eid}: displayRid must name an output preview")
    check_materials(preview, row, programs, pending_sources=pending)
    if selected:
        _check_selection(preview, selection)


def _check_selection(node, selection):
    if not node or not any(v["rid"] == selection["rid"] and v.get("flipY", False) == selection["flipY"]
                           for v in node.get("views", ())):
        raise ValueError(f"E{selection['eid']}: include the marked view with matching EID, RID and flipY in the report")


def preflight(spec, programs, details, traces, constant_samples, selection, *, auto):
    """Use the same receipt and binding checks as the report, before loading editions or opening Fusion."""
    if not isinstance(constant_samples, dict):
        raise ValueError("Expected constantSamples keyed by event")
    checked = {}
    details = [_report_action(r) for r in details]
    local = merge_details([], details) if auto else _row_evidence({}, details)
    anchors = {n["eid"] for n in spec["nodes"]}
    if selection:
        if selection["eid"] not in anchors:
            _check_selection(None, selection)
        list(samples(selection, positive(selection["width"]), positive(selection["height"])))
    for i, node in enumerate(spec["nodes"]):
        eid = node["eid"]
        try:
            for link in node.get("links", ()):
                proof = link.get("proof")
                if proof is not None:
                    # An automatic observation can be produced later in this same report.
                    name = proof.get("trace") if isinstance(proof, dict) else None
                    if auto and any(name in auto_trace_names(end, link["rid"]) for end in anchors if end >= eid):
                        continue
                    proof_point(eid, link["rid"], proof, traces)
            row = local.get(eid)
            if not row or row["type"] not in WORK or not row.get("bound"):
                continue
            if not auto or empty_work(row["name"]):
                # Without automatic collection frame_events resolves the definitive views before any export.
                if node.get("constants") or str(eid) in constant_samples:
                    _registers(node, row, programs, constant_samples, checked)
            elif "stage_textures" in row["bound"]:
                _check_anchor(node, row, programs, constant_samples, checked, selection, spec, local=True)
        except ValueError as exc:
            raise ValueError(f"nodes[{i}] {exc}") from exc
    return checked


async def _build(query, spec, output, selection, index, programs, details, traces, scratch, stack, *,
                 cache=None, stream=False, image_format="png", include_mesh=False,
                 constant_samples=None, read_constants=False, checked_constants=None,
                 media_mode="full", cache_dir=None, source_options=None, phase=None, study=None, all_deltas=False,
                 series=None, operations=None, preview_eids=()):
    if media_mode not in ("full", "shared", "none"):
        raise ValueError(f"Unsupported media mode: {media_mode!r}")
    events = {n["eid"] for n in spec["nodes"]}
    events.update(v["before"] for n in spec["nodes"] for v in n.get("views", []) if "before" in v)
    comparisons = {(v["before"], n["eid"]) for n in spec["nodes"] for v in n.get("views", []) if v.get("isolate")}
    raw_ranges = []
    if spec["mode"] == "frame" or index is not None:
        rows = [_report_action(r) for r in index["actions"]] if index is not None else await actions(query, *FULL_FRAME)
        raw_ranges.append(tuple(index["event_scope"]) if index is not None else tuple(FULL_FRAME))
        if index and spec["mode"] == "region":
            low, high = index["event_scope"]
            if any(not low <= edge <= high for n in spec["nodes"] for edge in n.get("range", [])):
                raise ValueError("Region range extends beyond the scan index")
        events -= {r["eid"] for r in rows}
        if events:
            raise ValueError(f"Unknown EIDs: {sorted(events)}")
    else:
        local = {}
        for start, end in comparisons:
            local.update((r["eid"], r) for r in await actions(query, start, end))
            raw_ranges.append((start, end))
        for node in spec["nodes"] if spec["mode"] == "region" else ():
            start, end = node.get("range", [node["eid"]] * 2)
            raw_ranges.append((start, end))
            if start != end:
                local.update((r["eid"], r) for r in await actions(query, start, end))
        # Use the same per-EID cache entries and bounded batches as inspect.
        local.update((r["eid"], r) for r in await selected_actions(query, sorted(events - local.keys())))
        if events - local.keys():
            raise ValueError(f"Unknown EIDs: {sorted(events - local.keys())}")
        rows = list(local.values())
    for start, end in comparisons:
        if any(start < r["eid"] < end and r["type"] != "Marker" for r in rows):
            raise ValueError(f"E{end}: isolate needs the immediately preceding action; use before alone for an interval")
    if phase:
        phase("prepare")
    proposals = None
    masks, infos, dds, changes = {}, {}, {}, {}
    recent = {}
    hints, early, streamed = {}, {}, {}
    recent_previews, native_keys = {}, {}
    depth_targets = set()

    traces = {} if traces is None else dict(traces)
    covered_ranges = _merge_ranges(raw_ranges)

    # Mixed exports can arrive before the final view plan. Share a bounded
    # queue with ordinary previews, and adopt only exact picture-key matches.
    executor = None
    encode_tasks = deque()
    pictures, sources, duplicates = {}, {}, {}
    defer_images = False

    async def finish_image():
        key, task = encode_tasks.popleft()
        pic = await asyncio.wrap_future(task)
        if cache:
            cache.put("report_png", key, pic)
        if not defer_images:
            pictures[key] = pic

    async def schedule(path, info, event, rid, thumb, key, shared_png=None):
        nonlocal executor, defer_images
        pictures[key] = None
        if media_mode == "none" and cache and isinstance(path, Path) and path.suffix in (".png", ".tga"):
            # Only identical encoded source bytes prove reuse, not a matching DDS.
            fmt = path.suffix[1:].upper()
            blocks = cache.preview_identity(event, rid, fmt)
            if blocks:
                identity = fmt, blocks, tuple(picture_key(0, rid, info, thumb, image_format))
                origin = sources.setdefault(identity, key)
                if origin != key:
                    duplicates[key] = origin, event, fmt
                    return
        if executor is None:
            # The lazy connector advertises batch support only after the first live read.
            batching = "export_textures_v1" in getattr(getattr(query, "live", None), "features", ())
            workers = 1 if batching else min(4, os.cpu_count() or 2)
            executor = stack.enter_context(ThreadPoolExecutor(max_workers=workers))
            defer_images = batching and study is not None and cache is not None and cache.db is not None
        if len(encode_tasks) >= (2 if not isinstance(path, (Path, MemoryPreview)) else 8):
            await finish_image()
        task = executor.submit(encode_source, path, info, event, rid, thumb, image_format, shared_png)
        encode_tasks.append((key, task))

    def missing_picture_key(event, rid, info, thumb):
        key = tuple(picture_key(event, rid, info, thumb, image_format))
        if key not in pictures and not warm_preview(cache, key, event, rid, info):
            return key

    async def prefetch(eid, previous, rids, *, batch=True):
        """Resolve each pair once: cache, memory comparison, or deferred native read."""
        pending, needed = {}, []
        memory = None
        for rid in dict.fromkeys(rids):
            pair = f"{previous}/{rid}", f"{eid}/{rid}"
            if pair in changes or pair in native_keys:
                continue
            info = infos[rid]
            if rid in depth_targets:
                tag_depth(info)
            key = comparison_key(previous, eid, rid, info)
            channels = preview_channels(info) if eid in preview_eids else None
            preview_key = [*key, info.get("depthView")] if channels else None
            record = cache.get_masks(key, preview_key) if cache else None
            if record is not None:
                changes[pair] = register_masks(record, masks)
                continue
            if channels and memory is None:
                memory = await supports(query, "export_textures", "export_textures_memory_v1")
            if channels and memory:
                pending[rid] = pair, preview_key, channels
            else:
                native_keys[pair] = key
                if info.get("ms_samples", 1) <= 1:
                    needed.append(rid)

        async for rid, left, right in preview_pairs(query, previous, eid, pending, infos, recent_previews):
            info = infos[rid]
            pair, key, channels = pending[rid]
            a, b = open_source(left, info), open_source(right, info)
            record = preview_record(a, b, channels, encoded, stencil=info.get("depthView") == "DS")
            if cache:
                cache.put("preview_masks", key, record)
            changes[pair] = register_masks(record, masks)
            hint = hints.get(eid, {}).get(rid)
            for event, image in ((previous, a), (eid, b)):
                if hint and (event == eid or hint[0]) and (key := missing_picture_key(event, rid, info, hint[1])):
                    await schedule(image, info, event, rid, hint[1], key)
                else:
                    image.close()

        if not batch or not needed:
            return
        jobs = {}

        async def previews(event):
            if not await supports(query, "export_textures", "export_textures_tga_v1"):
                return []
            memory = await supports(query, "export_textures", "export_textures_memory_v1")
            files = []
            for rid, (pair, thumb, binding) in hints[eid].items():
                if event == previous and not (pair and rid in needed):
                    continue
                info = infos.get(rid) or binding
                if info and rid in depth_targets:
                    tag_depth(info)
                if (not info or (event, rid) in early or (event, rid) in streamed or _source_ext(info) == "dds"
                        or rid in needed and preview_code(info) or cached_preview(cache, event, rid)):
                    continue
                key = missing_picture_key(event, rid, info, thumb)
                if not key:
                    continue
                jobs[event, rid] = info, thumb, key
                files.append((rid, MemoryPreview(info) if memory else
                              scratch / f"preview-{event}-{secrets.token_hex(6)}.tga"))
            return files

        async def consume(event, rid, source):
            info, thumb, key = jobs[event, rid]
            if isinstance(source, MemoryPreview):
                streamed[event, rid] = key
            else:
                early[event, rid] = source
            await schedule(source, info, event, rid, thumb, key)

        saved = await prefetch_planes(query, scratch, previous, eid, needed, dds, recent,
                                      previews=previews if hints.get(eid) else None, on_stream=consume)
        for event, rid, path in saved:
            await consume(event, rid, path)

    async def compare(eid, rid, previous, info):
        pair = f"{previous}/{rid}", f"{eid}/{rid}"
        if pair not in changes and pair not in native_keys:
            await prefetch(eid, previous, [rid], batch=False)
        if pair not in changes:
            key = native_keys.pop(pair)
            pic = dict(eid=eid, rid=rid, width=info["width"], height=info["height"],
                       fmt=info["format"], ms=info.get("ms_samples", 1))
            code = preview_code(info) if media_mode != "full" else None
            items = change_masks(query, scratch, pic, previous, sources=dds, encode=encoded,
                                 keep_code=code, recent=recent)
            record = mask_record([item async for item in items])
            if cache:
                cache.put("change_masks", key, record)
            changes[pair] = register_masks(record, masks)
        return changes[pair]

    if constant_samples is None:
        constant_samples = {}
    if not isinstance(constant_samples, dict):
        raise ValueError("Expected constantSamples keyed by event")
    if checked_constants is None:
        checked_constants = {}
    details = [_report_action(r) for r in details]
    if source_options is not None:
        async def collect(active, anchors):
            if not study:
                for row in active:
                    _check_anchor(anchors[row["eid"]], row, programs, constant_samples, checked_constants, selection, spec)
            depth_targets.update(r["bound"]["depth"] for r in active if (r.get("bound") or {}).get("depth"))
            if (study or preview_eids) and media_mode == "none":
                hints.update(preview_hints(active))
            await supplement(query, active, anchors, traces, spec, programs, rows, covered_ranges,
                             selection, infos, masks, compare, prefetch=prefetch, study=study, all_deltas=all_deltas)

        details, proposals, stats = await complete_sources(
            query, cache, spec, rows, details, traces, supplement=collect, **source_options)
        spec["sourceCompletion"] = stats
    rows_sorted = sorted(rows, key=lambda r: r["eid"])
    row_eids = [r["eid"] for r in rows_sorted]
    row_by_eid = {r["eid"]: r for r in rows_sorted}
    row_evidence = _row_evidence(row_by_eid, details)
    if spec["mode"] != "mark":
        frame_events(spec, rows, details, traces, proposals=proposals)
        for node in spec["nodes"]:
            row = row_evidence[node["eid"]]
            check_materials(node, row, programs)
            if row["type"] not in WORK or not row.get("bound"):
                if node.get("constants"):
                    raise ValueError(f"E{node['eid']}: constant samples need this event's shader bindings")
            elif node.get("constants") or str(node["eid"]) in constant_samples:
                _registers(node, row, programs, constant_samples, checked_constants)
        if not study:
            attach_programs(spec, programs)
    if selection:
        _check_selection(next((n for n in spec["nodes"] if n["eid"] == selection["eid"]), None), selection)
    if phase:
        phase("evidence")

    if media_mode == "full":
        media = output.with_suffix(".media")
    elif media_mode == "shared":
        scope_hash = hashlib.sha256(
            json.dumps(spec["capture"], sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()[:12]
        media = (cache_dir or output.parent) / ".rdc-media" / scope_hash
        if getattr(cache, "generation", None):
            media /= str(cache.generation)
    else:
        media = scratch

    def ensure_media():
        media.mkdir(parents=True, exist_ok=True)
        return media

    all_rids = [v["rid"] for n in spec["nodes"] for v in n.get("views", [])]
    infos.update(await _batch_texture_infos(query, [r for r in all_rids if r not in infos]))
    depth_targets.update(b["depth"] for n in spec["nodes"] for op in n.get("ops", ())
                         if (b := op.get("bound")) and b.get("depth"))
    for rid in depth_targets.intersection(infos):
        tag_depth(infos[rid])
    selected = None
    if selection:
        info = infos[selection["rid"]]
        list(samples(selection, info["width"], info["height"]))
        if info.get("ms_samples", 1) > 1:
            raise ValueError("Selection needs a resolved texture")
        selected = {k: v for k, v in selection.items() if k != "question"}

    # A tiny or compressed input can still be replaced between the selected draws.
    written_rids = set()
    for n in spec["nodes"]:
        written_rids.update(n.get("writes", ()))
        for op in n.get("ops") or ():
            b = op.get("bound") or {}
            written_rids.update(b.get("rt") or ())
            written_rids.update(b.get("uav") or ())
            if b.get("depth"):
                written_rids.add(b["depth"])
        for v in n.get("views", ()):
            if v.get("role", "output") != "input" or "before" in v or v.get("isolate"):
                written_rids.add(v["rid"])
    if selection:
        written_rids.add(selection["rid"])

    # Compute target resolution per canonical key, reusing provably unchanged MRT/depth snapshots.
    sizes = {}
    planned = []
    seen_keys = set()
    snapshots = {}

    def _register(key, event, rid, size):
        if selection and (selection["eid"], selection["rid"]) == (event, rid):
            size = None
        if key not in sizes:
            sizes[key] = size
        else:
            old = sizes[key]
            sizes[key] = max(old, size) if old and size else None
        if key not in seen_keys:
            seen_keys.add(key)
            planned.append((int(key.split("/", 1)[0]), rid, key))

    for n in spec["nodes"]:
        eid = n["eid"]
        ev_row = row_evidence.get(eid)
        ev_bound = (ev_row or {}).get("bound") or {}
        for v in n.get("views", ()):
            rid = v["rid"]
            size = v.get("thumb")
            if "before" in v:
                prev_ev = v["before"]
                pkey = f"{prev_ev}/{rid}"
                v["previous"] = pkey
                _register(pkey, prev_ev, rid, size)
                snaps = snapshots.setdefault(rid, [])
                if prev_ev not in snaps:
                    snaps.append(prev_ev)
            can_reuse = (
                "before" not in v
                and not v.get("isolate")
                and not (selection and (selection["eid"], selection["rid"]) == (eid, rid))
                and (
                    (v.get("slot") is not None and (
                        v.get("unwritten") or mrt_unwritten_reason(ev_row, v["slot"], rid) is not None))
                    or (v.get("role") == "input" and rid == ev_bound.get("depth")
                        and not rid_may_be_written(ev_row, rid))
                )
            )
            reused_eid = None
            if can_reuse and rid in snapshots:
                for cand in reversed(snapshots[rid]):
                    if cand < eid and _rid_unchanged_between(
                            cand, eid, rid, rows_sorted, row_eids, row_evidence, covered_ranges):
                        reused_eid = cand
                        break
            if reused_eid is not None:
                key = f"{reused_eid}/{rid}"
                v["key"] = key
                v["reusedFrom"] = reused_eid
                _register(key, reused_eid, rid, size)
            else:
                key = f"{eid}/{rid}"
                v["key"] = key
                _register(key, eid, rid, size)
                snaps = snapshots.setdefault(rid, [])
                if eid not in snaps:
                    snaps.append(eid)

    async def compare_views(node, *, early=False):
        groups = {}
        for v in node.get("views", ()):
            if not v.get("isolate") or (v["previous"], v["key"]) in changes:
                continue
            if early and not (all_deltas or preview_code(infos[v["rid"]]) or
                              media_mode == "none" and _source_ext(infos[v["rid"]]) == "png"):
                continue
            groups.setdefault(v["before"], []).append(v)
        for previous, views in groups.items():
            if len(views) > 1 or hints.get(node["eid"]):
                await prefetch(node["eid"], previous, [v["rid"] for v in views])
            for v in views:
                try:
                    await compare(node["eid"], v["rid"], previous, infos[v["rid"]])
                except UnsupportedComparison:
                    changes[v["previous"], v["key"]] = None

    # Compare eligible surfaces before scheduling images to share their native bytes.
    if media_mode != "full":
        # Explicit comparisons also have a complete image plan at this point.
        hints.clear()
        if media_mode == "none":
            for n in spec["nodes"]:
                hints[n["eid"]] = {
                    v["rid"]: (bool(v.get("isolate")), sizes[v["key"]], None)
                    for v in n.get("views", ()) if v["key"] == f"{n['eid']}/{v['rid']}"
                }
        for n in spec["nodes"]:
            await compare_views(n, early=True)

    # Sort by EID ascending so RenderDoc replays forward instead of jumping backward.
    aliases = {}
    if all_deltas and media_mode == "none":
        def warm(event, rid):
            key = picture_key(event, rid, infos[rid], sizes[f"{event}/{rid}"], image_format)
            return warm_preview(cache, key, event, rid, infos[rid])

        aliases = await same_inputs(query, spec, sizes, written_rids, cache, warm=warm)
        # A complete native comparison with no changed bits proves two identical
        # previews even for formats that cannot be converted directly from DDS.
        if not selection:
            for (before, after), change in changes.items():
                if (change and not change.get("basis") and before in sizes and after in sizes and sizes[before] == sizes[after]
                        and change["planes"] and not any(n for _, n in change["planes"].values())):
                    aliases[after] = aliases.get(before, before)
        planned = [item for item in planned if item[2] not in aliases]
    # Preserve the budget for proving shared input versions before optional constant reads.
    if read_constants and programs:
        anchors = (row_evidence[n["eid"]] for n in spec["nodes"])
        pending = [r for r in anchors if r.get("bound") and r["type"] in ("Draw", "Dispatch")
                   and str(r["eid"]) not in constant_samples]
        if pending:
            with cache.remaining_budget(spec["sourceCompletion"]["query_budget"]):
                constant_samples.update(await collect_constants(query, pending, programs))
    if spec["mode"] in ("region", "frame"):
        for node in spec["nodes"]:
            row = row_evidence[node["eid"]]
            if row["type"] not in WORK or not row.get("bound"):
                continue
            result = constant_samples.get(str(node["eid"]))
            node["registers"] = _registers(node, row, programs, constant_samples, checked_constants)
            node.pop("constants", None)
            if result is not None:
                node["constantGaps"] = result["gaps"]
            if not study and row["type"] == "Draw":
                node["textureSlots"] = texture_slots(row)
    if study or series is not None:
        summaries = series_notes(rows_sorted, row_evidence, spec["nodes"])
        if study:
            study.writing(spec["nodes"], row_evidence, programs, summaries)
        else:
            series.update(summaries)
    planned.sort(key=lambda item: item[0])

    images = {}
    mesh_eids = set()
    if include_mesh and spec["mode"] in ("frame", "region"):
        for n in spec["nodes"]:
            row = row_by_eid.get(n["eid"])
            if row and row.get("type") == "Draw" and not empty_work(row.get("name", "")):
                out_view = next((v for v in n.get("views", ()) if v.get("role", "output") != "input"), None)
                if out_view is not None:
                    mesh_eids.add(n["eid"])

    mesh_by_eid = {}
    requested = {}
    by_eid_plan = {}
    for idx, (event, rid, key) in enumerate(planned, 1):
        by_eid_plan.setdefault(event, []).append((idx, rid, key))
    all_export_eids = sorted(set(by_eid_plan) | mesh_eids)
    for event in all_export_eids:
        files, previews = [], []
        streams = {}
        for idx, rid, key in by_eid_plan.get(event, ()):
            info = infos[rid]
            if spec["mode"] == "mark" and info.get("ms_samples", 1) > 1:
                raise ValueError("MSAA: select a resolved texture, or query pick_pixel/pixel_history with an explicit sample")
            thumb = sizes[key]
            if thumb and max(info["width"], info["height"]) <= thumb:
                thumb = None
            ckey = tuple(picture_key(event, rid, info, thumb, image_format))
            # Binding hints may lack mip/array counts. At the very same event, a
            # matching base view and resolution already have the correct encoding.
            prior = streamed.get((event, rid))
            if prior and prior != ckey and prior[:10] == ckey[:10]:
                duplicates[ckey] = prior, event, "stream"
                requested[key] = ckey
                continue
            if ckey in pictures:
                requested[key] = ckey
                continue
            cached_pic = cache.get("report_png", ckey) if cache else None
            origin = None
            if (cache and cached_pic is None and media_mode != "full"
                    and not (selection and selection["rid"] == rid)):
                # A subset can omit the event that supplied a proven display match.
                # Never substitute it for a native plane, pixel history or binding.
                origin = cache.get("preview_origin", surface_key(event, rid, info))
                if origin:
                    source = f"{origin}/{rid}"
                    src = images.get(source) if sizes.get(source) == sizes[key] else None
                    if src is None:
                        src = cache.get("report_png", picture_key(origin, rid, info, thumb, image_format))
                    if src is not None:
                        cached_pic = dict(src, eid=event, sourceEid=origin)
            shared_png = None
            path = dds.get((event, rid))
            if cached_pic is None and _source_ext(info) == "png":
                # A later view may require a different size. Reuse the source, not the thumbnail.
                path = early.get((event, rid), path)
            if media_mode == "full":
                path = _source_path(ensure_media(), idx, event, info)
                files.append((rid, path))
            elif media_mode == "shared":
                slug = _SAFE_SLUG.sub("_", rid).strip("_") or "res"
                shared_path = media / f"eid{event}-{slug}.{_source_ext(info)}"
                if shared_path.is_file():
                    path = shared_path
                elif cached_pic is None:
                    ensure_media()
                    shared_png = shared_path
            if cached_pic is None and path is None:
                path = cached_surface(cache, event, rid, info, scratch, idx, origin=origin)
                if path is None:
                    path = shared_png or _source_path(media, idx, event, info)
                    if media_mode == "none":
                        path = await temporary_preview(query, event, rid, path, info)
                    files.append((rid, path))
                    shared_png = None
                    if isinstance(path, MemoryPreview):
                        streams[rid] = thumb, ckey
                        requested[key] = ckey
                        continue
            previews.append((rid, key, ckey, cached_pic, path, thumb, shared_png))

        async def consume(event, rid, stream):
            thumb, ckey = streams[rid]
            await schedule(stream, infos[rid], event, rid, thumb, ckey)

        await export_previews(query, event, files, shared=media_mode == "shared", on_stream=consume)
        for rid, key, ckey, cached_pic, path, thumb, shared_png in previews:
            if path is not None and path.suffix == ".dds":
                dds[event, rid] = path
            if cached_pic is not None:
                images[key] = cached_pic
            else:
                await schedule(path, infos[rid], event, rid, thumb, ckey, shared_png)
                requested[key] = ckey
        if event in mesh_eids:
            node_for_mesh = next(n for n in spec["nodes"] if n["eid"] == event)
            out_view = next(v for v in node_for_mesh["views"] if v.get("role", "output") != "input")
            inf = infos[out_view["rid"]]
            proj = await export_projection(query, event, (inf["width"], inf["height"]),
                                           cache=cache, work_dir=media)
            if proj is not None:
                mesh_by_eid[event] = proj

    while encode_tasks:
        await finish_image()

    for key, ckey in requested.items():
        if ckey in duplicates:
            origin, event, fmt = duplicates[ckey]
        else:
            origin = ckey
        if pictures[origin] is None:
            pictures[origin] = cache._read("report_png", origin)
        pic = pictures[origin]
        if origin != ckey:
            pic = dict(pic, eid=event)
            if cache:
                cache.put("report_png", ckey, pic)
                cache.hits["identical_" + fmt.lower()] += 1
        images[key] = pic

    for key, origin in aliases.items():
        while origin in aliases:
            origin = aliases[origin]
        src = images[origin]
        eid, rid = key.split("/", 1)
        source_eid = src.get("sourceEid", src["eid"])
        images[key] = dict(src, eid=int(eid), sourceEid=source_eid)
        if cache:
            cache.put("preview_origin", surface_key(int(eid), rid, infos[rid]), source_eid)

    for node in spec["nodes"]:
        eid = node["eid"]
        if eid in mesh_by_eid:
            node["mesh"] = mesh_by_eid[eid]
        else:
            node.pop("mesh", None)
        await compare_views(node)
        for view in node.get("views", []):
            if view.get("isolate"):
                pair = (view["previous"], view["key"])
                if changes[pair] is None:
                    view["comparisonNote"] = tr("This format or subresource only supports before-and-after views, not channel isolation.",
                                                "此格式或子资源无法逐通道隔离，仅提供前后对比。")
                else:
                    view["change"] = changes[pair]
        excerpts = [await excerpt(query, eid, c, programs) for c in node.get("code", [])]
        node["code"] = [c for c in excerpts if c is not None]
    if spec["mode"] in ("region", "frame"):
        assess(spec, row_evidence, traces, programs)
        if operations:
            confirm_operations(operations, spec, row_evidence, programs)
    spec.update(images=images, selection=selected, masks=list(masks))
    if phase:
        phase("media")
    if not study:
        if spec["mode"] in ("region", "frame"):
            prepare_focus(spec)
        return report_parts(spec) if stream else render(spec)


async def first_look(query, rows, stamp, directory, cache, flip_y):
    nodes = [first_look_node(r, flip_y) for r in sorted(rows, key=lambda r: r["eid"])]
    rids = dict.fromkeys(v["rid"] for n in nodes for v in n["views"])
    infos, images, errors = {}, {}, {}
    requests = [dict(resource_id=rid) for rid in rids]
    async for args, item in read_many(query, "get_texture_info", requests):
        rid = args["resource_id"]
        try:
            info = unwrap(unwrap(item))
            if info["rid"] != rid:
                raise FusionError(f"Texture mismatch for {rid}")
            infos[rid] = info
        except SessionFailure:
            raise
        except FusionError as exc:
            infos[rid] = str(exc)[:200]
    with replay_folder(directory, prefix=".rdc-first-") as tmp:
        for i, node in enumerate(nodes, 1):
            if not node["views"]:
                continue
            view = node["views"][0]
            eid, rid = node["eid"], view["rid"]
            info = infos[rid]
            label = view["label"].removesuffix(tr(" · Cumulative result", " · 累计结果"))
            try:
                if isinstance(info, str):
                    reason = tr(f"Texture info unavailable for {label}. See the bindings for this call.", f"未取得{label}的纹理信息，可查看本次绑定。")
                    raise FusionError(info)
                if any(info.get(k, 1) != 1 for k in ("depth", "arraysize", "ms_samples")):
                    reason = tr(f"{label} needs a layer or sample selection. Only bindings are shown here.", f"{label}需要指定图层或采样位置，速览只显示绑定。")
                    raise FusionError(reason)
                reason = tr(f"Could not export {label}. See the bindings for this call.", f"{label}未能导出图像，可查看本次绑定。")
                if rid == (node["ops"][0].get("bound") or {}).get("depth"):
                    info = dict(info)
                    tag_depth(info)
                key = f"{eid}/{rid}"
                images[key] = await picture(query, eid, rid, Path(tmp), i, for_marking=False,
                                            info=info, cache=cache, image_format="webp", archive=False)
                view["key"] = key
            except SessionFailure:
                raise
            except FusionError as exc:
                node["views"].clear()
                node["note"] = reason
                errors[eid] = dict(rid=rid, error=str(exc)[:200])
    return dict(mode="region", firstLook=True, capture=stamp, nodes=nodes, images=images, preview_errors=errors,
                title=tr(f"{stamp['name']} · Selected draws", f"{stamp['name']} · 关键绘制速览"),
                summary=tr("Each image includes earlier draws. Select “View bindings” to inspect input and output slots.",
                           "主图显示每次调用后的累计结果，包含此前绘制的内容。选择「查看绑定」可展开输入和输出槽位。"))


async def inspect(args, path, stamp, *, preview_dir=None):
    eids = sorted({positive(e) for e in args.eids})
    diagnosis = getattr(args, "diagnose", False)
    if diagnosis and len(eids) != 1:
        raise ValueError("--diagnose needs exactly one Draw EID")
    previous = matching(args.reuse, stamp)["actions"] if args.reuse else []
    previous = [r for r in previous if not args.cache.skipped_binding(r)]
    tracing = args.follow is not None or args.upstream
    if preview_dir is not None and (tracing or diagnosis):
        raise ValueError("Use inspect -o file.json for --follow, --upstream or --diagnose")
    limit = getattr(args, "max_queries", None)
    if not args.upstream and (args.trace or args.copy_source or args.hops is not None
                              or args.max_events is not None or limit is not None):
        raise ValueError("Use --upstream for trace-guided discovery and its limits")
    root_issues = {}
    if args.upstream:
        args.cache.query_limit = 256 if limit is None else positive(limit)
    traces = trace_files(args.trace, stamp)
    async with connect(path, args.window_id, cache=args.cache) as query:
        if args.index:
            index = matching(args.index, stamp)
        else:
            index = {"actions": await selected_actions(query, eids, root_issues if args.upstream else None)}
        rows = selected_rows(index, [e for e in eids if e not in root_issues], previous)
        await inspect_bindings(query, [r for r in rows if needs_detail(r, tracing)], all_stages=tracing)
        result = dict(actions=rows)
        if diagnosis and rows:
            rows[0]["diagnosis"] = await diagnose(query, rows[0])
        if tracing:
            known = index["actions"] + previous + rows
            root_issues.update({r["eid"]: r["error"] for r in rows if "error" in r})
            active = [r for r in rows if r.get("bound")]
            result["discovery"] = await follow(query, active, set(args.follow or []), known,
                                               incomplete_roots=bool(root_issues))
            if args.upstream:
                extra, discovery = await walk(query, active, known, traces,
                    hops=2 if args.hops is None else args.hops,
                    budget=12 if args.max_events is None else args.max_events,
                    copy_sources=args.copy_source)
                discovery["stops"].extend(dict(eid=e, rid=None, reason=reason) for e, reason in root_issues.items())
                discovery["query_budget"] = args.cache.work()
                rows.extend(extra)
                result["discovery"]["walk"] = discovery
            result["discovery"]["usage_queries"] = (args.cache.fresh["find_draws_by_resource"]
                                                    + args.cache.fresh["inspect_texture_usage"])
        fresh = args.cache.fresh["get_bindings"]
        result.update(binding_queries=fresh, reused=len(rows)-fresh-args.cache.skipped["get_bindings"])
        if preview_dir is not None:
            page = await first_look(query, rows, stamp, preview_dir, args.cache, getattr(args, "flip_y", False))
            if any(n["eid"] == args.eids[0] and n["views"] for n in page["nodes"]):
                page["start"] = args.eids[0]
            return result, page
    return result


def brief(rows):
    groups = {}
    incomplete = errors = 0
    for row in rows:
        b = row.get("bound")
        if "error" in row or not b:
            errors += 1
            continue
        partial = b.get("truncated", False) or any(
            not p["complete"] or p.get("errors") for p in b.get("stage_textures", {}).values())
        incomplete += int(partial)
        marker = b.get("marker") or row.get("marker", "")
        outputs = (tuple(sorted(b.get("rt_slots", {}).items())), tuple(b["rt"]), b["depth"], tuple(b["uav"]))
        key = (marker, tuple(sorted(b["shaders"].items())), outputs)
        group = groups.setdefault(key, dict(eid=row["eid"], count=0, marker=marker, shaders=b["shaders"],
                                           rt=b["rt"], depth=b["depth"], uav=b["uav"], truncated=False))
        group["count"] += 1
        group["truncated"] |= partial
    return dict(groups=list(groups.values())[:8], total=len(groups), omitted=max(0, len(groups)-8),
                incomplete=incomplete, errors=errors)


def binding_status(rows):
    return dict(binding_errors=sum("error" in r for r in rows),
                truncated_eids=[r["eid"] for r in rows if r.get("bound", {}).get("truncated")])


def combine_studies(studies, generation):
    """Join independent selections in memory. Each reading worklist stays with its original files."""
    first = studies[0][1]
    if len(studies) == 1:
        return first
    joined = dict(schema="rdc-study/1", index=first["index"], flipOutputs=first["flipOutputs"],
                  actions=[], comparisons={}, constantSamples={}, pixels={}, readingPlan={"required": []})
    seen, epochs = set(), set()
    for path, data in studies:
        if (data.get("schema") != joined["schema"] or data["index"] != joined["index"]
                or data["flipOutputs"] != joined["flipOutputs"] or data.get("replayGeneration") != generation):
            raise ValueError(f"{path.name}: studies need the same action index, orientation and replay generation")
        ids = {r["eid"] for r in data["actions"]}
        if len(ids) != len(data["actions"]) or ids & seen:
            raise ValueError(f"{path.name}: overlapping study events {sorted(ids & seen)}; supply only new EIDs")
        seen.update(ids)
        joined["actions"].extend(data["actions"])
        if any(s["eid"] not in ids for s in data["shaders"]):
            raise ValueError(f"{path.name}: shader outside study selection")
        for field in ("comparisons", "constantSamples"):
            records = data.get(field, {})
            if not isinstance(records, dict) or records.keys() - {str(e) for e in ids}:
                raise ValueError(f"{path.name}: invalid study {field}")
            joined[field].update(records)
        joined["readingPlan"]["required"].extend(data.get("readingPlan", {}).get("required", ()))
        for name, trace in data["pixels"].items():
            if trace.get("replay_epoch"):
                epochs.add(trace["replay_epoch"])
                if len(epochs) > 1:
                    raise ValueError("Pixel histories from different replay epochs cannot be combined")
            # The same RT can have different end events. Keep both timelines and proof names.
            if name in joined["pixels"] and name in (f"Pixel {trace['selection']['rid']}", f"像素 {trace['selection']['rid']}"):
                name = f"{name} · E{trace['selection']['eid']}"
            if name in joined["pixels"]:
                raise ValueError(f"Duplicate pixel trace name: {name}")
            joined["pixels"][name] = trace
    joined["actions"].sort(key=lambda r: r["eid"])
    return joined


def diff_basis(spec):
    return Counter(v["change"].get("basis", "native")
                   for n in spec["nodes"] for v in n.get("views", ()) if v.get("change"))


async def prepare_study(args, path, out, stamp, phase):
    targets = matching(args.points, stamp)["traces"] if args.points else None
    if args.points and (not isinstance(targets, dict) or not targets):
        raise ValueError("--points needs a nonempty traces map")
    probe_eids = set() if getattr(args, "changes_only", False) else None
    async with connect(path, args.window_id, cache=args.cache) as query:
        if args.index:
            index = matching(args.index, stamp)
            if index.get("schema") == "rdc-study/1":
                index = index["index"]
            if not index.get("event_scope"):
                raise ValueError("Study needs a scan index, not individual events")
        else:
            index = dict(event_scope=FULL_FRAME, actions=await actions(query, *FULL_FRAME))
        # Use the replay cache for binding freshness, not the locator's sparse candidate packets.
        index = dict(event_scope=index["event_scope"], actions=[
            {k: v for k, v in row.items() if k in ("eid", "name", "type", "marker")} for row in index["actions"]])
        rows = study_rows(index, args.eids)
        if getattr(args, "probe_eids", None):
            probe_eids = {r["eid"] for r in study_rows(index, args.probe_eids)}
            extra = probe_eids.difference(r["eid"] for r in rows)
            if extra:
                raise ValueError(f"--probe-eids must be in --eids: {sorted(extra)}")
        study = Study(out, stamp, targets, phase, flip_y=args.flip_y, probe_eids=probe_eids)
        await inspect_bindings(query, rows, all_stages=True)
        for row in rows:
            b = row.get("bound")
            if not b:
                raise FusionError(f"E{row['eid']}: {row.get('error') or 'missing bindings'}")
            if row["type"] == "Draw" and any(needs_state(b, k) for k in ("depth", "stencil")):
                row["diagnosis"] = await diagnose(query, row)
        write_text(out.with_suffix(".bindings.txt"), inventory(rows))
        # Supply only verified event identities. An unfinished draft cannot pass validate().
        draft = dict(capture=stamp, mode="region", title="", summary="", flipOutputs=args.flip_y,
                     nodes=[dict(eid=r["eid"], chapter="", title="", story=["", "", ""], note="") for r in rows])
        write_text(out.with_suffix(".draft.json"), json.dumps(draft, ensure_ascii=False, indent=2))
        phase("bindings")
    data = dict(schema="rdc-study/1", capture=stamp, actions=rows, index=index, flipOutputs=args.flip_y,
                replayGeneration=args.cache.generation, diffMode=getattr(args, "diff", "preview"),
                comparisons=study.views, pixels=study.receipts, descriptors=study.descriptors, shaders=[])
    batch = nullcontext()
    if (args.ruri or args.targets or os.environ.get("RURI_SHADER_DECOMPILER") or getattr(args, "metadata", None)
            or getattr(args, "key_shaders", None) or getattr(args, "readable", None) in ("key", "full")):
        available = [f"{r['eid']}:{s}" for r in rows for s, sid in r["bound"]["shaders"].items()
                     if sid and s in STAGES]
        if args.targets and set(args.targets) - set(available):
            raise ValueError(f"Unbound study targets: {sorted(set(args.targets) - set(available))}")
        args.targets = args.targets or available
        if args.targets:
            batch = shader_batch(args, path, out.with_suffix(".media"),
                                 bound={r["eid"]: r["bound"]["shaders"] for r in rows})
    async with batch as raw:
        programs = {}
        if raw:
            programs = programs_from(out, raw)
            share_programs(programs, rows)
            write_text(out.with_suffix(".hlsl.txt"), shader_digest(programs))
        phase("shaders")
        spec = dict(capture=stamp, mode="region", flipOutputs=args.flip_y, nodes=[dict(eid=r["eid"]) for r in rows])
        async with connect(path, args.window_id, cache=args.cache) as query:
            await build(query, spec, out, None, index, programs, rows, cache=args.cache, image_format="webp",
                        media_mode="none", study=study, all_deltas=True, phase=phase,
                        preview_eids={r["eid"] for r in rows} if data["diffMode"] == "preview" else (),
                        include_mesh=not getattr(args, "no_mesh", True),
                        constant_samples=data.setdefault("constantSamples", {}),
                        read_constants=not getattr(args, "no_constants", False),
                        source_options=dict(auto_io=True, hops=1, max_events=12, max_queries=positive(args.max_queries)))
        sheet(spec, out.with_suffix(".sheet.png"))
        phase("sheet")
    if raw:
        data.update(raw)
        if "readingPlan" in raw:
            phase("reading_wait")
    status = dict(events=len(rows), images=len(spec["images"]), shaders=len(data["shaders"]), diff_basis=diff_basis(spec),
                  points=sum(len(t["samples"]) for t in data["pixels"].values()),
                  shared_inputs=sum("sourceEid" in i for i in spec["images"].values()),
                  query_budget=spec["sourceCompletion"]["query_budget"], quality=spec["quality"])
    status.update(constant_status(spec))
    return data, status


async def run(args):
    with report_language(getattr(args, "lang", current.get())):
        await _run(args)


async def _run(args):
    started = time.perf_counter()
    path, out = args.capture.resolve(strict=True), args.output.absolute()
    report = args.command in ("mark", "report")
    quick = args.command in ("scan", "inspect") and out.suffix.lower() == ".html"
    if path.suffix.lower() != ".rdc" or out.suffix.lower() != (".html" if report or quick else ".json"):
        raise ValueError("Expected .rdc input, .html for mark/report, .json for data, or .html for scan/inspect previews")
    if quick and args.command == "scan" and args.bindings:
        raise ValueError("Overview HTML never reads bindings. Use inspect or scan --bindings -o file.json")
    if getattr(args, "locate", False) and (quick or args.bindings or out.with_suffix(".txt").exists()):
        raise ValueError("Use --locate alone with fresh .json and .txt output names")
    if args.command == "inspect" and getattr(args, "flip_y", False) and not quick:
        raise ValueError("inspect --flip-y requires an HTML output")
    if args.command == "study":
        positive(args.max_queries)
        suffixes = (".bindings.txt", ".draft.json", ".hlsl.txt", ".deltas.txt", ".regions.png",
                    ".pixels.txt", ".writing.txt", ".sheet.png")
        if any(out.with_suffix(s).exists() for s in suffixes):
            raise FileExistsError("Study evidence already exists; choose a fresh output name")
    if getattr(args, "study", None) and out.with_suffix(".recipe.json").exists():
        raise FileExistsError("Choose a fresh report name; the expanded recipe already exists")
    needs_per_report_media = (
        args.command in ("mark", "shaders", "study")
        or (args.command == "report" and getattr(args, "media", "full") == "full")
    )
    if (out.exists() or (needs_per_report_media and out.with_suffix(".media").exists())
            or (quick and out.with_suffix(".json").exists())):
        raise FileExistsError("Choose a new output name; existing output or media is never replaced")
    stamp = identity(path)
    overview_only = args.command == "scan" and not args.bindings and not getattr(args, "locate", False)
    directory = None if args.no_cache or overview_only else (args.cache_dir or out.parent)
    args.cache = ReplayCache(directory, path, stamp)
    try:
        try:
            await generate(copy(args), path, out, stamp, report, quick, started)
        except Exception as exc:
            error = exc
            while isinstance(error, BaseExceptionGroup) and len(error.exceptions) == 1:
                error = error.exceptions[0]
            if not isinstance(error, RestartAnalysis):
                raise
            state = args.cache.recovery
            if identity(path) != stamp:
                raise SessionFailure("Capture modified; stopping recovery", "CAPTURE_CHANGED") from exc
            args.cache.restart()
            if state.exported:
                raise SessionFailure("Replay changed after export started. To avoid a duplicate export, retry with a new output name.",
                                     "CAPTURE_CHANGED") from exc
            if any(getattr(args, key, None) for key in ("study", "details", "trace", "shaders")):
                raise SessionFailure("Replay changed. Collect fresh study, draw, pixel or shader evidence before retrying.",
                                     "CAPTURE_CHANGED") from exc
            # These sidecars were published early for the reader. Preserve them
            # apart from the result; never move pre-existing or redirected files.
            if state.produced:
                parent = out.parent.resolve(strict=True)
                archive = parent / (".rdc-interrupted-" + secrets.token_hex(8))
                archive.mkdir()
                for item in state.produced:
                    if item.is_symlink() or item.resolve(strict=True) != parent / item.name:
                        raise ValueError(f"Refusing to move a redirected output: {item}")
                    item.rename(archive / item.name)
                state.produced.clear()
                state.attempt["interrupted_files"] = str(archive)
            retry = copy(args)
            retry.index = retry.reuse = None
            await generate(retry, path, out, stamp, report, quick, started)
    finally:
        args.cache.close()


async def generate(args, path, out, stamp, report, quick, started):
    phases, last = {}, started

    def phase(name):
        nonlocal last
        if args.command == "study":
            suffix = {"bindings": ".bindings.txt", "shaders": ".hlsl.txt",
                      "differences": ".deltas.txt", "pixels": ".pixels.txt", "writing": ".writing.txt"}.get(name)
            if suffix and (name != "shaders" or args.targets):
                args.cache.recovery.produced.append(out.with_suffix(suffix))
                if getattr(args, "progress", False):
                    print(f"Ready: {out.with_suffix(suffix)}", file=sys.stderr, flush=True)
            if name == "bindings":
                args.cache.recovery.produced.append(out.with_suffix(".draft.json"))
            if name == "differences" and out.with_suffix(".regions.png").is_file():
                args.cache.recovery.produced.append(out.with_suffix(".regions.png"))
        now = time.perf_counter()
        phases[name] = round((now - last) * 1000)
        last = now

    selection = matching(args.selection, stamp) if getattr(args, "selection", None) else None
    index = None
    details = []
    programs = {}
    traces = {}
    source_options = None
    preview_eids = set()
    prepared = getattr(args, "study", None)
    if isinstance(prepared, Path):
        prepared = [prepared]
    constant_samples = {}
    checked_constants = {}
    if args.command == "report":
        spec = matching(args.recipe, stamp)
        if "includeStudy" in spec and not prepared:
            raise ValueError("includeStudy requires --study")
        if getattr(args, "reading_dir", None) and not (prepared or args.shaders):
            raise ValueError("--reading-dir needs an explicit --study or --shaders receipt")
        spec.pop("sourceCompletion", None)
        if spec["mode"] not in ("frame", "region"):
            raise ValueError("Check capture identity and recipe mode (frame/region)")
        if prepared:
            if args.index or args.shaders or getattr(args, "auto_sources", False):
                raise ValueError("--study supplies the index, shader receipt and --auto-io scope")
            if len(prepared) > 1 and args.reading_dir:
                raise ValueError("Multiple --study inputs use their own reading directories")
            studies = [(file, matching(file, stamp)) for file in prepared]
            bundle = combine_studies(studies, args.cache.generation)
            index = bundle["index"]
            for file, data in studies:
                if data.get("diffMode") == "preview":
                    preview_eids.update(r["eid"] for r in data["actions"])
                programs.update(programs_from(file, data))
            share_programs(programs, bundle["actions"])
            added = apply_study(spec, bundle, programs)
            constant_samples = bundle.get("constantSamples", {})
            for row in bundle["actions"]:
                if args.cache.skipped_binding(row):
                    raise ValueError(f"E{row['eid']}: study matches a skipped replay; obtain a fresh study")
                details.append(row)
        if args.index or prepared:
            if args.index:
                index = matching(args.index, stamp)
            if not index.get("event_scope"):
                raise ValueError("--index needs a scan receipt, not selected events")
            if spec["mode"] == "frame" and index.get("event_scope") != FULL_FRAME:
                raise ValueError("Report coverage needs a full-frame scan index")
        for receipt in args.details:
            for row in matching(receipt, stamp)["actions"]:
                if args.cache.skipped_binding(row):
                    raise ValueError(f"{receipt.name}: E{row['eid']} matches a skipped replay; select fresh --details")
                details.append(row)
        traces = trace_files(args.trace, stamp)
        if prepared:
            if traces.keys() & bundle["pixels"].keys():
                raise ValueError("Use distinct trace names inside and outside a study")
            traces.update((name, index_trace(t, stamp)) for name, t in bundle["pixels"].items())
        auto_io = getattr(args, "auto_io", False) or bool(prepared)
        if not auto_io and any(n.get("focusSources") for n in spec["nodes"]):
            raise ValueError("focusSources requires report --auto-io")
        limits = {"hops": 1 if auto_io else 2, "max_events": 12, "max_queries": 256}
        if auto_io or getattr(args, "auto_sources", False):
            source_options = {k: positive(getattr(args, k, None)) if getattr(args, k, None) is not None else v
                              for k, v in limits.items()}
            source_options["auto_io"] = auto_io
            if prepared:
                files, skipped = [file.name for file in prepared], []
            elif (args.cache.recovery.attempt or {}).get("action") == "restart":
                files, skipped = [], []
            else:
                found, pixels, files, skipped = local_receipts(out.parent, stamp, details=not args.details,
                                                              traces=not args.trace, programs=None if args.shaders else programs)
                details.extend(r for r in found if not args.cache.skipped_binding(r))
                traces.update(pixels)
        elif any(getattr(args, k, None) is not None for k in limits):
            raise ValueError("Source limits on report require --auto-io or --auto-sources")
        if args.shaders:
            bundle = matching(args.shaders, stamp)
            programs = programs_from(args.shaders, bundle)
        if args.read_constants and (source_options is None or not programs):
            raise ValueError("--read-constants needs --study with shaders, or --auto-io / --auto-sources with shader receipts")
    if args.command == "mark":
        spec = dict(capture=stamp, mode="mark", summary="",
                    title=args.title if args.title is not None else tr("Select a region to trace", "圈选画面，追踪效果"),
                    nodes=[dict(eid=positive(args.eid), title=tr("Select a location", "观察位置"),
                                note=tr("Mark a point or area, then copy the location or export the selection.",
                                        "在图上标出位置，复制定位或导出标记。"),
                                views=[dict(rid=args.rid, label=tr("Target texture", "观察纹理"), flipY=args.flip_y)])])
    if report:
        auto_facts = bool(prepared) and spec["mode"] == "region"
        series = {} if auto_facts else None
        operations = fill_operations(spec, bundle, programs) if auto_facts else None
        validate(spec, programs, auto_facts=auto_facts)
        if args.command == "report":
            # Check the same JSON constraints as the HTML writer, including non-finite numbers.
            try:
                expanded = json.dumps(spec, ensure_ascii=False, allow_nan=False, indent=2 if prepared else None)
            except ValueError as exc:
                raise ValueError(f"{args.recipe.name}: {exc}") from exc
            checked_constants = preflight(spec, programs, details, traces, constant_samples, selection,
                                          auto=source_options is not None)
            if prepared:
                for file, data in studies:
                    load_readings(args, file, data, programs)
            elif args.shaders:
                load_readings(args, args.shaders, bundle, programs)
        original_count = sum(len(n.get("code", [])) for n in spec["nodes"])
    if args.command == "scan" and positive(args.start) > positive(args.end):
        raise ValueError("Invalid EID range")
    out.parent.mkdir(parents=True, exist_ok=True)
    if args.command == "study":
        data, status = await prepare_study(args, path, out, stamp, phase)
        data.update(phase_ms=phases, quality=status["quality"], query_budget=status["query_budget"])
    elif args.command == "shaders":
        data = await shaders(args, path, out.with_suffix(".media"))
        status = {"shaders": len(data["shaders"])}
    elif args.command == "inspect":
        if quick:
            data, spec = await inspect(args, path, stamp, preview_dir=out.parent)
        else:
            data = await inspect(args, path, stamp)
        status = dict(binding_queries=data["binding_queries"], reused=data["reused"],
                      incomplete_stages=[(r["eid"], s) for r in data["actions"]
                                         for s, p in r.get("bound", {}).get("stage_textures", {}).items()
                                         if not p["complete"] or p.get("errors")], **binding_status(data["actions"]))
        if "discovery" in data:
            found = data["discovery"]
            status.update(usage_queries=found["usage_queries"], usage_errors=found["usage_errors"],
                          indexed_groups=len(found["indexed_matches"]),
                          branches={r["eid"]: {s["rid"]: len(s["candidates"]) for s in r["follow"]}
                                    for r in data["actions"] if "follow" in r})
            if "walk" in found:
                walk_info = found["walk"]
                status.update(added=walk_info["added"], stops=len(walk_info["stops"]))
    else:
        async with connect(path, args.window_id, cache=args.cache) as query:
            if report:
                img_fmt = "png" if spec["mode"] == "mark" else getattr(args, "image_format", "png")
                inc_mesh = spec["mode"] != "mark" and not getattr(args, "no_mesh", True)
                media_mode = "full" if spec["mode"] == "mark" else getattr(args, "media", "full")
                mode = getattr(args, "diff", None)
                if (not mode and not prepared and getattr(args, "auto_io", False) and media_mode == "none"
                        and not any(v.get("isolate") for n in spec["nodes"] for v in n.get("views", ()))):
                    mode = "preview"
                if mode:
                    preview_eids = {n["eid"] for n in spec["nodes"]} if mode == "preview" else set()
                cache_dir = getattr(args, "cache_dir", None)
                content = await build(query, spec, out, selection, index, programs, details, traces,
                                      cache=args.cache, stream=True, image_format=img_fmt, include_mesh=inc_mesh,
                                      media_mode=media_mode, cache_dir=cache_dir, source_options=source_options,
                                      preview_eids=preview_eids,
                                      constant_samples=constant_samples, checked_constants=checked_constants,
                                      read_constants=getattr(args, "read_constants", False),
                                      phase=phase, all_deltas=bool(prepared), series=series, operations=operations)
                excerpts = Counter(c["kind"] for n in spec["nodes"] for c in n["code"])
                reused_unwritten = sum(bool(v.get("reusedFrom")) for n in spec["nodes"] for v in n.get("views", ()))
                status = {"stages": len(spec["nodes"]), "images": len(spec["images"]),
                          "meshes": sum(bool(n.get("mesh")) for n in spec["nodes"]),
                          "reused_unwritten": reused_unwritten,
                          "media_mode": media_mode, "diff_basis": diff_basis(spec),
                          "coverage": spec.get("coverage"), "excerpts": excerpts["reading"],
                          "omitted_assembly": original_count - excerpts.total(), "omitted_source": excerpts["source"]}
                if any("checks" in n for n in spec["nodes"]):
                    status["relationships"] = Counter(c["status"] for n in spec["nodes"] for c in n.get("checks", []))
                    status["open_sources"] = {n["eid"]: [s["rid"] for s in n["checks"]
                                                        if s["status"] == "open" or s.get("error")]
                                              for n in spec["nodes"] if "checks" in n}
                    gaps = {n["eid"]: n["sourceGaps"] for n in spec["nodes"] if n.get("sourceGaps")}
                    if gaps:
                        status["source_gaps"] = gaps
                if args.command == "report":
                    if auto_facts:
                        # Fill the clean recipe and the page before streaming. Never copy inferred links or media.
                        recipe = json.loads(expanded)
                        status["study_scope"] = study_scope(bundle, spec)
                        status["auto_facts"] = fill_study_facts(recipe, spec, series=series, added=added)
                        if operations:
                            status["auto_facts"]["operation"] = len(operations)
                        expanded = json.dumps(recipe, ensure_ascii=False, allow_nan=False, indent=2)
                    status["quality"] = spec["quality"]
                    status.update(constant_status(spec))
                    pool = spec["shaderPrograms"]
                    status["shader_programs"] = sum(bool(p.get("text")) for p in pool)
                    status["named_programs"] = sum(bool(p.get("named")) for p in pool)
                    status["readable_programs"] = Counter(p["readable"]["scope"] for p in pool if p.get("readable"))
                    status["missing_shader_sources"] = {
                        op["eid"]: [pool[i]["stage"] for i in op["shaderRefs"] if not pool[i].get("text")]
                        for n in spec["nodes"] for op in n["ops"] if "shaderRefs" in op
                        and (not op["shaderRefs"] or any(not pool[i].get("text") for i in op["shaderRefs"]))}
                    if source_options is not None:
                        status["auto_sources"] = dict(spec["sourceCompletion"], receipts=files, skipped=skipped,
                            verified=sum(bool(c.get("automatic")) for n in spec["nodes"] for c in n.get("checks", ())))
                    status["unchecked"] = [n["eid"] for n in spec["nodes"] if n.get("sourceScope") != "local"
                                           and not n.get("followed") and not n.get("checks")]
                    status["slider_only"] = [n["eid"] for n in spec["nodes"] if any(
                        v.get("comparisonNote") for v in n.get("views", ()))]
            elif args.command == "scan":
                data = await scan(query, args)
                rows = data["actions"]
                if getattr(args, "locate", False):
                    located = await locate(query, data)
                kinds = Counter(r["type"] for r in rows)
                status = dict(actions=len(rows), candidates=len(data["candidates"]), counts=kinds,
                              binding_queries=args.cache.fresh["get_bindings"],
                              **binding_status(rows))
                if getattr(args, "locate", False):
                    listing = out.with_suffix(".txt")
                    write_text(listing, inventory(located, actions=data["actions"]))
                    status.update(located=len(located), listing=str(listing))
            else:
                async def guide_image(eid, rid, info):
                    with replay_folder(out.parent) as directory:
                        with await source_image(query, eid, rid, Path(directory), 1, info) as image:
                            if image.size != (info["width"], info["height"]):
                                raise ValueError("Sampling guide must match the original texture dimensions")
                            return image.convert("RGB")

                data = await trace(query, selection, args.point, image_loader=guide_image)
                info = data["sampling"]
                status = dict(samples=len(data["samples"]), complete=data["complete"],
                              conflicts=sum(bool(p["conflicts"]) for p in data["samples"]),
                              method=info["method"], snapshot=info["snapshot"], restarted=info["restarted"],
                              incomplete_points=sum(not p["complete"] for p in data["samples"]),
                              automatic=info["automatic"], paths=len(info["paths"]),
                              budget_limited=info["budget_limited"], image_guided=info["image_guided"])
    if identity(path) != stamp:
        raise ValueError("Capture changed during analysis")
    if args.command in ("study", "shaders") and "readingPlan" in data:
        status["reading_plan"] = dict(data["readingPlan"], work=str(out.with_suffix(".media") / "reading"))
    if not report:
        content = json.dumps({"capture": stamp, **data}, ensure_ascii=False, indent=2, allow_nan=False)
    if quick:
        if args.command == "scan":
            spec = overview(data, stamp)
        else:
            preview_errors = spec.pop("preview_errors")
        index_path = out.with_suffix(".json")
        with index_path.open("x", encoding="utf-8") as file:
            file.write(content)
        content = report_parts(spec)
    file = out.open("x", encoding="utf-8")
    try:
        with file:
            if report or quick:
                file.writelines(content)
            else:
                file.write(content)
    except BaseException:
        out.unlink(missing_ok=True)
        raise
    if prepared:
        write_text(out.with_suffix(".recipe.json"), expanded)
    if report or args.command == "study":
        phase("finalize")
        status["phase_ms"] = phases
    if args.command == "inspect" and args.brief:
        status = dict(brief=brief(data["actions"]), binding_queries=data["binding_queries"], reused=data["reused"])
        if "discovery" in data:
            status.update(usage_queries=data["discovery"]["usage_queries"],
                          usage_errors=len(data["discovery"]["usage_errors"]))
    if args.command == "inspect" and getattr(args, "diagnose", False):
        status["diagnosis"] = next((r["diagnosis"] for r in data["actions"] if "diagnosis" in r),
                                   dict(status="incomplete", reason=tr("Requested draw unavailable", "未取得指定绘制")))
    if args.command == "inspect" and args.upstream:
        walk_info = data["discovery"]["walk"]
        status.update(query_budget=walk_info["query_budget"], stops=len(walk_info["stops"]))
    if quick:
        if args.command == "scan":
            status.update(index=str(index_path), sections=len(spec["nodes"]))
        else:
            status.update(details=str(index_path), images=len(spec["images"]),
                          without_preview=[n["eid"] for n in spec["nodes"] if not n["views"]])
            if preview_errors:
                status["preview_errors"] = preview_errors
    if report or quick:
        status["html_bytes"] = out.stat().st_size
    status.update(cache=args.cache.stats(), recovery=args.cache.recovery.attempt,
                  elapsed_ms=round((time.perf_counter()-started)*1000))
    print(json.dumps(dict(output=str(out), capture=stamp, **status), ensure_ascii=False))


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="command", required=True)
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("capture", type=Path)
    shared.add_argument("-o", "--output", type=Path, required=True)
    shared.add_argument("--window-id")
    shared.add_argument("--lang", choices=("en", "zh"), default="en",
                        help="Language of generated report text and controls (default: en)")
    options = shared.add_mutually_exclusive_group()
    options.add_argument("--cache-dir", type=Path,
                         help="Reuse this directory for replay and shader readings across commands "
                              "(defaults: output directory for replay, workspace analysis/ for readings)")
    options.add_argument("--no-cache", action="store_true", help="Disable replay and shader reading caches")
    catalog = modes.add_parser("scan", parents=[shared], help="Quick overview (.html + .json) or JSON only")
    catalog.add_argument("--start", type=int, default=1)
    catalog.add_argument("--end", type=int, default=0xffffffff)
    catalog.add_argument("--bindings", action="store_true", help="Explicitly inspect every Draw/Dispatch in range (JSON only)")
    catalog.add_argument("--locate", action="store_true",
                         help="For targeted studies only: sample up to 192 event bindings and save a .txt locator (JSON only)")
    detail = modes.add_parser("inspect", parents=[shared], help="Draw/Dispatch bindings (.json) or first look (.html + .json)")
    detail.add_argument("index", type=Path, nargs="?", help="Existing scan index; omit to query only the named events")
    detail.add_argument("--eids", type=int, nargs="+", required=True)
    detail.add_argument("--flip-y", action="store_true", help="Flip the cumulative output previews in inspect HTML")
    detail.add_argument("--brief", action="store_true", help="Print up to eight candidate groups; keep full details in JSON")
    detail.add_argument("--diagnose", action="store_true",
                        help="Check depth/stencil state for one Draw with a bound DSV (no overlays or pixel reads)")
    detail.add_argument("--reuse", type=Path, help="Reuse matching stage bindings from a prior inspect result")
    detail.add_argument("--follow", nargs="*", metavar="RID",
                        help="Find upstream draw candidates for textures (optional filter), prior targets and tests")
    detail.add_argument("--upstream", action="store_true", help="Inspect likely earlier writers, bounded by hops and events")
    detail.add_argument("--copy-source", action="append", default=[], metavar="RID",
                        help="Check a possible CopySrc or ResolveSrc against the destination event")
    program = modes.add_parser("shaders", parents=[shared], help="Reconstruct selected DXIL/DXBC programs via shader-reconstruction")
    program.add_argument("--targets", nargs="+", required=True, metavar="EID:STAGE")
    program.add_argument("--ruri", type=Path, help="Installed Ruri executable or DLL (or RURI_SHADER_DECOMPILER)")
    study = modes.add_parser("study", parents=[shared], help="Prepare evidence and warm full report media for selected actions")
    study.add_argument("--index", type=Path, help="Use the action index of a matching scan or previous study")
    study.add_argument("--eids", nargs="+", required=True, help="EIDs or inclusive Draw/Dispatch ranges, e.g. 40 80-95")
    study.add_argument("--ruri", type=Path, help="Reconstruct bound shaders with Ruri (or RURI_SHADER_DECOMPILER)")
    study.add_argument("--targets", nargs="+", help="Limit reconstruction to selected EID:stage pairs")
    probes = study.add_mutually_exclusive_group()
    probes.add_argument("--points", type=Path, help="Explicit trace plan instead of mask-guided probes")
    probes.add_argument("--probe-eids", nargs="+", help="Plan histories for these selected events/ranges and their inputs only")
    probes.add_argument("--changes-only", action="store_true",
                        help="Keep all differences; skip mask-guided histories. Unmeasured outputs still get fallback probes")
    study.add_argument("--no-constants", action="store_true", help="Skip sampling statically referenced HLSL constants")
    study.add_argument("--flip-y", action="store_true")
    study.add_argument("--diff", choices=("preview", "native"), default="preview",
                       help="Compare full-size in-memory previews before compression, or native attachment values")
    study.add_argument("--progress", action="store_true", help="Announce evidence files on stderr as soon as they are readable")
    study.add_argument("--max-queries", type=int, default=256, help="Budget for uncached local evidence reads")
    for cmd in (program, study):
        cmd.add_argument("--metadata", type=Path, help="Bytecode + Unity symbol pairs or shader-symbols.json")
        cmd.add_argument("--readable", choices=("key", "full", "off"),
                         help="Prepare Codex reading work: key effects (default), all selected programs, or raw only")
        cmd.add_argument("--key-shaders", nargs="+", metavar="EID:STAGE",
                         help="Require a checked reading for these selected programs without excluding other stages")
    mark = modes.add_parser("mark", parents=[shared], help="Export a texture to an offline annotation page")
    mark.add_argument("--eid", type=int, required=True)
    mark.add_argument("--rid", required=True)
    mark.add_argument("--flip-y", action="store_true")
    mark.add_argument("--title", help="Custom title for the selection page")
    probe = modes.add_parser("trace", parents=[shared], help="Query selected pixels and resource usage → JSON")
    probe.add_argument("selection", type=Path)
    probe.add_argument("--point", nargs=2, type=int, action="append", default=[], metavar=("X", "Y"),
                       help="Also sample an original texture pixel (top left, repeatable)")
    report = modes.add_parser("report", parents=[shared], help="Fetch cited images and code → interactive HTML")
    for cmd in (program, study, report):
        cmd.add_argument("--shader-cache-dir", type=Path, help="Override --cache-dir for shader readings only")
    report.add_argument("recipe", type=Path)
    report.add_argument("--diff", choices=("preview", "native"),
                        help="Override study comparison mode; use native for exact differences")
    report.add_argument("--study", type=Path, action="append",
                        help="Use a completed study; repeat for disjoint selections. Implies --auto-io and region facts")
    report.add_argument("--reading-dir", type=Path, help="Use separately prepared readings for --study or --shaders")
    report.add_argument("--read-constants", action="store_true",
                        help="Read missing events' referenced HLSL constants within the auto-IO query budget")
    report.add_argument("--selection", type=Path)
    report.add_argument("--index", type=Path, help="Reuse a matching action index (full scan required for frame mode)")
    report.add_argument("--details", type=Path, action="append", default=[],
                        help="Add matching inspect results to frame or region reports; repeatable")
    auto = report.add_mutually_exclusive_group()
    auto.add_argument("--auto-io", action="store_true",
                      help="Check local inputs and writes; trace only recipe focusSources and links (recommended)")
    auto.add_argument("--auto-sources", action="store_true",
                      help="Also investigate all eligible upstream branches, not just requested dependencies")
    report.add_argument("--shaders", type=Path, help="Reconstruction receipt for readable HLSL and texture operations")
    report.add_argument("--image-format", choices=("webp", "png"), default="webp",
                        help="Embedded preview image format (default: webp; originals stay lossless)")
    report.add_argument("--media", choices=("full", "shared", "none"), default="shared",
                        help="Original media storage: full (.media per report), shared (.rdc-media, default), or none (temp only)")
    for cmd in (study, report):
        projection = cmd.add_mutually_exclusive_group()
        projection.add_argument("--mesh", dest="no_mesh", action="store_false",
                                help="Also export Post-VS geometry projection overlays")
        projection.add_argument("--no-mesh", action="store_true", default=True,
                                help="Skip geometry export (default); pixel changes use native texture comparisons")
    for cmd in (detail, report):
        cmd.add_argument("--hops", type=int, help="Upstream generations (default 2; 1 with --auto-io)")
        cmd.add_argument("--max-events", type=int, help="Maximum additional upstream events (default 12)")
        cmd.add_argument("--max-queries", type=int, help="Uncached evidence reads, counting each batch item, point and page (default 256)")
        cmd.add_argument("--trace", type=Path, action="append", default=[],
                         help="A matching pixel history receipt; repeat for multiple resources")
    args = parser.parse_args()
    if args.no_cache and getattr(args, "shader_cache_dir", None):
        parser.error("--shader-cache-dir cannot be combined with --no-cache")
    try:
        asyncio.run(run(args))
    except Exception as error:
        while isinstance(error, BaseExceptionGroup) and len(error.exceptions) == 1:
            error = error.exceptions[0]
        attempt = args.cache.recovery.attempt if hasattr(args, "cache") else None
        detail = f" (recovery already attempted at {attempt['tool']})" if attempt else ""
        parser.exit(1, f"{type(error).__name__}: {error}{detail}\n")


if __name__ == "__main__":
    cli()
