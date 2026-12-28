"""Suggest reviewed helper functions, never publish by similarity.

Whole-program hits belong to the exact bytecode cache. For a different program we align both
source listings, then relocate each independent citation. Authors must still confirm inputs,
call sites and effects, especially for values supplied from outside a cited block.
"""
from collections import Counter, defaultdict
from difflib import SequenceMatcher
import re

from assist import DECL, FIELD, scaffold
from review import check_interface, uncomment, validate


TEMP = re.compile(r"\b_[0-9]+\b")
RELATED = 0.72  # Scheduling and editing references only. Reuse always requires both alignments.
FUNCTION = re.compile(r"^\s*(?:(?:precise|static|inline)\s+)*\w+\s+(\w+)\s*\([^;{}]*\)\s*(?::\s*\w+\s*)?\{", re.M)
HEADER = re.compile(r"^(?:\w+\s+)+(\w+)\([^;{}]*\)$")
WRITE = re.compile(r"^(?:\w+\s+)*(\w+)(?:\.[xyzw]+)?\s*[-+*/]?=(?!=)")
INPUT = re.compile(r"^(?:static\s+)?(?:float|int|bool|uint|half)\d?\s+(\w+)\s*(?::\s*\w+)?;")


def features(raw):
    # Ranking only. Keep swizzles, constants and operation order in the sketch.
    lines = re.sub(r"\b_\d+_Stripped_", "_buffer_", raw)
    return Counter(line.strip() for line in TEMP.sub("_", lines).splitlines()
                   if "=" in line or "return " in line or "if (" in line or "discard" in line)


def similarity(a, b):
    total = sum(a.values()) + sum(b.values())
    return 2 * sum((a & b).values()) / total if total else 0


def symbols(raw, named, layout):
    out = {}
    for d in DECL.finditer(scaffold(raw, named, layout)):
        slot = d["reg"], d["space"] or "0"
        out[d["name"]] = slot, d["type"], d["array"]
        for field in FIELD.findall(d["body"] or ""):
            out[field[2]] = slot, field
    return out


class Listing:
    """Ruri's one-statement lines, linked to their defining writes and controlling predicates."""
    def __init__(self, text):
        aliases = {}
        for d in DECL.finditer(text):
            slot = d["reg"] + ":" + (d["space"] or "0")
            if d["body"]:
                for field in FIELD.findall(d["body"]):
                    name = field[2]
                    # Only Ruri's anonymous buffer prefix can change without changing a symbol.
                    aliases[name] = slot + ":" + str(field[:2] + field[3:]) + re.sub(r"^_\d+_Stripped_", "", name)
            else:
                name = d["name"]
                aliases[name] = slot + ":" + d["type"] + d["array"] + TEMP.sub("", name)

        self.lines, self.ids, self.deps = [], [], []
        self.supported = True
        definitions, functions, headers = defaultdict(list), {}, {}
        stack, previous, closed = [], (), ()
        tokens = []
        lines = [s.strip() for s in text.splitlines()]
        for i, line in enumerate(lines):
            if (("{" in line and line != "{") or ("}" in line and line not in ("}", "};"))
                    or (re.match(r"(if|else|for|while|do|switch)\b", line) and lines[i+1:i+2] != ["{"])):
                self.supported = False
            if line.startswith("}"):
                closed = stack.pop() if stack else ()
                if not stack and closed and closed[0] in headers:
                    signature = closed[0]
                    functions[headers[signature]] = range(signature, i + 1)
                if closed and re.match(r"(for|while|do|switch)\b", lines[closed[0]]):
                    # A changed break or case can change any iteration, even outside the citation.
                    self.deps[closed[0]].extend(range(closed[0]+1, i+1))
            if line == "{":
                stack.append(previous)
            elif line == "else":
                previous = closed + (i,)
            elif line:
                previous = (i,)
            self.deps.append([t for block in stack for t in block])
            write = WRITE.match(line) or INPUT.match(line)
            if write:
                definitions[write[1]].append(i)
            header = HEADER.fullmatch(line)
            if header:
                headers[i] = header[1]
                for name in TEMP.findall(line):
                    definitions[name].append(i)
            tokens.append(re.findall(r"\b[A-Za-z_]\w*\b", line))
            if aliases:
                line = re.sub(r"\b\w+\b", lambda m: aliases.get(m[0], m[0]), line)
            self.ids.append(TEMP.findall(line))
            self.lines.append(TEMP.sub("_", line))

        if stack or any(x not in definitions for ids in self.ids for x in ids):
            self.supported = False
        for i, words in enumerate(tokens):
            for word in words:
                self.deps[i].extend(definitions.get(word, ()))
                body = functions.get(word)
                if body and i != body.start:
                    self.deps[i].extend(body)


class Alignment:
    def __init__(self, original, target):
        self.src, self.dst = original, target
        matches = SequenceMatcher(None, original.lines, target.lines, autojunk=False)
        self.lines = {a+i: b+i for a, b, n in matches.get_matching_blocks() for i in range(n)}

    def first_conflict(self, pending):
        # Trace past the citation, including both sides of conditional assignments and called
        # helpers. Map temporaries in both directions within this slice, not unrelated later uses.
        visited, forward, reverse = set(), {}, {}
        while pending:
            i = pending.pop()
            if i in visited:
                continue
            visited.add(i)
            j = self.lines[i]
            if ([self.lines.get(d) for d in self.src.deps[i]] != self.dst.deps[j]
                    or len(self.src.ids[i]) != len(self.dst.ids[j])):
                return j + 1
            for x, y in zip(self.src.ids[i], self.dst.ids[j]):
                if forward.setdefault(x, y) != y or reverse.setdefault(y, x) != x:
                    return j + 1
            pending.extend(self.src.deps[i])
        return None

    def relocate(self, ranges):
        if not self.src.supported or not self.dst.supported:
            return dict(unsupported=True)
        result, pending, changed = [], [], []
        for start, end in ranges:
            indices = range(start-1, end)
            hits = [self.lines[i] for i in indices if i in self.lines]
            result.append([hits[0]+1, hits[-1]+1] if hits else None)
            if len(hits) != len(indices) or hits[-1] - hits[0] != end - start:
                # An approximate location is useful for editing, never for a citation.
                changed.append(len(result))
            pending.extend(indices)
        if changed:
            return dict(near=result, changedRanges=changed)
        conflict = self.first_conflict(pending)
        if conflict:
            return dict(near=result, checkLine=conflict)
        return result


def suggestions(targets, fields, donor):
    raw, named, layout, text, review = donor
    if named:
        check_interface(raw, named)
    checked = validate(raw, named, text, review)
    lines = text.splitlines()
    helpers = set(FUNCTION.findall(uncomment(text)))
    original = symbols(raw, named, layout)
    changed = {key for key in original if original[key] != fields.get(key)}
    maps = {"raw": Alignment(Listing(raw), targets["raw"])}
    if named:
        maps["named"] = Alignment(Listing(named), targets["named"])
    offers, changes = [], []
    for section in checked["sections"]:
        start, end = section["span"]
        code = "\n".join(lines[start-1:end])
        body = uncomment(code)
        names = FUNCTION.findall(body)
        if not names or "main" in names or re.search(r"\bregister\s*\(|#", body):
            continue
        if body.count("{") != body.count("}"):
            continue
        affected = sorted(changed.intersection(re.findall(r"\b\w+\b", body)))
        spans = {kind: align.relocate(section.get(kind, [])) for kind, align in maps.items()}
        calls = helpers.intersection(re.findall(r"\b(\w+)\s*\(", body))
        item = dict(title=section["title"], functions=names, dependencies=sorted(calls.difference(names)))
        if not affected and all(isinstance(v, list) and v for v in spans.values()):
            offers.append(dict(item, code=code, **spans))
        else:
            changes.append(dict(item, reference=code, changedBindings=affected, inspect=spans))
    return offers, changes


def match(raw, named, layout, donors):
    wanted = features(raw)
    best = []
    for donor in donors:
        other, labels = donor[:2]
        if bool(labels) != bool(named) or any(donor == found for _, found in best):
            continue
        score = similarity(wanted, features(other))
        if score < 0.35:
            continue
        best.append((score, donor))
        best.sort(key=lambda pair: pair[0], reverse=True)
        del best[3:]
    if not best:
        return [], []
    target = {"raw": Listing(raw)}
    if named:
        target["named"] = Listing(named)
    fields = symbols(raw, named, layout)
    # A single coherent base keeps custom helper types and calling conventions together.
    options = ((score, *suggestions(target, fields, donor)) for score, donor in best)
    score, offers, changes = max(options, key=lambda record: sum(len(o["code"]) for o in record[1]))
    return offers, changes if score >= RELATED else []
