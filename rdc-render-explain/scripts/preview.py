"""Package offline reports for the size-limited, sandboxed Kettu preview."""
import argparse
import base64
import io
import json
from pathlib import Path

from language import report_language, tr
from rdc import PICTURE_CHANNELS, encoded, render
from readings import reader_spec

TAG = '<script id="report" type="application/json">'
TEX_TAG = '<script id="report-textures">const rdcTextures='
CHUNK = 4_500_000
IMAGE_PREFIXES = ("data:image/png;base64,", "data:image/webp;base64,")


def extract(path):
    # Read data only. Never copy executable content from a supplied report.
    text = path.read_text(encoding="utf-8-sig")
    data = json.loads(text.split(TAG, 1)[1].split("</script>", 1)[0])
    if TEX_TAG in text:
        raw_tex = text.split(TEX_TAG, 1)[1].split(";</script>", 1)[0]
        textures = json.loads(raw_tex)
        for image in data.get("images", {}).values():
            for ch in PICTURE_CHANNELS:
                if isinstance(image.get(ch), int):
                    image[ch] = textures[image[ch]]
        if data.get("masks"):
            data["masks"] = [textures[m] if isinstance(m, int) else m for m in data["masks"]]
    return data


def review_legacy_links(node):
    """Old reports marked every claimed RID as linked, even without a writer receipt."""
    if not node.get("links") or "followed" in node:
        return
    old = {c["rid"]: c for c in node.get("checks", []) if c["status"] == "linked"}
    node["checks"] = [c for c in node.get("checks", []) if c["status"] != "linked"]
    for link in node["links"]:
        rid = link["rid"]
        node["checks"].append(dict(rid=rid, roles=old.get(rid, {}).get("roles", [tr("Upstream", "上游")]),
                                   source=link["from"], status="open", explanation=link["why"],
                                   reason=tr("This older report has no verifiable write and usage records.", "旧报告没有可核对的写入和使用回执")))
    node["links"] = []


def prepare_reader_node(node):
    """Update older, already generated reports without discarding their evidence."""
    review_legacy_links(node)
    node.pop("observations", None)
    for view in node.get("views", ()):
        if view.get("label") in ("深度可写 · 模板写入未知", "深度只读 · 模板写入未知"):
            view["label"] = view["label"].split(" · ")[0]
    clips = node.get("code", [])
    node["code"] = [c for c in clips if c["kind"] in ("reading", "source")]
    if len(clips) != len(node["code"]):
        print(f"E{node['eid']}: omitted legacy assembly; supply a rebuilt HLSL report")


def compact_images(data):
    """Keep the primary output, comparisons and marked view at their existing size."""
    from PIL import Image

    selection = data.get("selection") or {}
    limits = {}
    for node in data["nodes"]:
        for i, view in enumerate(node.get("views", [])):
            key = view["key"]
            if (node["eid"], view["rid"]) == (selection.get("eid"), selection.get("rid")) or "previous" in view:
                limits[key] = None
                if "previous" in view:
                    limits[view["previous"]] = None
            elif view.get("role") == "input":
                limits.setdefault(key, 256)
            elif i == 0:
                limits[key] = None
            else:
                limits.setdefault(key, 1280)
    for key, limit in limits.items():
        pic = data["images"][key]
        if not limit or max(pic.get("previewWidth", pic["width"]), pic.get("previewHeight", pic["height"])) <= limit:
            continue
        for channel in PICTURE_CHANNELS:
            if pic.get(channel) is None:
                continue
            raw = base64.b64decode(pic[channel].split(",", 1)[1], validate=True)
            is_webp = pic[channel].startswith("data:image/webp;base64,")
            with Image.open(io.BytesIO(raw), formats=["WEBP"] if is_webp else ["PNG"]) as image:
                if channel == "alpha" and image.size == (1, 1):
                    continue
                image.thumbnail((limit, limit), Image.Resampling.NEAREST if pic.get("depthGray") else Image.Resampling.LANCZOS)
                plane = image.getchannel("R") if is_webp and channel == "alpha" else image
                pic[channel] = encoded(plane, fmt="webp" if is_webp else "png")
                if channel == "rgb":
                    pic.update(previewWidth=image.width, previewHeight=image.height)


def pack(pages, output, *, compact=False):
    reports = {}
    textures = {}
    for path in pages:
        data = extract(path)
        if data["mode"] in reports or (reports and data["capture"] != next(iter(reports.values()))["capture"]):
            raise ValueError("Use one report per mode from the same capture")
        # Reports generated before language support always used Chinese.
        with report_language(data.get("lang", "zh")):
            for node in data["nodes"]:
                prepare_reader_node(node)
        if compact:
            compact_images(data)
        for image in data["images"].values():
            for channel in PICTURE_CHANNELS:
                value = image.get(channel)
                if value is not None:
                    if not value.startswith(IMAGE_PREFIXES):
                        raise ValueError("Expected an offline report with embedded PNG or WebP images")
                    image[channel] = textures.setdefault(value, len(textures))
        for i, mask in enumerate(data.get("masks", [])):
            if not mask.startswith("data:image/png;base64,"):
                raise ValueError("Expected embedded per-channel masks")
            data["masks"][i] = textures.setdefault(mask, len(textures))
        reports[data["mode"]] = data

    if len(reports) > 1 and ("mark" in reports or "region" not in reports or "frame" not in reports):
        raise ValueError("Combine region + frame, optionally with an overview, or pass a single report")
    write_bundle(reports, textures, output)


def write_bundle(reports, textures, output):
    primary = reports.get("region", next(iter(reports.values())))
    output.mkdir(parents=True)
    # Loading a PNG by URL taints the canvas in an opaque iframe. Ship the
    # original data URLs in local static chunks instead, without a fetch API.
    tags = ['<script>const rdcTextures=[];</script>']
    parts = []
    length = 0

    def flush():
        name = f"textures-{len(tags):02d}.js"
        (output / name).write_text("".join(parts), encoding="ascii")
        tags.append(f'<script src="{name}"></script>')
        parts.clear()

    for url, i in textures.items():
        offset = 0
        while offset < len(url):
            chunk = url[offset:offset+CHUNK-length]
            parts.append(f'rdcTextures[{i}]{"+" if offset else ""}={json.dumps(chunk)};\n')
            length += len(chunk)
            offset += len(chunk)
            if length == CHUNK:
                flush()
                length = 0
    if parts:
        flush()
    for mode, key in (("frame", "frameData"), ("overview", "quickData")):
        if mode in reports and reports[mode] is not primary:
            obj = json.dumps(reader_spec(reports[mode]), ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
            tags.append(f'<script id="{key}" type="application/json">{obj}</script>')
    with report_language(primary.get("lang", "zh")):
        page = render(primary, combined=len(reports) > 1)
    page = page.replace("script-src 'unsafe-inline'", "script-src 'self' 'unsafe-inline'", 1)
    page = page.replace(TAG, "\n".join(tags)+"\n"+TAG, 1)
    (output / "index.html").write_text(page, encoding="utf8")
    print(json.dumps(dict(directory=str(output), modes=list(reports), textures=len(textures),
                          bytes=sum(f.stat().st_size for f in output.iterdir())), ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="+")
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--compact", action="store_true", help="Reduce input and secondary previews for Kettu")
    args = parser.parse_args()
    pack(args.reports, args.output, compact=args.compact)
