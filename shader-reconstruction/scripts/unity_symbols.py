"""Match exported Unity parameters by program bytes, never by an event or material name."""
from collections import defaultdict
import json
from pathlib import Path, PureWindowsPath

from reconstruct import inspect_program


STAGE_KEYS = {"vs": "Vertex", "ps": "Fragment", "gs": "Geometry", "hs": "Hull", "ds": "Domain"}
FIELDS = ("VectorParameters", "MatrixParameters", "StructParameters")


def local_file(base, name, extensions):
    if (not isinstance(name, str) or not name or ":" in name or PureWindowsPath(name).anchor
            or ".." in PureWindowsPath(name).parts):
        raise ValueError(f"Expected a relative file under {base}: {name!r}")
    path = (base / name).resolve(strict=True)
    if not path.is_relative_to(base.resolve()) or path.suffix.lower() not in extensions or not path.is_file():
        raise ValueError(f"Unexpected file or path outside {base}: {name!r}")
    return path


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def parameters(table):
    """Merge split CB records only when offsets, sizes and named fields agree."""
    if not isinstance(table, dict) or not any(k.endswith("Parameters") for k in table):
        raise ValueError("Expected one Ruri Parameters table; for a complete metadata.json select a variant")
    result, buffers = {}, {}
    for key, value in table.items():
        if key in ("DebugName", "UsedMaterials"):
            continue
        if not key.endswith("Parameters"):
            result[key] = value
            continue
        if not isinstance(value, list):
            raise ValueError(f"Invalid {key}")
        rows = [{k: v for k, v in row.items() if k != "NameIndex" or not row.get("Name")} for row in value]
        if key != "ConstantBufferParameters":
            result[key] = sorted(rows, key=canonical)
            continue
        for row in rows:
            name = row["Name"]
            block = buffers.setdefault(name, dict(Name=name, Size=row["Size"], **{k: [] for k in FIELDS}))
            if block["Size"] != row["Size"]:
                raise ValueError(f"Conflicting sizes for {name}")
            for kind in FIELDS:
                for member in row.get(kind, []):
                    field = {k: v for k, v in member.items() if k != "NameIndex" or not member.get("Name")}
                    if field in block[kind]:
                        continue
                    if any(old["Index"] == field["Index"] or old["Name"] == field["Name"]
                           for col in FIELDS for old in block[col]):
                        raise ValueError(f"Conflicting field in {name} at byte {field['Index']}")
                    block[kind].append(field)
    for block in buffers.values():
        for col in FIELDS:
            block[col].sort(key=lambda member: member["Index"])
    result["ConstantBufferParameters"] = sorted(buffers.values(), key=lambda b: b["Name"])
    return result


def variant(doc, entry, stage):
    if "ParsedForm" not in doc:
        if "variant" in entry:
            raise ValueError("variant requires a full Unity metadata.json")
        return parameters(doc)
    # The same blob index can occur in different passes with different name tables.
    v = entry.get("variant", {})
    if not all(type(v.get(k)) is int and v[k] >= 0 for k in ("subShader", "pass", "blob", "parameterBlob")):
        raise ValueError("Provide variant: subShader, pass, blob and parameterBlob for Unity metadata.json")
    form = doc["ParsedForm"]
    p = form["SubShaders"][v["subShader"]]["Passes"][v["pass"]]
    subs = p["Prog" + STAGE_KEYS[stage]]["SubPrograms"]
    matches = [s for s in subs if s["BlobIndex"] == v["blob"] and s["ParameterBlobIndex"] == v["parameterBlob"]
               and ("keywords" not in v or [form["KeywordNames"][i] for i in s["KeywordIndices"]] == v["keywords"])]
    layouts = [parameters(s["Parameters"]) for s in matches]
    if not layouts or any(t != layouts[0] for t in layouts):
        raise ValueError(f"No unique {stage} layout for {v}; check pass, blob, parameter blob and keywords")
    return layouts[0]


def load_index(path, programs):
    """Read only matching metadata, one potentially large asset at a time."""
    if path.is_dir() and (path / "shader-symbols.json").is_file():
        path = path / "shader-symbols.json"
    if path.is_dir():
        base = path
        entries = []
        for meta in sorted(base.rglob("*.metadata.json")):
            for ext in (".bin", ".dxbc", ".dxil"):
                binary = meta.with_suffix("").with_suffix(ext)
                if binary.is_file():
                    entries.append(dict(binary=str(binary.relative_to(base)), metadata=str(meta.relative_to(base))))
    else:
        base, entries = path.parent, read_json(path).get("programs")
    if not isinstance(entries, list) or not entries:
        raise ValueError("Use shader-symbols.json with programs, or matching *.bin + *.metadata.json pairs; "
                         "Unity metadata.json alone does not identify captured bytecode")
    selected, result = defaultdict(list), defaultdict(list)
    for entry in entries:
        binary = local_file(base, entry["binary"], (".bin", ".dxbc", ".dxil"))
        blob = binary.read_bytes()
        if blob not in programs:
            continue
        meta = local_file(base, entry["metadata"], (".json",))
        peer = entry.get("with")
        companion = local_file(base, peer, (".bin", ".dxbc", ".dxil")).read_bytes() if peer else None
        selected[meta].append((blob, companion, entry))
    for meta, group in selected.items():
        doc = read_json(meta)
        for blob, companion, entry in group:
            stage = inspect_program(blob)["stage"]
            try:
                table = variant(doc, entry, stage)
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                raise ValueError(f"{meta.name} ({stage}): {exc}") from exc
            result[blob].append((companion, table))
    return result


def resolve(candidates, draws):
    """A single stage/SID is pooled. Never pick one draw's conflicting layout for all."""
    layouts = []
    for other_stages in draws:
        matches = [table for peer, table in candidates if peer is None or peer in other_stages]
        if not matches:
            return None, "no bytecode match"
        layouts.extend(matches)
    if any(t != layouts[0] for t in layouts):
        return None, "ambiguous symbol layouts"
    if not any(v for k, v in layouts[0].items() if k.endswith("Parameters")):
        return None, "no named bindings"
    return layouts[0], None
