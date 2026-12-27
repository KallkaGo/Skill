"""Bounded, pixel-space probes for a validated rdc-mark/1 selection."""
from bisect import bisect_left
from itertools import pairwise, zip_longest
from math import ceil, hypot

MAX_PAIRS = 6
MAX_AUTOMATIC = 5 + 2 * MAX_PAIRS


class Track:
    """One ellipse diameter or the actual stroke, parameterized by pixel length."""

    def __init__(self, points, pixel, width, height):
        self.pixel = pixel
        self.points = [points[0]]
        self.distances = [0]
        self.known = {}
        for a, b in pairwise(points):
            length = hypot((b[0]-a[0])*width, (b[1]-a[1])*height)
            if length:
                self.points.append(b)
                self.distances.append(self.distances[-1] + length)

    def at(self, t):
        distance = self.distances[-1] * t
        i = bisect_left(self.distances, distance)
        if self.distances[i] == distance:
            return self.pixel(*self.points[i])
        f = (distance - self.distances[i-1]) / (self.distances[i] - self.distances[i-1])
        a, b = self.points[i-1], self.points[i]
        return self.pixel(*(u if u == v else (1-f)*u + f*v for u, v in zip(a, b)))

    def edges(self, image, pen):
        # Retain one strong contrast per sector, not a crop or a full edge map.
        # Before the cap, step less than a pixel to avoid skipping thin lines at rounding boundaries.
        steps = min(4096, ceil(self.distances[-1]) + 1)
        best = {}
        previous = None
        for i in range(steps + 1):
            t = i / steps
            p = self.at(t)
            if previous and previous[1] == p:
                continue
            nearby = [previous] if previous else []
            if pen:
                # A pen may run along a one-pixel rim rather than across it.
                x, y = p
                nearby.extend((None, (a, b)) for a, b in ((x-1, y), (x+1, y), (x, y-1), (x, y+1))
                              if 0 <= a < image.width and 0 <= b < image.height)
            rgb = image.getpixel(p)
            sector = min(7, i * 8 // steps)
            for u, q in nearby:
                contrast = max(abs(a-b) for a, b in zip(rgb, image.getpixel(q)))
                if contrast >= 24 and (sector not in best or contrast > best[sector][0]):
                    best[sector] = (contrast, self, [(u, q), (t, p)])
            previous = t, p
        return best.values()

    def gaps(self, samples):
        for (u, p), (v, q) in pairwise(sorted(self.known.items())):
            a, b = samples[p]["path"], samples[q]["path"]
            if a and b and a != b:
                yield (v-u)*self.distances[-1], self, u, v


def geometry(mark, pixel, width, height):
    tool, points = mark["tool"], mark["points"]
    if tool in ("point", "arrow"):
        return [], {pixel(*points[-1]): []}
    if tool == "pen":
        lines = [Track(points, pixel, width, height)]
        positions = (.5, 0, 1, .25, .75)
    else:
        (x, y), (a, b) = points
        cx, cy = (x+a)/2, (y+b)/2
        lines = [Track([(x, cy), (a, cy)], pixel, width, height),
                 Track([(cx, y), (cx, b)], pixel, width, height)]
        positions = (.5, .15, .85)
    initial = {}
    for t in positions:
        for line in lines:
            initial.setdefault(line.at(t), []).append((line, t))
    return lines, initial


def history_pair(lines, samples, remaining):
    """Refine a differing interval on its own track, never across a pen bend."""
    fractions = [1/3, 2/3] if remaining >= 2 else [.5]
    while True:
        gaps = (gap for line in lines for gap in line.gaps(samples))
        for _, line, u, v in sorted(gaps, key=lambda g: -g[0]):
            pair = []
            for f in fractions:
                t = u + (v-u)*f
                p = line.at(t)
                if p not in (line.known[u], line.known[v]) and (not pair or pair[-1][1] != p):
                    pair.append((t, p))
            if any(p not in samples for _, p in pair):
                return "history", line, pair
            if pair:
                # Explicit controls or overlapping marks already paid for this split.
                line.known.update(pair)
                break
        else:
            return


def edge_pair(edges, samples, remaining, info):
    while edges:
        _, line, pair = edges.pop()
        needed = sum(p not in samples for _, p in pair)
        if needed > remaining:
            info["budget_limited"] = True
        elif needed:
            return "edge", line, pair


def path_key(item):
    if not item.get("complete"):
        return None
    changes = tuple(tuple(item["changes"].get(k, ())) for k in ("color", "R", "G", "B", "A", "depth", "stencil"))
    tests = tuple((test["eid"], tuple(test["failed"])) for test in item["tests"])
    return changes, tests


async def sample_region(selection, width, height, explicit, fetch=None, *, fetch_many=None,
                        image=None, budget=MAX_AUTOMATIC):
    """Return unique samples and coverage. Mark, sample and path IDs start at one."""
    def pixel(u, v):
        x, y = min(width-1, int(u*width)), min(height-1, int(v*height))
        return x, height-1-y if selection["flipY"] else y

    # Identical marks share a turn and every resulting sample.
    owners = {}
    for n, mark in enumerate(selection["marks"], 1):
        key = mark["tool"], tuple(map(tuple, mark["points"]))
        owners.setdefault(key, []).append(n)
    owners = list(owners.values())
    marks = [selection["marks"][group[0]-1] for group in owners]
    tracks, seeds = zip(*(geometry(m, pixel, width, height) for m in marks))
    explicit = dict.fromkeys(map(tuple, explicit))
    manual = set(explicit) | {p for lines, group in zip(tracks, seeds) if not lines for p in group}
    samples, paths = {}, {}
    info = dict(automatic=0, budget=min(MAX_AUTOMATIC, budget), explicit=len(explicit), edge_pairs=0,
                history_pairs=0, budget_limited=False, image_guided=False)

    async def add_round(requests):
        # Decide what fits before issuing reads. Apply results in selection order,
        # never in transport order: mark ownership and path IDs depend on it.
        pending = {}
        for p, source, index in requests:
            if p in samples or p in pending:
                continue
            if p not in manual:
                if info["automatic"] >= info["budget"]:
                    info["budget_limited"] = True
                    continue
                info["automatic"] += 1
            pending[p] = None
        if pending:
            read = (await fetch_many(list(pending)) if fetch_many else
                    {p: await fetch(*p) for p in pending})
            for p in pending:
                item = read[p]
                key = path_key(item)
                path = None
                if key is not None:
                    group = paths.setdefault(key, dict(id=len(paths)+1, samples=[]))
                    group["samples"].append(len(samples)+1)
                    path = group["id"]
                samples[p] = dict(item, sources=[], marks=[], path=path)
        for p, source, index in requests:
            if p not in samples:
                continue
            item = samples[p]
            if source not in item["sources"]:
                item["sources"].append(source)
            if index is not None and owners[index][0] not in item["marks"]:
                item["marks"].extend(owners[index])

    # Round-robin: every shape gets an anchor before any gets a second point.
    initial = [(p, marks[i]["tool"], i) for row in zip_longest(*seeds) for i, p in enumerate(row) if p]
    await add_round(initial + [(p, "explicit", None) for p in explicit])
    for p, _, i in initial:
        if p in samples:
            for line, t in seeds[i][p]:
                line.known[t] = p

    edges = [[] for _ in marks]
    if image is not None and info["automatic"] < info["budget"]:
        for i, lines in enumerate(tracks):
            for line in lines:
                if not line.distances[-1]:
                    continue
                info["image_guided"] = True
                edges[i].extend(line.edges(image, marks[i]["tool"] == "pen"))
            edges[i].sort(key=lambda e: e[0])

    # Alternate image and history priority so busy textures cannot starve a test boundary.
    for turn in range(MAX_PAIRS):
        before = len(samples)
        for i, lines in enumerate(tracks):
            remaining = info["budget"] - info["automatic"]
            if not remaining or info["edge_pairs"] + info["history_pairs"] >= MAX_PAIRS:
                break
            choice = history_pair(lines, samples, remaining) if turn % 2 else None
            choice = choice or edge_pair(edges[i], samples, remaining, info)
            if not choice and turn % 2 == 0:
                choice = history_pair(lines, samples, remaining)
            if choice:
                source, line, pair = choice
                await add_round([(p, source, i) for _, p in pair])
                for t, p in pair:
                    if t is not None and p in samples:
                        line.known[t] = p
                info[source + "_pairs"] += 1
        if len(samples) == before:
            break

    info["marks"] = [None] * len(selection["marks"])
    for i, group in enumerate(seeds):
        ids = [j for j, s in enumerate(samples.values(), 1) if owners[i][0] in s["marks"]]
        for n in owners[i]:
            info["marks"][n-1] = dict(tool=marks[i]["tool"], initial=len(group),
                                      initial_sampled=len(group.keys() & samples.keys()), sampled=ids)
    info["paths"] = list(paths.values())
    if info["automatic"] >= info["budget"] or info["history_pairs"] + info["edge_pairs"] >= MAX_PAIRS:
        info["budget_limited"] = True
    return list(samples.values()), info
