"""Structural checks for Codex-authored HLSL. Never execute code from a review."""
from collections import Counter
import math
import re


CHECKS = ("inputs", "math", "branches", "outputs")


def static_review(review):
    """An allowlist keeps samples, per-draw notes and other local fields out of the shared cache."""
    return dict(scope=review["scope"], focus=review.get("focus", 1),
                checks={k: review["checks"][k] for k in CHECKS},
                sections=[{k: s[k] for k in ("title", "span", "raw", "named") if k in s} for s in review["sections"]])


def uncomment(text):
    return re.sub(r"//[^\n]*|/\*.*?\*/", "", text, flags=re.S)


def bindings(text):
    return Counter((reg.lower(), space or "0") for reg, space in re.findall(
        r"\bregister\s*\(\s*([buts]\d+)\s*(?:,\s*space(\d+))?\s*\)", uncomment(text), re.I))


def check_interface(raw, text):
    if not text.strip() or bindings(raw) != bindings(text):
        raise ValueError("Register or register space differs from raw HLSL")
    for label, pattern in (
        ("output semantic", r":\s*(SV_(?:Target\d*|Depth\w*|Position|Coverage|StencilRef))\b"),
        ("resource operation", r"\.\s*((?:Sample|Gather|Load|Store)\w*)\s*\("),
    ):
        def seen(code):
            return {"sv_target" if s.lower() == "sv_target0" else s.lower()
                    for s in re.findall(pattern, uncomment(code), re.I)}
        if seen(raw) != seen(text):
            raise ValueError(f"Different {label}: {seen(raw) ^ seen(text)}")


def checked_span(pair, lines):
    if not (isinstance(pair, list) and len(pair) == 2 and all(type(x) is int for x in pair)
            and 1 <= pair[0] <= pair[1] <= len(lines)):
        raise ValueError(f"Invalid line range {pair!r} (1–{len(lines)})")
    return "\n".join(lines[pair[0]-1:pair[1]])


def anchors(refs, source, kind):
    if not source or not isinstance(refs, list) or not refs:
        raise ValueError(f"Missing {kind} HLSL or references")
    result = []
    for ref in refs:
        if not isinstance(ref, list) or len(ref) != 3 or not isinstance(ref[2], str) or not ref[2].strip():
            raise ValueError(f"Expected {kind} citation [first, last, exact expression]")
        if ref[2] not in checked_span(ref[:2], source):
            raise ValueError(f"{kind} expression missing at L{ref[0]}–{ref[1]}: {ref[2]}")
        result.append(ref[:2])
    return result


def check_samples(samples):
    """Compare supplied finite vectors, not executable scripts or capture-specific inputs."""
    if not isinstance(samples, list):
        raise ValueError("samples must be a list of numerical comparisons")
    for sample in samples:
        a, b = sample["original"], sample["readable"]
        tol = sample.get("absoluteTolerance", 0)
        if (not isinstance(a, list) or not a or not isinstance(b, list) or len(a) != len(b)
                or not all(type(x) in (int, float) and math.isfinite(x) for x in [*a, *b, tol]) or tol < 0):
            raise ValueError("Expected equal-length finite vectors and a nonnegative absoluteTolerance")
        if any(abs(x-y) > tol for x, y in zip(a, b)):
            raise ValueError(f"Numerical comparison failed (absoluteTolerance={tol})")


def validate(raw, named, text, review):
    """Return only presentation data. Draw observations and sample values stay local."""
    scope = review.get("scope")
    if scope not in ("key", "full"):
        raise ValueError("review.scope must be key or full")
    checks = review.get("checks", {})
    for key in CHECKS:
        if not isinstance(checks.get(key), str) or not checks[key].strip():
            raise ValueError(f"Describe the {key} check in review.json")
    code = uncomment(text).strip()
    if (not code or code in (uncomment(raw).strip(), uncomment(named or "").strip())
            or re.search(r"#\s*include\b|\.{3}|…|\b(?:TODO|FIXME)\b|^\s*(?:[vpgdhc]s_\d_\d|target triple)\b", code, re.M)):
        raise ValueError("Expected self-contained, reorganized HLSL, not the original, includes or placeholders")
    if scope == "full":
        if not re.search(r"\bmain\s*\(", code):
            raise ValueError("A full reconstruction needs main and the complete interface")
        check_interface(raw, code)
    lines = text.splitlines()
    raw_lines, named_lines = raw.splitlines(), (named or "").splitlines()
    sections, end = [], 0
    for item in review["sections"]:
        span, title = item["span"], item["title"]
        segment = checked_span(span, lines)
        if (not isinstance(title, str) or not title.strip() or not segment.strip() or span[0] <= end
                or any(line.strip() for line in lines[end:span[0]-1])):
            raise ValueError("Give each nonempty reading line one titled section, in order")
        section = dict(span=span, title=title, raw=anchors(item.get("raw"), raw_lines, "raw"))
        if "named" in item:
            section["named"] = anchors(item["named"], named_lines, "named")
        sections.append(section)
        end = span[1]
    if not sections or any(line.strip() for line in lines[end:]):
        raise ValueError("Unreferenced lines at the end of the reading")
    focus = review.get("focus", 1)
    if type(focus) is not int or not 1 <= focus <= len(sections):
        raise ValueError("focus must select a section, starting at 1")
    quoted = "\n".join(checked_span(ref, raw_lines) for section in sections for ref in section["raw"])
    if re.search(r"\bprecise\b", raw if scope == "full" else quoted) and not re.search(r"\bprecise\b", code):
        affected = set(range(1, len(raw_lines) + 1)) if scope == "full" else {
            i for section in sections for lo, hi in section["raw"] for i in range(lo, hi+1)}
        rows = [str(i) for i in sorted(affected) if re.search(r"\bprecise\b", raw_lines[i-1])]
        raise ValueError("All precise qualifiers were lost; review the affected computations at raw L"
                         + ", L".join(rows[:8]))
    reusable = [text, *(s["title"] for s in sections), *(checks[k] for k in CHECKS)]
    if re.search(r"\b(?:E|[ERS]ID\s*[:=]?\s*)\d+\b|ResourceId::|\.rdc\b", "\n".join(reusable), re.I):
        raise ValueError("Keep event IDs, resource IDs and capture names out of reusable code and review")
    check_samples(review.get("samples", []))
    return dict(scope=scope, text=text, sections=sections, focus=focus)
