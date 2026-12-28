"""Assemble explicitly authored and selected sections against the target sources."""
from __future__ import annotations

import re

from assist import DECL
import review


def _source(text):
    # Keep original line numbers and never quote commented-out code.
    masked = re.sub(r"//[^\n]*|/\*.*?\*/", lambda m: "\n" * m[0].count("\n"), text, flags=re.S)
    return text.splitlines(), masked.splitlines()


def _citations(ranges, source, kind):
    if isinstance(ranges, str):
        pairs = []
        for token in ranges.split(","):
            match = re.fullmatch(r"\s*([1-9][0-9]*)(?:-([1-9][0-9]*))?\s*", token)
            if not match:
                raise ValueError(f"Expected {kind} line ranges such as 12,18-20")
            pairs.append([int(match[1]), int(match[2] or match[1])])
        ranges = pairs
    if not isinstance(ranges, list) or not ranges:
        raise ValueError(f"Expected {kind} ranges [[first, last], ...]")
    lines, code = source
    result = []
    for pair in ranges:
        review.checked_span(pair, lines)
        start, end = pair
        quote = None
        for original, line in zip(lines[start-1:end], code[start-1:end]):
            s = line.strip()
            if not re.search(r"[A-Za-z_]", s) or s in ("else", "return;") or s not in original:
                continue
            quote = quote or s
            if re.search(r"=|:\s*register\b|\b(?:return|if|discard)\b", s):
                quote = s
                break
        if not quote:
            raise ValueError(f"No quotable {kind} expression at L{start}–{end}")
        result.append([start, end, quote])
    return result


def _declarations(source):
    text = "\n".join(source[1])
    ranges = []
    for match in DECL.finditer(text):
        start = text.count("\n", 0, match.start()) + 1
        end = start + match[0].count("\n")
        if ranges and start == ranges[-1][1] + 1:
            ranges[-1][1] = end
        else:
            ranges.append([start, end])
    return ranges


def assemble(parts: dict, raw: str, named: str | None, offers: list[dict], bindings: str) -> tuple[str, dict]:
    if not isinstance(parts, dict) or not isinstance(parts.get("sections"), list) or not parts["sections"]:
        raise ValueError("Expected a nonempty sections array")
    if not isinstance(parts.get("checks"), dict):
        raise ValueError("Expected review checks")
    sources = {"raw": _source(raw)}
    if named is not None:
        sources["named"] = _source(named)
    sections, blocks = [], []
    selected, needed = set(), set()
    start = 1
    for i, part in enumerate(parts["sections"], 1):
        if not isinstance(part, dict):
            raise ValueError(f"Expected a section object at {i}")
        if "reuse" in part:
            index = part["reuse"]
            if len(part) != 1 or type(index) is not int or not 1 <= index <= len(offers):
                raise ValueError(f"Section {i}: expected only a valid 1-based reuse index")
            part = offers[index-1]
            code = part["code"]
            if code in selected:
                raise ValueError(f"Duplicate section imported at reuse index {index}")
            selected.add(code)
            needed.update(part["dependencies"])
        else:
            key = "bindings" if "bindings" in part else "code"
            if set(part) == {"title", "bindings"}:
                part = dict(part, **{k: _declarations(s) for k, s in sources.items()})
            if set(part) != {"title", key, *sources}:
                raise ValueError(f"Section {i}: expected title, {key} and {', '.join(sources)} ranges")
            if key == "bindings":
                if part[key] is not True or bindings in selected:
                    raise ValueError("Use bindings: true only once")
                if review.bindings(bindings) != review.bindings(raw):
                    raise ValueError("Supply explicit code for the unresolved bindings")
                selected.add(bindings)
                code = bindings
            else:
                code = part[key]
        if not isinstance(code, str) or not review.uncomment(code).strip():
            raise ValueError(f"Section {i}: empty HLSL")
        lines = code.splitlines()
        first = next(j for j, line in enumerate(lines) if line.strip())
        while not lines[-1].strip():
            lines.pop()
        block = "\n".join(lines[first:])
        end = start + block.count("\n")
        section = dict(title=part["title"], span=[start, end])
        for kind, source in sources.items():
            section[kind] = _citations(part.get(kind), source, kind)
        blocks.append(block)
        sections.append(section)
        start = end + 2

    text = "\n\n".join(blocks) + "\n"
    if len(blocks) == 1 and "bindings" in parts["sections"][0]:
        raise ValueError("Declarations alone are not a reconstruction")
    if needed:
        defined = re.findall(r"\b\w+\s+(\w+)\s*\([^;{}]*\)\s*(?::\s*\w+\s*)?\{",
                             review.uncomment(text))
        missing = needed.difference(defined)
        if missing:
            raise ValueError("Missing helper definitions: " + ", ".join(sorted(missing)))
    result = dict(parts, sections=sections)
    review.validate(raw, named, text, result)
    return text, result
