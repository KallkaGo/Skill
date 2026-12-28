"""Choose a viewing window, never a replacement for the native change mask."""
import base64
import io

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


def prepare_focus(spec):
    """Attach boxes in unflipped native coordinates before texture pooling."""
    from PIL import Image

    masks = spec.get("masks") or []
    cache = {}
    for node in spec["nodes"]:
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
