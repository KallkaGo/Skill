"""Local editing aids, never a substitute for a reviewed shader."""
from __future__ import annotations

from collections import ChainMap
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


def _block(layout, index, named, capacity, lang):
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
            note = ("行列方向未定，暂按连续寄存器索引。" if lang == "zh" else
                    "matrix orientation unknown; index consecutive registers for now.")
            lines.append(f"    // {name}: float4x4 {note}")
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


def scaffold(raw: str, named: str | None, layout: dict | None, *, lang="en") -> str:
    """Return declarations only. A mismatch keeps the original binding visible."""
    original = list(DECL.finditer(uncomment(raw)))
    if not original:
        return ""
    output = []
    if len(original) != sum(bindings(raw).values()):
        output.append("// 存在未解析的绑定，请从原稿补齐。" if lang == "zh" else
                      "// Some bindings could not be parsed. Complete them from the original source.")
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
                body, fields = _block(layout, int(key[0][1:]), dst, 16 * int(storage[1] or 1), lang)
            elif key[0][0] == "t":
                resources = layout.get("TextureParameters", []) + layout.get("BufferParameters", [])
                _check([v["Name"] for v in resources if _number(v["Index"]) == int(key[0][1:])] == [name])
            names = [name, *fields]
            _check(not used.intersection(names) and len(set(names)) == len(names))
            used.update(names)
            output.append(f"{src['type']} {name}{src['array']}{src['slot']}{body}")
        except (KeyError, IndexError, ValueError, TypeError, AttributeError):
            note = ("// 布局冲突或格式不支持，保留原声明。" if lang == "zh" else
                    "// Layout mismatch or unsupported format. Original declaration retained.")
            output.extend([note, src[0]])
    return "\n".join(output) + "\n"


# Ruri emits one statement per line. Restrict suggestions to a typed, pure subset.
FLOAT = re.compile(
    r"(?P<qual>static |precise )?float(?P<width>[234]?) (?P<name>[A-Za-z_]\w*)"
    r"(?:\[(?P<count>\d{1,8})u?\])?(?: : packoffset\(c\d+(?:\.[xyzw])?\)| = (?P<rhs>[^;]+))?;", re.ASCII)
ATOM = re.compile(
    r"(?P<number>\d+(?:\.\d+)?(?:[eE][-+]?\d+)?[fF])|"
    r"(?P<name>[A-Za-z_]\w*)(?:\[(?P<index>\d{1,8})u?\])?(?:\.(?P<lane>[xyzw]))?|"
    r"(?P<op>[()+*/-])", re.ASCII)


def masked_source(source):
    return re.sub(r"//[^\n]*|/\*.*?\*/", lambda m: re.sub(r"[^\r\n]", " ", m[0]), source, flags=re.S)


def _formula(rhs, symbols):
    """Validate arithmetic without evaluating or re-associating it; retain exact token spans."""
    shape, reads, tokens = [], set(), []
    pos = depth = 0
    operand = True
    while pos < len(rhs):
        if rhs[pos].isspace():
            pos += 1
            continue
        token = ATOM.match(rhs, pos)
        if not token or rhs.startswith(("++", "--"), pos):
            return
        op, name = token["op"], token["name"]
        if op:
            if operand and op == "(":
                depth += 1
            elif not operand and op == ")" and depth:
                depth -= 1
            elif not operand and op in "+-*/":
                operand = True
            elif not (operand and op == "-"):
                return
            shape.append(op)
        else:
            if not operand:
                return
            operand = False
            if name:
                decl = symbols.get(name)
                if not decl or bool(decl["count"]) != bool(token["index"]):
                    return
                if token["index"] and int(token["index"]) >= int(decl["count"]):
                    return
                lane = token["lane"]
                if bool(lane) != bool(decl["width"]) or lane and "xyzw".index(lane) >= int(decl["width"]):
                    return
                reads.add(name)
                # Scalar values may vary, but a swizzle must use exactly the same vector and index.
                shape.append(token[0][:-1] if lane else None)
            else:
                shape.append(token[0])
        tokens.append(token)
        pos = token.end()
    if not operand and depth == 0 and reads:
        return shape, reads, tokens


def _pack(group, packed):
    first, decl, _ = group[0]
    width = len(group)
    rhs, pos, chunks = decl["rhs"], 0, []
    for column in zip(*(row[2] for row in group)):
        token = column[0]
        values = tuple(t[0] for t in column)
        if len(set(values)) == 1:
            continue
        if token["lane"]:
            value = token[0][:-1] + "".join(t["lane"] for t in column)
        else:
            value = packed.get(values, f"float{width}({', '.join(values)})")
        chunks.extend((rhs[pos:token.start()], value))
        pos = token.end()
    outputs = tuple(row[1]["name"] for row in group)
    name = f"lanes_L{first}"
    packed[outputs] = name
    expression = "".join(chunks) + rhs[pos:]
    return dict(start=first, outputs=list(outputs),
                declaration=f"{decl['qual'] or ''}float{width} {name} = {expression};")


def repetitions(raw: str) -> list[dict]:
    """Vector and exact repeated-expression hints, never edits. Stop at unknown statements."""
    lines = raw.splitlines()
    code = masked_source(raw)
    if re.search(r"#|/\*|\\|\blanes_L\d+\b", code):
        return []
    symbols = ChainMap({})
    hints, group, packed, seen = [], [], {}, {}
    previous, active, shape = ";", False, None

    def flush():
        if len(group) > 1 and (len(group[0][2]) > 1 or group[0][2][0]["lane"]):
            hint = _pack(group, packed)
            hint["lines"] = [lines[n-1].strip() for n, _, _ in group]
            hints.append(hint)
        group.clear()

    for n, line in enumerate(code.splitlines(), 1):
        s = line.strip()
        if not s:
            continue
        prior, previous = previous, s
        if s == "{":
            if len(symbols.maps) > 64:
                return []
            if len(symbols.maps) == 1:
                active = bool(re.fullmatch(r"void \w+\(\)", prior))
            symbols = symbols.new_child()
        elif s in ("}", "};"):
            if len(symbols.maps) == 1:
                return []
            symbols = symbols.parents
            if len(symbols.maps) == 1:
                active = False
        elif s == "for (;;)":
            # Empty header: no induction variable can shadow an outer float.
            pass
        elif "{" in s or "}" in s or s.count(";") > 1 or re.search(r"\bfor\s*\(", s):
            return []
        decl = FLOAT.fullmatch(s)
        formula = None
        if decl and prior.endswith((";", "{", "}")):
            name = decl["name"]
            if (active and not decl["width"] and not decl["count"] and decl["qual"] != "static "
                    and decl["rhs"] and len(s) <= 512 and name not in symbols):
                formula = _formula(decl["rhs"], symbols)
            scope = symbols.maps[-1] if ": packoffset(" in s else symbols.maps[0]
            scope[name] = decl
        elif active:
            # An unrecognised declaration can hide a known float. Do not borrow its outer type.
            shadow = re.match(r"(?:\w+\s+)+(\w+)\s*([\[=;,])", s)
            if shadow:
                if shadow[2] == ",":
                    return []
                symbols[shadow[1]] = None
        if not formula:
            flush()
            packed.clear()
            seen.clear()
            continue
        pattern, reads, tokens = formula
        key = decl["qual"], tuple(t[0] for t in tokens)
        if key in seen:
            flush()
            hints.append(dict(start=n, lines=[lines[n-1].strip()], outputs=[name], sameAs=seen[key]))
            continue
        seen[key] = dict(line=n, name=name)
        if (shape != (decl["qual"], pattern) or len(group) == 4
                or group and (group[-1][0] != n-1 or any(d["name"] in reads for _, d, _ in group))):
            flush()
        shape = decl["qual"], pattern
        group.append((n, decl, tokens))
    flush()
    return hints if len(symbols.maps) == 1 else []
