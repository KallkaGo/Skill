"""Local editing aids, never a substitute for a reviewed shader."""
from __future__ import annotations

import re

from review import bindings, uncomment


# Parse Ruri declarations, not arbitrary HLSL. Always take slot and space from raw.
DECL = re.compile(
    r"^[ \t]*(?P<type>\w+(?:<[^;{}\n]+>)?)\s+(?P<name>[A-Za-z_]\w*)(?P<array>(?:\[\w*\])*)"
    r"(?P<slot>\s*:\s*register\s*\(\s*(?P<reg>[btsu]\d+)(?:\s*,\s*space(?P<space>\d+))?\s*\))"
    r"(?:(?P<body>\s*\{[^{}]*\})[ \t]*;?|\s*;)", re.M | re.ASCII)
FIELD = re.compile(
    r"(?:(row_major|column_major)\s+)?(\w+)\s+(\w+)(?:\[(\d+)u?\])?"
    r"\s*:\s*packoffset\(c(\d+)(?:\.([xyzw]))?\)\s*;")


def _check(condition):
    if not condition:
        raise ValueError


def _number(value):
    _check(type(value) is int and 0 <= value <= 65536)
    return value


def _block(layout, index, named, capacity):
    binding, = [b for b in layout["BufferBindingParameters"] if _number(b["Index"]) == index]
    block, = [b for b in layout["ConstantBufferParameters"] if b["Name"] == binding["Name"]]
    _check(named["name"] == "type_" + block["Name"].removeprefix("$")
           and not block.get("StructParameters") and _number(binding.get("ArraySize", 0)) <= 1)
    known = {}
    _check(re.fullmatch(r"\s*\{\s*\}", FIELD.sub("", named["body"])))
    for major, typ, name, count, reg, lane in FIELD.findall(named["body"]):
        _check(name not in known)
        known[name] = (typ, int(count or 0), int(reg)*16 + "xyzw".index(lane or "x")*4, major)

    unstructured = len(known) == 1 and next(iter(known)).endswith("_Unstructured")
    members = [(f, key == "MatrixParameters") for key in ("VectorParameters", "MatrixParameters")
               for f in block.get(key, [])]
    _check(members)
    end, lines, names = 0, [], []
    for f, matrix in sorted(members, key=lambda pair: pair[0]["Index"]):
        offset, count = _number(f["Index"]), _number(f["ArraySize"])
        name = f["Name"]
        _check(re.fullmatch(r"[A-Za-z_]\w*", name, re.ASCII) and name not in
               {"float", "int", "uint", "void", "struct", "register", "cbuffer", "main"})
        names.append(name)
        base = {"Float": "float", "Int": "int", "UInt": "uint"}[f["Type"]]
        rows = _number(f["RowCount"] if matrix else f["Dim"])
        cols = _number(f.get("ColumnCount", 1))
        _check(1 <= rows <= 4 and 1 <= cols <= 4 and f.get("RowCount", rows) == rows
               and f.get("IsMatrix", matrix) is matrix and (matrix or cols == 1))
        typ = base + (f"{rows}x{cols}" if matrix else str(rows) if rows > 1 else "")
        major = ""
        if not unstructured:
            _check(known[name][:3] == (typ, count, offset))
            major = known[name][3]
            _check(bool(major) == matrix)
        reg, lane = divmod(offset, 16)
        _check(offset >= end and lane % 4 == 0 and (lane == 0 if matrix or count else lane+4*rows <= 16))
        if matrix and not major:
            # Unstructured globals prove storage, not whether M[i] denotes register i.
            _check(rows == cols == 4 and not count)
            lines.append(f"    // {name}: float4x4 行列方向未定，暂按连续寄存器索引。")
            typ, count = "float4", 4
        elif matrix:
            typ = major + " " + typ
        stride = (rows if major == "row_major" else cols) if major else 1
        end = offset + (16*stride*max(count, 1) if matrix or count else 4*rows)
        _check(end <= min(_number(block["Size"]), capacity))
        suffix = f"[{count}]" if count else ""
        channel = "." + "xyzw"[lane//4] if lane else ""
        lines.append(f"    {typ} {name}{suffix} : packoffset(c{reg}{channel});")
    return "\n{\n" + "\n".join(lines) + "\n};", names


def scaffold(raw: str, named: str | None, layout: dict | None) -> str:
    """Return declarations only. A mismatch keeps the original binding visible."""
    original = list(DECL.finditer(uncomment(raw)))
    if not original:
        return ""
    output = []
    if len(original) != sum(bindings(raw).values()):
        output.append("// 存在未解析的绑定，请从原稿补齐。")
    if not named or not layout or bindings(raw) != bindings(named):
        return "\n".join(output + [m[0] for m in original]) + "\n"
    pairs = {(m["reg"], m["space"] or "0"): m for m in DECL.finditer(uncomment(named))}
    used = {m["name"] for m in original}
    used.update(f[2] for m in original for f in FIELD.findall(m["body"] or ""))
    for src in original:
        try:
            key = src["reg"], src["space"] or "0"
            dst = pairs[key]
            _check(len(pairs) == len(original) and src["type"] == dst["type"]
                   and src["array"] == dst["array"] and bool(src["body"]) == bool(dst["body"]))
            name = dst["name"]
            body, fields = ";", []
            if src["body"]:
                storage = re.fullmatch(r"\s*\{\s*float4 \w+(?:\[(\d+)u?\])? : packoffset\(c0\);\s*\}", src["body"])
                _check(src["type"] == "cbuffer" and key[0][0] == "b" and storage)
                body, fields = _block(layout, int(key[0][1:]), dst, 16 * int(storage[1] or 1))
            elif key[0][0] == "t":
                resources = layout.get("TextureParameters", []) + layout.get("BufferParameters", [])
                _check([v["Name"] for v in resources if _number(v["Index"]) == int(key[0][1:])] == [name])
            names = [name, *fields]
            _check(not used.intersection(names) and len(set(names)) == len(names))
            used.update(names)
            output.append(f"{src['type']} {name}{src['array']}{src['slot']}{body}")
        except (KeyError, IndexError, ValueError, TypeError, AttributeError):
            output.extend(["// 布局冲突或格式不支持，保留原声明。", src[0]])
    return "\n".join(output) + "\n"


SCALAR = re.compile(r"((?:precise\s+)?(?:float|half|int|uint))\s+(\w+)\s*=\s*(.+);")
COMPONENT = re.compile(r"\.[xyzw]\b")
PRODUCT = re.compile(r"(_\d+)\s*\*\s*(_\d+|[0-9.]+(?:e[-+]?\d+)?f)")


def repetitions(raw: str) -> list[dict]:
    """Adjacent scalar candidates only; keep exact operands and precision for review."""
    hints, previous, group, operands, outputs, inputs = [], None, [], set(), set(), []
    for number, line in enumerate(raw.splitlines(), 1):
        match = SCALAR.fullmatch(line.strip()) if len(line) <= 320 else None
        rhs = match[3] if match else ""
        product = PRODUCT.fullmatch(rhs) if match and match[1].endswith("float") else None
        if product:
            pattern = match[1], "*", product[2]
        elif COMPONENT.search(rhs) and re.search(r"[+*/-]|\b(?:mad|min|max|lerp)\(", rhs):
            pattern = match[1], COMPONENT.sub(".?", rhs)
        else:
            previous = None
            continue
        if (previous == pattern and rhs not in operands and len(group) < 4
                and not outputs.intersection(re.findall(r"\b\w+\b", rhs))):
            group.append(line.strip())
            operands.add(rhs)
            outputs.add(match[2])
            if len(group) == 2:
                hints.append(dict(start=number-1, lines=group))
            if product:
                inputs.append(product[1])
                n = len(inputs)
                hints[-1]["declaration"] = f"{match[1]}{n} scaled = float{n}({', '.join(inputs)}) * {product[2]};"
        else:
            if len(hints) == 12:
                break
            group = [line.strip()]
            operands, outputs = {rhs}, {match[2]}
            inputs = [product[1]] if product else []
        previous = pattern
    return hints
