"""Choose a viewing window, never a replacement for the native change mask."""
import base64
import io
import math

from attachments import destination_blend
from changes import mask_alpha


def _window(alpha, count):
    from PIL import ImageFilter

    box = alpha.getbbox()
    if not box:
        return None
    w, h = alpha.size
    l, t, r, b = box
    x, y = (l+r)/2, (t+b)/2
    # Leave enough of the surrounding picture to recognise a tiny feature.
    height = max(80, round(1.35*max(b-t, (r-l)*9/16)))
    if height > 240 and count < (r-l)*(b-t)*0.08:
        # Widely separated dots / thin outlines disappear at frame scale.
        # Pick a nonempty tile in a dense neighbourhood. A single changed
        # pixel survives rounding in the 12x12 area average.
        tiles = alpha.reduce(12)
        values = tiles.tobytes()
        near = tiles.filter(ImageFilter.BoxBlur(3)).tobytes()

        def rank(i):
            ty, tx = divmod(i, tiles.width)
            return near[i], values[i], -((tx*12+6-x)**2 + (ty*12+6-y)**2)

        best = max((i for i, value in enumerate(values) if value), key=rank)
        row, col = divmod(best, tiles.width)
        x, y = col*12+6, row*12+6
        height = min(180, max(100, h//6))
    width, height = min(w, round(height*16/9)), min(h, height)
    if width*height >= 0.85*w*h:
        return [0, 0, w, h]
    l = min(w-width, max(0, round(x-width/2)))
    t = min(h-height, max(0, round(y-height/2)))
    return [l, t, l+width, t+height]


def _detail(pic, box=None, channel="rgb"):
    """Contrast and tonal variety of the preview, never evidence of a write."""
    from PIL import Image, ImageStat

    url = pic.get(channel)
    if not url:
        return 0
    with Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))) as image:
        if box:
            w, h = pic["width"], pic["height"]
            image = image.crop(tuple(round(x*s) for x, s in
                                     zip(box, (image.width/w, image.height/h)*2)))
        grey = image.convert("L")
    if not grey.width or not grey.height:
        return 0
    grey.thumbnail((256, 256))
    return ImageStat.Stat(grey).stddev[0] * grey.entropy()


def _bound(node):
    return next((op["bound"] for op in node.get("ops", ())
                 if op["eid"] == node["eid"] and op.get("bound")), {})


def display_view(node, images):
    """Choose one output for illustration without reordering the draw's attachments."""
    outputs = [v for v in node.get("views", ()) if v.get("role") != "input"]
    if "displayRid" in node:
        for view in outputs:
            if view["rid"] == node["displayRid"]:
                return view
        raise ValueError(f"E{node['eid']}: displayRid must name an output preview")
    bound = _bound(node)
    active = [v for v in outputs if not v.get("unwritten")]
    colors = [v for v in active if v["rid"] != bound.get("depth")]
    blends = {t["slot"] for t in bound.get("color_state", ())
              if bound.get("independent_blend") is True and destination_blend(t)}

    def count(v, ch):
        return (v.get("change") or {}).get("planes", {}).get(ch, (-1, 0))[1]

    for ch in ("RGB", "A"):
        candidates = [v for v in colors if count(v, ch)]
        if candidates:
            if len(candidates) == 1:
                return candidates[0]

            def score(v):
                detail = _detail(images[v["key"]], v.get("focusBoxes", {}).get(ch),
                                 "rgb" if ch == "RGB" else "alpha")
                # A destination blend is useful context, not a reason to show a nearly empty RT.
                blend = ch == "RGB" and v.get("slot") in blends
                return math.sqrt(count(v, ch)) * (1 + detail) * (2 if blend else 1)

            return max(candidates, key=score)
    for v in active:
        if any(n for _, n in (v.get("change") or {}).get("planes", {}).values()):
            return v
    if len(colors) > 1 and any(v.get("change") for v in colors):
        return max(colors, key=lambda v: _detail(images[v["key"]]))
    return next(iter(colors or active or outputs), None)


def prepare_focus(spec):
    """Attach boxes in unflipped native coordinates before texture pooling."""
    from PIL import Image

    masks = spec.get("masks") or []
    cache = {}
    for node in spec["nodes"]:
        node.pop("focusRid", None)
        node.pop("contextRid", None)
        for view in node.get("views", ()):
            view.pop("focusBoxes", None)
            if view.get("role") == "input" or not view.get("change"):
                continue
            boxes = {}
            for ch, (idx, count) in view["change"]["planes"].items():
                if count <= 0 or not 0 <= idx < len(masks):
                    continue
                if idx not in cache:
                    raw = base64.b64decode(masks[idx].split(",", 1)[1])
                    with Image.open(io.BytesIO(raw)) as mask:
                        cache[idx] = _window(mask_alpha(mask), count)
                if cache[idx]:
                    boxes[ch] = cache[idx]
            if boxes:
                view["focusBoxes"] = boxes
        if "displayRid" not in node and not (spec.get("mode") == "region" and node.get("story")):
            continue
        images = spec["images"]
        view = display_view(node, images)
        if not view:
            continue
        node["focusRid"] = view["rid"]
        if view["rid"] == _bound(node).get("depth"):
            # Unwritten color attachments can still place a stencil mark in context.
            pic = images[view["key"]]
            colors = [v for v in node["views"] if v.get("slot") is not None and
                      all(images[v["key"]][k] == pic[k] for k in ("width", "height"))]
            if colors:
                node["contextRid"] = max(colors, key=lambda v: _detail(images[v["key"]]))["rid"]
