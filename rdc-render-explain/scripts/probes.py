"""Collect only the current sampling round; a history cursor belongs to one pixel and epoch."""
from language import tr
from fusion import (FusionError, SessionFailure, StaleEvidence, UNSUPPORTED, _history, check_batch,
                    full_evidence, replay_epoch, supports, unwrap)
from pixels import check_sample, observation_conflicts
from sampling import sample_region

PAGE = 100
GROUP = 4
CACHE = "probe_pixels:1"


async def _legacy(query, target, positions, batch=False):
    """Keep the original single-read path for old connectors and P2 task caches."""
    points = [dict(target, x=x, y=y) for x, y in positions]
    first = {}
    if batch:
        requests = [dict(tool=name, arguments=args if name == "pick_pixel" else dict(args, offset=0))
                    for name in ("pick_pixel", "pixel_history") for args in points]
        try:
            reply = await query("batch_query", queries=requests, stop_on_error=False)
            check_batch(requests, reply["items"])
            for request, item in zip(requests, reply["items"]):
                if not item["ok"] and item["error"].get("code") in UNSUPPORTED:
                    continue
                a = request["arguments"]
                first[a["x"], a["y"], request["tool"]] = item
        except FusionError as exc:
            if exc.code not in UNSUPPORTED:
                raise
    results = {}
    for args in points:
        x, y = args["x"], args["y"]
        sample = results[x, y] = dict(x=x, y=y)
        for name in ("pick_pixel", "pixel_history"):
            try:
                item = first.get((x, y, name))
                page = unwrap(unwrap(item)) if item else None
                if name == "pick_pixel":
                    sample[name] = page if item else unwrap(await query(name, **args))
                else:
                    sample[name] = await _history(query, args, page)
            except SessionFailure:
                raise
            except FusionError as exc:
                sample[name + "_error"] = str(exc)[:250]
    return results


def _merge(sample, part, target, offset):
    """Validate identity, page size, continuity and raw event order before extending the prefix."""
    xy = sample["x"], sample["y"]
    rid = target["resource_id"]

    def matches(record):
        return isinstance(record, dict) and (record.get("rid"), record.get("x"), record.get("y")) == (rid, *xy)

    if (part.get("x"), part.get("y")) != xy:
        raise ValueError("probe_pixels: point index/coordinates mismatch")
    for k in ("error", "pick_pixel_error", "pixel_history_error"):
        if part.get(k):
            sample[k] = part[k]
    if not offset:
        pick = part.get("pick_pixel")
        if (matches(pick) and pick.get("value") is not None
                and not (isinstance(pick["value"], dict) and "serialization_error" in pick["value"])):
            sample["pick_pixel"] = pick
        elif not sample.get("pick_pixel_error"):
            sample["pick_pixel_error"] = "missing or mismatched pick"
    conflicts = part.get("conflicts", [])
    if not isinstance(conflicts, list) or any(k not in ("R", "G", "B", "A", "depth", "stencil") for k in conflicts):
        raise ValueError("probe_pixels: invalid conflicts")
    if conflicts:
        sample["conflicts"] = conflicts
    page = part.get("pixel_history")
    if (not matches(page) or page.get("offset") != offset or page.get("complete") is not True
            or "next_offset" not in page):
        raise ValueError("probe_pixels: missing or mismatched history")
    items, total, cursor = page.get("items"), page.get("total"), page.get("next_offset")
    previous = sample.get("pixel_history")
    if (not isinstance(items, list) or len(items) > PAGE or page.get("count") != len(items)
            or type(total) is not int or (previous and previous["total"] != total)):
        raise ValueError("probe_pixels: invalid or changed history count")
    received = offset + len(items)
    if (received > total or (received < total and (not items or type(cursor) is not int or cursor != received))
            or (received == total and cursor is not None)):
        raise ValueError("probe_pixels: invalid history cursor")
    last = previous["items"][-1]["eventId"] if offset else 1
    for f in items:
        eid = f.get("eventId") if isinstance(f, dict) else None
        if type(eid) is not int or not last <= eid <= target["event_id"] or "serialization_error" in f:
            raise ValueError("probe_pixels: invalid fragment or history order")
        last = eid
    history = sample.setdefault("pixel_history", dict(page, items=[], offset=0))
    history["items"].extend(items)
    history.update(count=received, next_offset=cursor, complete=cursor is None)
    return cursor


class ProbeReader:
    def __init__(self, query, target, info, *, refresh=False, legacy=False, group_size=GROUP):
        self.query, self.info = query, info
        self.group_size = group_size
        self.target = dict(target, type_cast="Typeless")
        self.legacy_target = target
        self.cache = getattr(query, "cache", None)
        self.refresh = refresh
        self.epoch = None if refresh else replay_epoch(query)
        self.mode = "legacy" if legacy else None
        self.online = False
        self.reused = 0
        self.packets = 0

    def checked(self, sample):
        return check_sample(sample, self.target["resource_id"], self.target["event_id"],
                            self.info["width"], self.info["height"], self.info["format"])

    def key(self, xy, offset):
        key = dict(self.target, x=xy[0], y=xy[1], offset=offset, limit=PAGE, view="full")
        if offset:
            key["expected_epoch"] = self.epoch
        return key

    def cached(self, xy):
        sample = dict(x=xy[0], y=xy[1])
        if self.refresh or not self.cache or self.mode == "legacy":
            return sample
        offset = 0
        while True:
            hit = self.cache.get(CACHE, self.key(xy, offset))
            if not hit or not hit.get("epoch") or self.epoch and self.epoch != hit["epoch"]:
                return sample
            self.epoch = hit["epoch"]
            offset = _merge(sample, hit["part"], self.target, offset)
            self.reused += 1
            if not offset:
                return sample

    async def legacy(self, positions):
        async def offline(name, **args):
            value = self.cache.get(name, args)
            if value is None:
                raise LookupError(name)
            return value

        if self.cache and not self.online and not self.refresh:
            try:
                result = await _legacy(offline, self.legacy_target, positions)
            except LookupError:
                pass
            else:
                self.reused += len(result)
                self.mode = "legacy"
                return result
        if self.mode != "legacy":
            return None
        live = await self.query.ready() if hasattr(self.query, "ready") else getattr(self.query, "live", self.query)
        self.online = True
        batch = hasattr(live, "has_tool") and await live.has_tool("batch_query")
        result = {}
        for i in range(0, len(positions), 8):
            result.update(await _legacy(self.query, self.legacy_target, positions[i:i+8], batch))
        return result

    async def fetch_many(self, positions):
        if self.mode == "legacy":
            old = await self.legacy(positions)
            return {p: self.checked(s) for p, s in old.items()}
        results = {xy: self.cached(xy) for xy in positions}
        pending = [p for p, s in results.items() if not s.get("pixel_history", {}).get("complete")]
        if not pending:
            self.mode = "probe_pixels"
        elif self.mode != "probe_pixels" and not self.reused:
            old = await self.legacy(positions)
            if old is not None:
                return {p: self.checked(s) for p, s in old.items()}
        if pending and not self.online:
            supported = await supports(self.query, "probe_pixels", "probe_pixels_v1")
            if self.mode == "probe_pixels" and not supported:
                raise FusionError("probe_pixels is no longer available", "UNSUPPORTED_OPERATION")
            if not supported:
                self.mode = "legacy"
                self.epoch, self.online = None, True
                old = await self.legacy(positions)
                return {p: self.checked(s) for p, s in old.items()}
            current = replay_epoch(self.query)
            if self.epoch and current != self.epoch:
                raise StaleEvidence("Cached trace differs from live replay", "STALE_EVIDENCE")
            if not self.refresh:
                self.epoch = current
            self.online, self.mode = True, "probe_pixels"
        fresh = [p for p in pending if "pixel_history" not in results[p]]
        resumed = [p for p in pending if "pixel_history" in results[p]]
        for group in (fresh, resumed):
            for i in range(0, len(group), self.group_size):
                await self.collect(group[i:i+self.group_size], results)
        return {p: self.checked(s) for p, s in results.items()}

    async def collect(self, pending, results):
        while pending:
            if self.cache and self.cache.query_limit is not None:
                remaining = self.cache.query_limit - (self.cache.fresh.total() - self.cache.query_start)
                for xy in pending[remaining:]:
                    results[xy]["probe_error"] = tr("Upstream query limit reached (--max-queries)", "达到回溯查询上限（--max-queries）")
                    self.cache.skipped["probe_pixels"] += 1
                pending = pending[:remaining]
                if not pending:
                    return
            points = []
            for x, y in pending:
                p = dict(x=x, y=y)
                if "pixel_history" in results[x, y]:
                    p["offset"] = results[x, y]["pixel_history"]["next_offset"]
                points.append(p)
            include = ["history"] if "offset" in points[0] else ["pick", "history"]
            try:
                data = await full_evidence(self.query, "probe_pixels", self.target, self.epoch,
                                           points=points, include=include, limit=PAGE)
                if (data.get("rid") != self.target["resource_id"] or not isinstance(data.get("samples"), list)
                        or not isinstance(data.get("subresource"), dict)
                        or any(data["subresource"].get(k) != self.target[k]
                               for k in ("mip", "slice_index", "sample", "type_cast"))
                        or data.get("format", self.info["format"]) != self.info["format"]):
                    raise FusionError("probe_pixels: wrong target, format or subresource")
                actual = data.get("replay_epoch") or None
                if self.packets and not self.epoch and actual:
                    raise StaleEvidence("Replay epoch became available during sampling")
                self.epoch = actual
                self.packets += 1
                issues = data["errors"] + data["missing"]
                indices = data.get("pending_indices", [])
                if not isinstance(indices, list) or any(type(i) is not int or not 0 <= i < len(points)
                        for i in indices + [e["index"] for e in issues if "index" in e]):
                    raise FusionError("probe_pixels: invalid error index")
                parts = {}
                for s in data["samples"]:
                    index = s.get("index") if isinstance(s, dict) else None
                    if type(index) is not int or not 0 <= index < len(points) or index in parts:
                        raise FusionError("probe_pixels: invalid sample index")
                    parts[index] = s
            except (SessionFailure, StaleEvidence):
                raise
            except FusionError as exc:
                if exc.code in UNSUPPORTED:
                    raise
                for xy in pending:
                    results[xy]["probe_error"] = str(exc)[:250]
                return
            current, pending = pending, []
            for i, xy in enumerate(current):
                sample, part, offset = results[xy], parts.get(i, {}), points[i].get("offset", 0)
                problems = [e for e in issues if e.get("index", i) == i
                            and not (e.get("code") == "VALUE_CONFLICT" and part.get("conflicts"))]
                if i in indices:
                    sample["probe_error"] = "QUERY_BUDGET"
                elif problems or not data["complete"] and not issues:
                    sample["probe_error"] = str(problems or "incomplete response")[:250]
                try:
                    next_offset = _merge(sample, part, self.target, offset)
                except ValueError as exc:
                    if offset and self.cache and not sample.get("probe_error"):
                        # A contradictory cursor/total invalidates this point's prefix, not its peers.
                        self.cache.invalidate(CACHE, self.key(xy, 0))
                    sample.setdefault("probe_error", str(exc))
                    continue
                if any(sample.get(k) for k in ("error", "pick_pixel_error", "pixel_history_error")):
                    sample.setdefault("probe_error", "incomplete point")
                if sample.get("probe_error"):
                    continue
                if next_offset:
                    if not self.epoch:
                        sample["probe_error"] = tr("Missing replay_epoch; history pages were not merged", "缺少 replay_epoch，未拼接多页历史")
                        continue
                    pending.append(xy)
                if (self.cache and self.epoch and not sample.get("conflicts")
                        and (next_offset or not observation_conflicts(sample, self.info["format"]))):
                    self.cache.put(CACHE, self.key(xy, offset), dict(epoch=self.epoch, part=part))


async def trace_rounds(query, target, info, selection, points, image, *, group_size=GROUP):
    refresh = legacy = False
    while True:
        reader = ProbeReader(query, target, info, refresh=refresh, legacy=legacy, group_size=group_size)
        try:
            samples, sampling = await sample_region(selection, info["width"], info["height"], points,
                                                    fetch_many=reader.fetch_many, image=image)
        except StaleEvidence:
            if refresh:
                raise
            # Later choices depend on the earlier paths. Restart the selection, not just the bad page.
            refresh = True
            continue
        except FusionError as exc:
            if legacy or exc.code not in UNSUPPORTED:
                raise
            legacy = True
            continue
        if reader.packets > 1 and not reader.epoch:
            for sample in samples:
                sample.setdefault("probe_error", tr("Missing replay_epoch; cannot combine sampling rounds", "缺少 replay_epoch，不能合并多轮取证"))
                sample.update(complete=False, path=None)
            sampling["paths"] = []
        sampling.update(method=reader.mode, snapshot=not reader.online, restarted=refresh)
        result = dict(samples=samples, sampling=sampling)
        if reader.mode == "probe_pixels":
            result["replay_epoch"] = reader.epoch
        return result
