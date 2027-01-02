"""Bounded source completion for report anchors. Discovery never decides an edge."""
from collections import defaultdict
import json

from language import tr
from attachments import comparison_name, old_color_needed
from contributions import branches, follow, known_outputs, local_answer, requested_sources
from diagnostics import diagnose, needs_state
from evidence import test_sample
from fusion import fill_stages, inspect_bindings
from overview import WORK, empty_work, mrt_unwritten_reason
from pixels import group_fragments, index_trace
from readings import programs_from
from upstream import branch_writers, walk


def local_receipts(directory, stamp, *, details, traces, programs=None):
    """Read only task-local inspect/trace receipts. Explicit lists narrow their own category."""
    actions, samples, files, skipped = [], {}, [], []
    if not details and not traces and programs is None:
        return actions, samples, files, skipped
    for path in sorted(directory.glob("*.json")):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            with path.open(encoding="utf-8-sig") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("capture") != stamp or data.get("schema") == "rdc-study/1":
            continue
        candidates = data.get("actions")
        if (details and "event_scope" not in data and isinstance(candidates, list) and candidates
                and all(isinstance(r, dict) and type(r.get("eid")) is int and r.get("type") in WORK
                        and isinstance(r.get("name"), str) for r in candidates)
                and ("binding_queries" in data or any("follow" in r for r in candidates))):
            actions.extend(candidates)
        elif traces and {"selection", "texture", "samples"} <= data.keys():
            try:
                samples[path.name] = index_trace(data, stamp)
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                skipped.append(dict(file=path.name, reason=str(exc)[:180]))
                continue
        elif programs is not None and isinstance(data.get("shaders"), list) and data["shaders"]:
            try:
                found = programs_from(path, data)
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                skipped.append(dict(file=path.name, reason=str(exc)[:180]))
                continue
            for key, packet in found.items():
                if key in programs and programs[key].get("_source") and packet.get("_source") and programs[key] != packet:
                    raise ValueError(f"E{key[0]}:{key[1]}: conflicting HLSL receipts; select --shaders")
                if packet.get("_source"):
                    programs[key] = packet
        else:
            continue
        files.append(path.name)
    return actions, samples, files, skipped


def _merge_bound(a, b, eid):
    """Combine disjoint stages, not incompatible bindings from different configurations."""
    merged = dict(a)
    for key, value in b.items():
        if value is None:
            continue
        if key == "stage_textures":
            stages = merged[key] = dict(a.get(key, {}))
            for stage, packet in value.items():
                old = stages.get(stage)
                if old and old.get("complete") and not old.get("errors"):
                    if packet.get("complete") and not packet.get("errors") and old["textures"] != packet["textures"]:
                        raise ValueError(f"E{eid}: conflicting {stage} slots; select matching --details")
                else:
                    stages[stage] = packet
        elif (key in ("rt", "rt_slots", "uav", "depth", "shaders", "stencil_state", "depth_state",
                      "blend", "diagnostic_epoch", "ps_outputs") and a.get(key) is not None and a[key] != value):
            raise ValueError(f"E{eid}: conflicting {key}; select matching --details")
        elif merged.get(key) is None:
            merged[key] = value
    return merged


def _merge_follow(records, eid):
    merged = {}
    for record in records:
        rid = record["rid"]
        old = merged.get(rid)
        if old is None:
            merged[rid] = record
            continue
        if old.get("usage_complete") and record.get("usage_complete") and old["uses"] != record["uses"]:
            raise ValueError(f"E{eid}: conflicting timeline for {rid}; select matching --details")
        best = old if old.get("usage_complete") or "uses" in old and "uses" not in record else record
        merged[rid] = dict(best, roles=list(dict.fromkeys(old["roles"] + record["roles"])),
                           candidates=sorted(set(old["candidates"]) | set(record["candidates"])))
    return list(merged.values())


def merge_details(rows, details):
    indexed = {r["eid"]: r for r in rows}
    merged = {}
    for detail in details:
        eid = detail["eid"]
        previous = merged.get(eid, indexed.get(eid))
        if previous and (previous["name"], previous["type"]) != (detail["name"], detail["type"]):
            raise ValueError(f"E{eid}: detail does not match this action index")
        if eid not in merged:
            merged[eid] = dict(detail)
            continue
        item = merged[eid]
        if detail.get("bound"):
            item["bound"] = _merge_bound(item.get("bound") or {}, detail["bound"], eid)
            item.pop("error", None)
        if "follow" in detail:
            item["follow"] = _merge_follow(item.get("follow", []) + detail["follow"], eid)
            for stop in detail.get("stops", []):
                if stop not in item.setdefault("stops", []):
                    item["stops"].append(stop)
    return merged


def _uses(bound, rid, fragments):
    if bound.get("depth") == rid:
        if fragments:
            for aspect in ("depth", "stencil"):
                state = bound.get(aspect + "_state") or {}
                if aspect == "depth" and comparison_name(state.get("func")) in ("Never", "AlwaysTrue"):
                    continue
                if state.get("enabled") is not False:
                    yield dict(use=aspect)
        return
    if rid in bound.get("rt", []):
        # A rejected draw can leave many earlier pixels untouched. That alone
        # is not a dependency; reserve "retained" for an explicit claim.
        if fragments and any(t.get("enabled") for t in (bound.get("blend") or {}).get("targets", [])):
            yield dict(use="blend")
        return
    for stage, packet in bound.get("stage_textures", {}).items():
        if stage not in ("vs", "ps", "cs", "hs", "ds", "gs"):
            continue
        for tex in packet["textures"]:
            slot = (tex.get("location") or {}).get("slot")
            if tex["usage"] == "srv" and tex["rid"] == rid and type(slot) is int and slot >= 0:
                yield dict(use="resource", stage=stage, slot=slot)


def proposals(node, row, anchors, known, by_rid):
    """Try actual point changes, never the nearest bound EID."""
    claimed = {link["rid"] for link in node.get("links", [])} | set(node.get("boundaries", {}))
    focus = {(f["rid"], f["use"]) for f in node.get("focusSources", ())}
    requested = requested_sources(node)
    eid = node["eid"]
    resources = ([b["rid"] for b in row["follow"]] if "follow" in row else branches(row["bound"], set()))
    for rid in resources:
        if rid in claimed:
            continue
        for name, trace in by_rid.get(rid, ()):
            if trace["end"] < eid:
                continue
            for xy, sample in trace["points"].items():
                if not sample["complete"] or sample.get("conflicts"):
                    continue
                fragments = group_fragments(sample).get(eid)
                for use in _uses(row["bound"], rid, fragments):
                    if requested is not None and rid in requested and (rid, use["use"]) not in focus:
                        continue
                    aspect = use["use"] if use["use"] in ("depth", "stencil") else "color"
                    if use["use"] == "resource":
                        z = next((e for e in reversed(sample["changes"].get("depth", ())) if e < eid), None)
                        # Typeless textures can be a DSV at the producer. Conversely
                        # a colour history may also contain a *different* DSV's depth.
                        if (known.get(z, {}).get("bound") or {}).get("depth") == rid:
                            aspect = "depth"
                    changes = sample["changes"].get(aspect, [])
                    src = next((e for e in reversed(changes) if e < eid), None)
                    if src not in known or rid not in known_outputs(known[src]):
                        continue
                    if src not in anchors and requested is not None and rid not in requested:
                        continue
                    if any(v["rid"] == rid and v.get("role") == "input" for v in anchors.get(src, {}).get("views", ())):
                        continue
                    producer = known[src]
                    slots = producer["bound"].get("rt_slots", {})
                    if any(r == rid and mrt_unwritten_reason(producer, int(s), r) for s, r in slots.items()):
                        continue
                    proof = dict(trace=name, xy=list(xy), **use)
                    if aspect == "depth":
                        proof["channel"] = "depth"
                    if aspect == "color":
                        changed = [k for k in "RGBA" if src in sample["changes"].get(k, ())]
                        if not changed:
                            continue
                        proof["channel"] = "RGB" if all(k in changed for k in "RGB") else changed[0]
                    yield {"from": src, "rid": rid, "proof": proof}


async def _diagnose_tests(query, row, links, traces):
    if row["type"] != "Draw":
        return
    epochs = set()
    for link in links:
        aspect = (link.get("proof") or {}).get("use")
        if aspect not in ("depth", "stencil") or not needs_state(row["bound"], aspect):
            continue
        trace = test_sample(link, row, traces)
        if trace:
            if trace["sampling"].get("method") == "probe_pixels" and not trace.get("replay_epoch"):
                row.setdefault("source_gaps", []).append(tr("Pixel evidence lacks a replay epoch. Diagnostics were not merged.", "像素取证缺少回放代次，不能合并诊断"))
                continue
            epochs.add(trace.get("replay_epoch"))
    if not epochs:
        return
    epochs.discard(None)
    if len(epochs) > 1:
        row.setdefault("source_gaps", []).append(tr("Pixels come from different replay epochs. Diagnostics were not merged.", "像素来自不同回放代次，未合并诊断"))
        return
    diagnosis = await diagnose(query, row, expected_epoch=next(iter(epochs), None))
    row["diagnosis"] = diagnosis
    if diagnosis.get("reason"):
        row.setdefault("source_gaps", []).append(diagnosis["reason"])


def report_branches(row, node):
    """An overwrite isn't a request to explain the old destination. Keep explicit claims."""
    bound = row["bound"]
    roles = branches(bound, set())
    keep = set(node.get("boundaries", {})) | {link["rid"] for link in node.get("links", ())}
    keep.update(f["rid"] for f in node.get("focusSources", ()))
    for slot, rid in bound.get("rt_slots", {}).items():
        if rid in keep:
            continue
        if (not old_color_needed(bound, int(slot)) or mrt_unwritten_reason(row, int(slot), rid)):
            roles[rid] = [s for s in roles[rid] if not s.startswith(f"RT{slot} ")]
            if not roles[rid]:
                del roles[rid]
    return roles


def _timelines(rows):
    """Complete usage receipts start at frame start. A later one also covers an earlier consumer."""
    latest = {}
    for row in rows:
        for branch in row.get("follow", ()):
            rid = branch["rid"]
            if (branch.get("usage_complete") and not branch.get("error") and not branch.get("usage_error")
                    and row["eid"] > latest.get(rid, (0,))[0]):
                latest[rid] = (row["eid"], branch)
    return latest


async def _fill_roots(query, active, anchors, known):
    """Repair partial receipts one stage / one missing resource at a time."""
    detailed, basic, partial = [], [], {}
    for row in active:
        bound = row.get("bound") or {}
        if "stage_textures" not in bound:
            basic.append(row)
        else:
            # An old partial packet must not suppress a fresh stage read.
            complete = {s: p for s, p in bound["stage_textures"].items() if p.get("complete") and not p.get("errors")}
            partial[row["eid"]] = bound["stage_textures"]
            row["bound"] = dict(bound, stage_textures=complete)
            detailed.append(row)
    await inspect_bindings(query, basic, all_stages=True)
    await fill_stages(query, detailed, all_stages=True)
    for row in detailed:
        stages = row["bound"]["stage_textures"]
        for stage, packet in stages.items():
            old = partial[row["eid"]].get(stage)
            if old and old.get("textures") and not packet["complete"] and not packet["textures"]:
                stages[stage] = dict(old, complete=False, errors=packet.get("errors") or old.get("errors"))
    roots, requests = [], {}
    timelines = _timelines(known.values())
    for row in active:
        eid = row["eid"]
        if not row.get("bound"):
            row.pop("follow", None)
            row["source_gaps"] = [row.get("error") or tr("Detailed bindings unavailable", "缺少精查绑定")]
            continue
        node = anchors[eid]
        roles = report_branches(row, node)
        requested = requested_sources(node)
        prior = {b["rid"]: b for b in row.get("follow", ()) if not b.get("error")}
        if requested is not None:
            for rid in requested:
                uses = [f["use"] for f in node.get("focusSources", ()) if f["rid"] == rid]
                if uses and all(local_answer(row["bound"], rid, use) for use in uses):
                    roles.pop(rid, None)
            for rid in roles.keys() & timelines.keys():
                end, history = timelines[rid]
                if end >= eid and not prior.get(rid, {}).get("usage_complete"):
                    prior[rid] = dict(rid=rid, usage_complete=True,
                                      uses=[u for u in history["uses"] if u["eid"] <= eid],
                                      candidates=[e for e in history["candidates"] if e < eid])
            for link in node.get("links", ()):
                rid = link["rid"]
                if rid in roles and rid not in prior:
                    # Both endpoints are named. Request the version timeline,
                    # not a frame-wide search for alternative graphics draws.
                    prior[rid] = dict(rid=rid, candidates=[])
            # Completed receipts may still give us a verified edge or an external input for free.
            prior = {r: b for r, b in prior.items() if (b.get("usage_complete") and not b.get("usage_error"))
                     or r in requested}
        retained = [dict(prior[rid], roles=labels) for rid, labels in roles.items() if rid in prior]
        missing = {r: labels for r, labels in roles.items()
                   if r not in prior and (requested is None or r in requested)}
        if missing or requested is None and "follow" not in row:
            requests[eid] = missing
            roots.append(dict(row))
        row["follow"] = retained
        row["stops"] = [s for s in row.get("stops", ()) if s.get("rid") in roles and s["rid"] in prior
                        and (requested is None or s["rid"] in requested)]
    if roots:
        await follow(query, roots, set(), known.values(), requested=requests)
        for row in roots:
            known[row["eid"]]["follow"].extend(row["follow"])
    return roots


async def complete_sources(query, cache, spec, rows, details, traces, *, hops, max_events, max_queries,
                           supplement=None, auto_io=False):
    """Reuse supplied evidence; follow missing roots together under one shared work limit."""
    anchors = {n["eid"]: n for n in spec["nodes"]}
    merged = merge_details(rows, details)
    known = {r["eid"]: r for r in rows}
    known.update(merged)
    active = []
    for eid, node in anchors.items():
        node["sourceScope"] = "all" if not auto_io else (
            "focused" if node.get("links") or node.get("focusSources") else "local")
        row = known[eid]
        if row["type"] not in WORK or empty_work(row["name"]):
            if node.get("focusSources"):
                raise ValueError(f"E{eid}: focusSources needs a non-empty Draw or Dispatch")
            continue
        row = merged[eid] = known[eid] = dict(row)
        row.pop("hop", None)
        active.append(row)
    offers = {}
    with cache.source_budget(max_queries):
        roots = await _fill_roots(query, active, anchors, known)
        ready = [r for r in active if r.get("bound")]
        if supplement:
            # Pick the actual preceding writers from this round's probes, not just old receipts.
            await supplement(ready, anchors)
        upstream = []
        for r in ready:
            node = anchors[r["eid"]]
            requested = requested_sources(node)
            remaining = []
            for b in r["follow"]:
                rid = b["rid"]
                if requested is not None and rid not in requested:
                    continue
                # A saved timeline can be complete even though a new pixel
                # points to a producer whose binding wasn't in the receipt.
                named = requested is not None and any(link["rid"] == rid for link in node.get("links", ()))
                if not b.get("usage_complete") or not named and any(
                        not known.get(src, {}).get("bound") for src in branch_writers(traces, r, rid, node)):
                    remaining.append(b)
            if remaining:
                # Reuse complete timelines even when a second branch lacked a page or an old GUI lacked the tool.
                retry = {b["rid"] for b in remaining}
                stops = [s for s in r.get("stops", []) if s.get("rid") not in retry]
                for b in remaining:
                    b.pop("usage_error", None)
                r["stops"] = stops
                upstream.append(dict(r, follow=remaining))
        extras, discovery = await walk(query, upstream, list(known.values()), traces, hops=hops, budget=max_events,
                                      anchors=anchors)
        for row in extras:
            if row["eid"] not in merged or not merged[row["eid"]].get("bound"):
                known[row["eid"]] = merged[row["eid"]] = row
        by_rid = defaultdict(list)
        for name, trace in traces.items():
            by_rid[trace["rid"]].append((name, trace))
        for row in ready:
            eid = row["eid"]
            node = anchors[eid]
            offers[eid] = list(proposals(node, row, anchors, known, by_rid))
            requested = requested_sources(node)
            tests = [link for link in offers[eid] if requested is None or link["rid"] in requested]
            await _diagnose_tests(query, row, node.get("links", []) + tests, traces)
        stats = dict(scope="io" if auto_io else "all",
                     focused={e: sorted(requested_sources(n)) for e, n in anchors.items() if n["sourceScope"] == "focused"},
                     followed=[r["eid"] for r in roots], upstream=[r["eid"] for r in upstream],
                     added=discovery["added"], query_budget=cache.work(), stops=len(discovery["stops"]),
                     limits=[s for s in discovery["stops"] if s.get("limit")],
                     diagnoses={r["eid"]: r["diagnosis"]["status"] for r in active if "diagnosis" in r})
    # An unrelated root in a broad receipt isn't a new stage in this report.
    witnesses = {link["from"] for links in offers.values() for link in links}
    selected = []
    for r in merged.values():
        if r["eid"] in anchors or "follow" not in r or r.get("hop"):
            selected.append(r)
        elif r["eid"] in witnesses:
            selected.append({k: r[k] for k in ("eid", "name", "type", "bound")})
    return selected, offers, stats
