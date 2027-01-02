"""Bounded source navigation for line-oriented HLSL, not an evaluator."""
from collections import defaultdict
from itertools import islice
import re

from assist import masked_source, repetitions


OUTPUT = re.compile(r"^\s*(?:gl_Position|gl_FragDepth|SV_(?:Target|Depth|Coverage|StencilRef)\w*)(?:\.\w+)?\s*=", re.I)
ACCESS = re.compile(r"\.\s*(?:Sample|Gather|Load|Store|Interlocked)\w*\s*\(")
EXIT = re.compile(r"\b(?:return|clip|discard|Interlocked\w*)\b")
INDEX_WRITE = re.compile(r"\b\w+\s*\[[^;]+\]\s*(?:\.\w+\s*)?[-+*/&|^]?=(?!=)")
BITS = re.compile(r"\b(?:asfloat|asuint|asint|f16tof32|f32tof16)\s*\(|<<|>>")
CONTROL = re.compile(r"^(?:if|else|for|while|switch|do|case|default)\b")
WRITE = re.compile(r"^(?:(?:precise|const|static|uniform)\s+)*(?:\w+\s+)?(\w+)"
                   r"(?:\.\w+|\[[^]]+\])*\s*[-+*/&|^]?=(?!=)")
TOKEN = re.compile(r"(?<!\.)\b[A-Za-z_]\w*\b")
LIMIT = 384


def spans(numbers):
    ranges = []
    for n in sorted(numbers):
        if ranges and n == ranges[-1][1] + 1:
            ranges[-1][1] = n
        else:
            ranges.append([n, n])
    return ranges


def line_list(numbers):
    return ",".join(str(a) if a == b else f"{a}-{b}" for a, b in spans(numbers))


def _index(lines):
    # Retain every preceding assignment, including the untaken arm and partial writes.
    # Branch choice, dynamic subscripts and helper bodies must be checked in the original.
    definitions = defaultdict(list)
    reads = defaultdict(list)
    dependencies = defaultdict(set)
    guards, pending, closed, block = [], None, None, None
    roots, controls, uncertain, precise = set(), set(), set(), set()
    for n, line in enumerate(lines, 1):
        s = line.strip()
        if not s:
            continue
        if re.search(r"\bprecise\b", s):
            precise.add(n)
        if OUTPUT.match(s) or ACCESS.search(s) or EXIT.search(s) or INDEX_WRITE.search(s):
            roots.add(n)
        if s.startswith("}"):
            closed = guards.pop() if guards else None
            block = None
            s = s[1:].strip()
        if not s:
            continue
        if s.startswith("cbuffer "):
            block = n
        if block and re.search(r":\s*packoffset\b", s):
            field = re.match(r"\w+\s+(\w+)", s)
            if field:
                definitions[field[1]].append(n)
                dependencies[n].add(block)
        reg = re.search(r"\b(\w+)(?:\[[^\]]*\])?\s*:\s*register\s*\(", s)
        if reg:
            definitions[reg[1]].append(n)
        dependencies[n].update(g for g in guards if g)
        if CONTROL.match(s):
            controls.add(n)
            if s.startswith("else") and closed:
                dependencies[n].add(closed)
            pending = n
            if not s.startswith(("if", "else")):
                uncertain.add(n)
        if "{" in s:
            guards.append(pending)
            pending = None
        elif pending and n != pending:
            dependencies[n].add(pending)
            closed, pending = pending, None
        if re.search(r"\[\s*(?!\d+u?\s*\])\w+", s):
            uncertain.add(n)
        match = WRITE.match(s)
        names = set(TOKEN.findall(s))
        for name in names:
            if name not in definitions:
                continue
            previous = definitions[name]
            if len(previous) > 1:
                uncertain.add(n)
            # Freeze the prefix, not a copy of every earlier write on every line.
            reads[n].append((previous, len(previous)))
        if match:
            definitions[match[1]].append(n)

    def producers(n):
        yield from dependencies[n]
        for previous, count in reads[n]:
            yield from islice(previous, count)

    return roots, producers, controls, uncertain, precise


def _hint_lines(hints, selected, roots, *, lang="en"):
    """Prioritize requested lines, then the most compact groups. Never displace evidence."""
    rows = []
    names = {}
    for hint in hints:
        start = hint["start"]
        members = set(range(start, start + len(hint["lines"])))
        if "sameAs" in hint:
            prior = hint["sameAs"]
            if prior["line"] not in selected:
                continue
            ref = f"L{prior['line']} {prior['name']}"
            original = f"与 {ref} 同式"
            body = original if lang == "zh" else f"same as {ref}"
            # A longer translation must not change which 12 candidates are shown.
            cost = len(original)
        else:
            body = hint["declaration"]
            cost = len(body)
            names[f"lanes_L{start}"] = f"float{len(members)}({', '.join(hint['outputs'])})"
        if not members <= selected or cost > 320:
            continue
        saved = sum(map(len, hint["lines"])) - cost
        message = f"  L{line_list(members)} · {', '.join(hint['outputs'])} ← {body}"
        rows.append((not members.intersection(roots), -saved, start, message))
    if rows:
        yield ("Parallel lanes and repeated expressions (source order; verify each candidate)"
               if lang == "en" else "并行分量 / 同式候选（按原行顺序，须逐项核对）")
        shown = sorted(rows)[:12]
        for _, _, start, message in sorted(shown, key=lambda row: row[2]):
            # A producer may be outside the slice or below the hint budget.
            names.pop(f"lanes_L{start}", None)
            yield re.sub(r"\blanes_L\d+\b", lambda m: names.get(m[0], m[0]), message)


def slice_text(source, *, lines=None, depth=10, kind="raw", hints=None, lang="en"):
    def tr(en, zh):
        return zh if lang == "zh" else en

    original = source.splitlines()
    code = masked_source(source).splitlines()
    roots, producers, controls, uncertain, precise = _index(code)
    if lines is not None:
        roots = set(lines)
        if not roots or min(roots) < 1 or max(roots) > len(original):
            raise ValueError(f"Select {kind} lines between 1 and {len(original)}")
    elif len(original) <= 60:
        roots.update(range(1, len(original)+1))
    if not roots:
        return tr(f"{kind}: No single-line write or sample recognized. Check the full source ({len(original)} lines).\n",
                  f"{kind}: 未识别逐行写出或采样；请直接核对完整原稿（{len(original)} 行）。\n")
    selected = set()
    # Trace producers first. Neighbouring lines are context, not new dependency roots.
    frontier = roots
    for _ in range(depth + 1):
        selected.update(sorted(frontier)[:LIMIT - len(selected)])
        if len(selected) == LIMIT:
            break
        following = {d for i in frontier for d in producers(i)}
        frontier = following - selected
        if not frontier:
            break
    cut = (roots | {d for i in selected for d in producers(i)}) - selected
    context = {i + k for i in roots for k in (-2, -1, 1, 2) if 1 <= i+k <= len(original)}
    selected.update(sorted(context - selected)[:LIMIT - len(selected)])
    header = [
        tr(f"{kind} · {len(selected)}/{len(original)} source lines · depth {depth} · navigation only, not an execution trace",
           f"{kind} · 原行 {len(selected)}/{len(original)} · 回溯 {depth} 层 · 仅定位，不判定执行路径"),
        tr("Check conditions, helpers, loops, and multiline expressions in the source. Omitted code may still run.",
           "按原稿核对条件、辅助函数、循环和跨行表达式。不要从片段推断其余代码未执行。"),
    ]
    omitted = {n for n, s in enumerate(code, 1) if s.strip() and n not in selected}
    if omitted:
        header.append(tr(f"Omitted source lines: {len(omitted)}. Check the original. First 20 omitted ranges: ",
                         f"片外仍有 {len(omitted)} 行代码，须查原稿。未展示区间（前 20 段）：")
                      + ",".join(f"{a}-{b}" if a != b else str(a) for a, b in spans(omitted)[:20]))
    # Line lists use the same syntax as parts.json. They are navigation aids, not signed checks.
    for label, group in (
        (tr("Selected", "选定"), roots if lines is not None else set()),
        (tr("Inputs / resource access", "输入 / 资源访问"),
         {i for i in selected if ACCESS.search(code[i-1]) or ": register(" in code[i-1]}),
        (tr("precise (preserve precision)", "precise（保留精度）"), precise),
        (tr("Bit casts / shifts", "位解释 / 移位"), {i for i in selected if BITS.search(code[i-1])}),
        (tr("Conditions / discards", "条件 / 丢弃"),
         controls | {i for i in selected if re.search(r"\b(?:clip|discard)\b", code[i-1])}),
        (tr("Writes", "写出"), {i for i in selected if OUTPUT.match(code[i-1]) or INDEX_WRITE.search(code[i-1])
                              or re.search(r"\b(?:return|Interlocked\w*)\b", code[i-1])}),
        (tr("Check multiple assignments, dynamic indices, and control flow", "多次赋值 / 动态下标 / 控制流需核对"), uncertain),
    ):
        if group & selected:
            header.append(f"{label}: {line_list(group & selected)}")
    if precise - selected:
        header.append(tr(f"Additional lines with precise: {len(precise - selected)}. Check the cited math in the source.",
                         f"片外另有 {len(precise - selected)} 行 precise，按所引计算回原稿核对。"))
    if cut or len(selected) == LIMIT:
        missing = line_list(sorted(cut)[:20]) or tr("see source", "见原稿")
        header.append(tr(f"Slice limit reached. Check the source or use --lines. Unexpanded roots or definitions: {missing}",
                         f"范围受限，回原稿或用 --lines 续查。未展开的入口或定义：{missing}"))
    header.extend(_hint_lines(repetitions(source) if hints is None else hints, selected, roots, lang=lang))
    return "\n".join(header + [f"L{n} {original[n-1]}" for n in sorted(selected)]) + "\n"
