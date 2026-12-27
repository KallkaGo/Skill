"""Export and compactly pack Post-VS geometry projections for offline report overlays."""
import array
import base64
import json
import math
import struct
import tempfile
from pathlib import Path

from fusion import FusionError, SessionFailure, unwrap

# RenderDoc Topology enum values (rdc.Topology)
TRIANGLE_LIST = 5
TRIANGLE_STRIP = 6
SUPPORTED_TOPOLOGIES = {
    TRIANGLE_LIST,
    TRIANGLE_STRIP,
    "TriangleList",
    "Topology.TriangleList",
    "TriangleStrip",
    "Topology.TriangleStrip",
}
MAX_PACKED_VERTICES = 65535
MAX_PACKED_TRIANGLES = 120000


def _read_indices(ibuf, offset, count, stride):
    if stride == 0:
        return range(count)
    if stride == 2:
        fmt = f"<{count}H"
    elif stride == 4:
        fmt = f"<{count}I"
    else:
        return None
    end = offset + count * stride
    if offset < 0 or end > len(ibuf):
        count = max(0, (len(ibuf) - offset) // stride)
        fmt = f"<{count}{'H' if stride == 2 else 'I'}"
        end = offset + count * stride
    return struct.unpack_from(fmt, ibuf, offset) if count else ()


def _triangle_indices(raw_indices, topology, allow_restart, restart_index):
    is_strip = topology in (TRIANGLE_STRIP, "TriangleStrip", "Topology.TriangleStrip")
    if not is_strip:
        it = iter(raw_indices)
        for a, b, c in zip(it, it, it):
            if a != b and b != c and a != c:
                yield a, b, c
        return
    a = b = None
    flip = False
    for idx in raw_indices:
        if allow_restart and idx == restart_index:
            a = b = None
            flip = False
            continue
        if a is None:
            a = idx
        elif b is None:
            b = idx
        else:
            c = idx
            if a != b and b != c and a != c:
                yield (a, c, b) if flip else (a, b, c)
            a, b = b, c
            flip = not flip


def _position_offset(manifest, mesh):
    """Locate SV_POSITION byte offset inside the Post-VS vertex record (normally 0)."""
    base = int(mesh.get("vertexByteOffset") or 0)
    sig = manifest.get("output_signature") or []
    if not sig:
        return base
    # RenderDoc packs Post-VS outputs in signature order; SV_POSITION is almost always first.
    off = 0
    for attr in sig:
        name = (attr.get("semanticName") or attr.get("semanticIdxName") or "").upper()
        if attr.get("systemValue") == 1 or name.startswith("SV_POSITION"):
            return base + off
        comp_count = int(attr.get("compCount") or 4)
        off += comp_count * 4
    return base


def pack_mesh(manifest, directory, target_size):
    """Convert raw Post-VS vertex/index buffers into a compact uint16-packed overlay."""
    instances = manifest.get("instances") or []
    if not instances:
        return None
    inst = instances[0]
    mesh = inst.get("mesh") or {}
    files = inst.get("files") or {}
    topology = mesh.get("topology")
    if topology not in SUPPORTED_TOPOLOGIES:
        return None
    num_indices = int(mesh.get("numIndices") or 0)
    if num_indices < 3:
        return None
    vfile = files.get("vertex")
    if not vfile:
        return None
    vpath = Path(directory) / vfile
    if not vpath.is_file():
        return None
    vbuf = vpath.read_bytes()
    stride = int(mesh.get("vertexByteStride") or 0)
    if stride < 16:
        return None
    voff = _position_offset(manifest, mesh)
    max_verts = max(0, (len(vbuf) - voff) // stride)
    if max_verts < 3:
        return None

    istride = int(mesh.get("indexByteStride") or 0)
    if istride:
        ifile = files.get("index")
        if not ifile:
            return None
        ipath = Path(directory) / ifile
        if not ipath.is_file():
            return None
        ibuf = ipath.read_bytes()
        ioff = int(mesh.get("indexByteOffset") or 0)
        raw_indices = _read_indices(ibuf, ioff, num_indices, istride)
        if raw_indices is None:
            return None
    else:
        raw_indices = range(min(num_indices, max_verts))

    base_vertex = int(mesh.get("baseVertex") or 0)
    allow_restart = bool(mesh.get("allowRestart"))
    restart_index = int(mesh.get("restartIndex") if mesh.get("restartIndex") is not None else 0xFFFFFFFF)
    if istride == 2 and restart_index == 0xFFFFFFFF:
        restart_index = 0xFFFF
    flip_y = bool(mesh.get("flipY"))
    width, height = int(target_size[0]), int(target_size[1])

    # Project referenced vertices lazily so unused vertices in huge shared VBs are skipped.
    projected = {}

    def project(raw_idx):
        vi = raw_idx + base_vertex
        if vi in projected:
            return projected[vi]
        if vi < 0 or vi >= max_verts:
            projected[vi] = None
            return None
        x, y, z, w = struct.unpack_from("<4f", vbuf, voff + vi * stride)
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(w)) or w <= 1e-6:
            projected[vi] = None
            return None
        inv_w = 1.0 / w
        px = (x * inv_w * 0.5 + 0.5) * width
        ny = y * inv_w
        py = (0.5 + ny * 0.5) * height if flip_y else (0.5 - ny * 0.5) * height
        if not (math.isfinite(px) and math.isfinite(py)):
            projected[vi] = None
            return None
        pt = (px, py)
        projected[vi] = pt
        return pt

    tris = []
    for a, b, c in _triangle_indices(raw_indices, topology, allow_restart, restart_index):
        pa, pb, pc = project(a), project(b), project(c)
        if pa is None or pb is None or pc is None:
            continue
        # Skip zero-area triangles in screen space.
        area2 = abs((pb[0] - pa[0]) * (pc[1] - pa[1]) - (pb[1] - pa[1]) * (pc[0] - pa[0]))
        if area2 < 1e-4:
            continue
        tris.append((a + base_vertex, b + base_vertex, c + base_vertex))

    if not tris:
        return None
    total_triangles = len(tris)
    if len(tris) > MAX_PACKED_TRIANGLES:
        step = len(tris) / MAX_PACKED_TRIANGLES
        tris = [tris[int(i * step)] for i in range(MAX_PACKED_TRIANGLES)]

    # Compact vertex table (merge vertices on a 0.25 px grid if > 65535 unique vertices).
    remap = {}
    verts = []
    out_tris = []
    used = {v for tri in tris for v in tri}
    quantize = len(used) > MAX_PACKED_VERTICES
    for a, b, c in tris:
        tri_out = []
        for v in (a, b, c):
            pt = projected[v]
            key = (round(pt[0] * 4), round(pt[1] * 4)) if quantize else v
            idx = remap.get(key)
            if idx is None:
                if len(verts) >= MAX_PACKED_VERTICES:
                    tri_out = None
                    break
                idx = len(verts)
                remap[key] = idx
                verts.append(pt)
            tri_out.append(idx)
        if tri_out is not None and tri_out[0] != tri_out[1] and tri_out[1] != tri_out[2] and tri_out[0] != tri_out[2]:
            out_tris.append(tri_out)

    if not out_tris or not verts:
        return None

    min_x = min(p[0] for p in verts)
    min_y = min(p[1] for p in verts)
    max_x = max(p[0] for p in verts)
    max_y = max(p[1] for p in verts)
    span_x = max(max_x - min_x, 1e-6)
    span_y = max(max_y - min_y, 1e-6)

    words = array.array("H")
    scale_x = 65535.0 / span_x
    scale_y = 65535.0 / span_y
    for px, py in verts:
        words.append(min(65535, max(0, round((px - min_x) * scale_x))))
        words.append(min(65535, max(0, round((py - min_y) * scale_y))))
    for a, b, c in out_tris:
        words.append(a)
        words.append(b)
        words.append(c)

    if struct.pack("<H", 1) != array.array("H", [1]).tobytes():
        words.byteswap()
    packed = base64.b64encode(words.tobytes()).decode("ascii")
    return {
        "vertices": len(verts),
        "triangles": total_triangles,
        "shownTriangles": len(out_tris),
        "extent": [round(min_x, 2), round(min_y, 2), round(max_x, 2), round(max_y, 2)],
        "width": width,
        "height": height,
        "packed": packed,
    }


async def export_projection(query, eid, target_size, *, cache=None, work_dir=None):
    """Fetch Post-VS mesh via Fusion GUI and return packed 2D projection, or None."""
    import shutil
    import uuid

    w, h = int(target_size[0]), int(target_size[1])
    key = [1, eid, w, h]
    if cache is not None:
        cached = cache.get("mesh_projection", key)
        if cached is not None:
            return cached or None
    base = Path(work_dir) if work_dir is not None else Path(tempfile.gettempdir())
    base.mkdir(parents=True, exist_ok=True)
    out_dir = base / f".rdc-mesh-{eid}-{uuid.uuid4().hex[:8]}"
    try:
        try:
            raw = await query("export_mesh", event_id=eid, output_path=str(out_dir))
            result = unwrap(raw)
        except SessionFailure:
            raise
        except (FusionError, KeyError, TypeError, ValueError, OSError):
            return None
        manifest_path = Path(result.get("manifest") or (out_dir / "manifest.json"))
        try:
            if not manifest_path.is_file():
                return None
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            packed = pack_mesh(manifest, manifest_path.parent, (w, h))
        except (OSError, ValueError, KeyError, struct.error):
            return None
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)
    if cache is not None:
        cache.put("mesh_projection", key, packed if packed is not None else False)
    return packed
