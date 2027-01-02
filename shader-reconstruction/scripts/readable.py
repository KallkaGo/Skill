"""Prepare local shader work for Codex, then check and reuse its HLSL without a model API."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
import sys

from reconstruct import inspect_program, run_ruri, ruri_command
from review import check_interface, validate
from unity_symbols import canonical, load_index, local_file, parameters, read_json, resolve
from reading_cache import VERSION, cache, cached, save
import worklist
from worklist import RAW, NAMED, READING, source, write


def attach_raw(base, item, row):
    raw = source(local_file(base, row["file"], (".hlsl",)))
    if (row["profile"] != item["program"]["profile"] or not raw.strip()
            or len(raw.splitlines()) != row["lines"] or item.get("raw", raw) != raw):
        raise ValueError(f"E{row['eid']}:{row['stage']}: profile or HLSL conflicts with shader receipt")
    item["raw"] = raw


def inputs(args):
    """The streaming header has all actual bytes, so companion-stage matching stays unambiguous."""
    stream = getattr(args, "stream", False)
    if stream and (args.raw or not args.input.is_dir()):
        raise ValueError("--stream needs an RDC receipt directory")
    if args.raw:
        blob = args.input.read_bytes()
        program = inspect_program(blob)
        raw = source(args.raw)
        if not raw.strip():
            raise ValueError("Expected original Ruri HLSL in --raw")
        return {"shader": dict(blob=blob, raw=raw, program=program, uses=[])}, {}
    if args.input.is_dir():
        base = args.input
        data = json.loads(sys.stdin.readline()) if stream else json.load(sys.stdin)
    else:
        base, data = args.input.parent, read_json(args.input)
    groups, by_sid, seen, bytecodes = {}, {}, set(), {}
    for row in data["shaders"]:
        eid, stage, sid = row["eid"], row["stage"], row["sid"]
        if type(eid) is not int or eid <= 0 or (eid, stage) in seen or not isinstance(sid, str) or not sid:
            raise ValueError("Missing or duplicate EID, stage or SID")
        seen.add((eid, stage))
        key = by_sid.setdefault((stage, sid), f"E{eid}-{stage}")
        if not row.get("bytecode"):
            raise ValueError(f"{key}: missing bytecode; use a fresh shader receipt with --no-cache")
        name = row["bytecode"]
        if name not in bytecodes:
            bytecodes[name] = local_file(base, name, (".bin", ".dxbc", ".dxil")).read_bytes()
        blob = bytecodes[name]
        if key not in groups:
            groups[key] = dict(blob=blob, program=inspect_program(blob), uses=[], file=row["file"])
        item = groups[key]
        if item["program"]["stage"] != stage or item["blob"] != blob:
            raise ValueError(f"{key}: bytecode or stage conflicts with shader receipt")
        if not stream:
            attach_raw(base, item, row)
        item["uses"].append(dict(eid=eid, sid=sid))
    if not groups:
        raise ValueError("No shader programs")
    return groups, data.get("readingPlan") or {}


def ready_groups(args, groups):
    if not getattr(args, "stream", False):
        requested = set(args.key_shaders or ())

        def priority(key):
            item = groups[key]
            key_use = any(f"{u['eid']}:{item['program']['stage']}" in requested for u in item["uses"])
            return not key_use, -len(item["raw"])

        yield from sorted(groups, key=priority)
        return
    remaining = set(groups)
    for line in sys.stdin:
        row = json.loads(line)
        key = f"E{row['eid']}-{row['stage']}"
        if key not in remaining:
            raise ValueError(f"Unexpected or repeated shader: {key}")
        item = groups[key]
        attach_raw(args.input, item, dict(row, file=item["file"]))
        remaining.remove(key)
        yield key
    if remaining:
        raise ValueError("Missing shader completions: " + ", ".join(sorted(remaining)))


def ruri_version(ruri):
    paths = [ruri]
    if ruri.suffix.lower() == ".exe" and ruri.with_suffix(".dll").is_file():
        paths.append(ruri.with_suffix(".dll"))
    return [[s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns] for s in (p.stat() for p in paths)]


def name_program(folder, item, command):
    try:
        run_ruri(item["blob"], item["program"], folder / NAMED, command, symbols=folder / "symbols.json")
        text = source(folder / NAMED)
        check_interface(item["raw"], text)
        if text == item["raw"]:
            return "Ruri produced no name changes"
    except (ValueError, RuntimeError) as exc:
        return str(exc)
    return None


def prepare_one(folder, item, job, layout, command, hit, scope):
    """A completed task can be read immediately, while unrelated Ruri jobs are still running."""
    folder.mkdir()
    write(folder / RAW, item["raw"])
    (folder / "program.bin").write_bytes(item["blob"])
    if layout:
        write(folder / "symbols.json", layout)
    named = text = review = None
    if hit:
        named, previous, record = hit
        if named:
            check_interface(item["raw"], named)
            write(folder / NAMED, named)
        if previous:
            metadata = json.loads(record)
            validate(item["raw"], named, previous, metadata)
            if scope != "full" or metadata["scope"] == "full":
                text, review = previous, metadata
                write(folder / READING, text)
                write(folder / "review.json", review)
    if layout and not named:
        warning = name_program(folder, item, command)
        if warning:
            job["warning"] = warning
        else:
            named = source(folder / NAMED)
    job.update(named=bool(named), cached=bool(text))
    worklist.publish(folder, job, item, layout, named, text, review)
    return job


def prepare(args, groups):
    lang = getattr(args, "lang", "en")
    requested = set(args.key_shaders or [])
    if requested - {f"{u['eid']}:{g['program']['stage']}" for g in groups.values() for u in g["uses"]}:
        raise ValueError("Key shader is not present in this receipt")
    if args.symbols and not args.raw:
        raise ValueError("--symbols is for one explicit bytecode input; use --metadata for RDC")
    blobs = {item["blob"] for item in groups.values()}
    index = load_index(args.metadata, blobs) if args.metadata else {}
    single = parameters(read_json(args.symbols)) if args.symbols else None
    command = None
    if single or index:
        command = ruri_command(args.ruri, args.dotnet)
        tool = ruri_version(Path(command[-1]))
    draws = defaultdict(set)
    for item in groups.values():
        for use in item["uses"]:
            draws[use["eid"]].add(item["blob"])

    # All uses of a SID must agree on its symbols. Wait only for possible byte-identical
    # siblings, not for the entire batch; keep representative IDs independent of arrival order.
    buckets, mapping = {}, {}
    for key, item in groups.items():
        blob = item["blob"]
        layout, warning = single, None
        if args.metadata:
            others = [draws[u["eid"]] - {blob} for u in item["uses"]]
            layout, warning = resolve(index.get(blob, []), others or [set()])
        bucket = buckets.setdefault((blob, canonical(layout), warning),
                                    dict(keys=[], layout=layout, warning=warning, remaining=0))
        bucket["keys"].append(key)
        bucket["remaining"] += 1
        mapping[key] = bucket

    tasks = {}
    args.work.mkdir(parents=True, exist_ok=False)
    with worklist.preparing(args):
        with cache(args) as db, ThreadPoolExecutor(max_workers=3) as pool:
            for ready in ready_groups(args, groups):
                bucket = mapping[ready]
                bucket["remaining"] -= 1
                if bucket["remaining"]:
                    continue
                same_raw = defaultdict(list)
                for member in bucket["keys"]:
                    same_raw[groups[member]["raw"]].append(member)
                for members in same_raw.values():
                    key = members[0]
                    item, layout = groups[key], bucket["layout"]
                    prog = item["program"]
                    uses = [u for k in members for u in groups[k]["uses"]]
                    required = (args.scope == "full" or bool(args.raw)
                                or any(f"{u['eid']}:{prog['stage']}" in requested for u in uses))
                    job = dict(id=key, stage=prog["stage"], profile=prog["profile"], members=members,
                               uses=uses, required=required, lang=lang)
                    if bucket["warning"]:
                        job["warning"] = bucket["warning"]
                    if layout:
                        job["tool"] = tool
                    tasks[key] = pool.submit(prepare_one, args.work / key, item, job, layout, command,
                                             cached(db, item, job, layout), args.scope)
            jobs = [tasks[k].result() for k in groups if k in tasks]
        write(args.work / "requests.json", dict(version=VERSION, scope=args.scope, cache=not args.no_cache, jobs=jobs))
    return dict(worklist.status(args.work), required=sorted(requested), programs=len(jobs), lang=lang,
                named=sum(j["named"] for j in jobs), reused=sum(j["cached"] for j in jobs),
                warnings={j["id"]: j["warning"] for j in jobs if "warning" in j})


def finish(args, groups, request):
    plan = read_json(args.work / "requests.json")
    if plan["version"] != VERSION or plan["scope"] not in ("key", "full"):
        raise ValueError("Unsupported reading plan; prepare a new work directory")
    if request.get("scope") == "full" and plan["scope"] != "full":
        raise ValueError("The selected shader receipt requires a full reconstruction")
    # A different --reading-dir may regroup programs, but cannot drop a requested draw/stage.
    required = set(request.get("required", []))
    remaining, editions, missing = set(groups), [], []
    worklist.confirm(args.work, plan)
    with cache(args, plan["cache"]) as db:
        for job in plan["jobs"]:
            key, members = job["id"], job["members"]
            if not members or key != members[0] or len(set(members)) != len(members) or not set(members) <= remaining:
                raise ValueError("Work directory does not match shader receipt")
            folder = args.work / key
            item = groups[key]
            raw = source(local_file(folder, RAW, (".hlsl",)))
            blob = local_file(folder, "program.bin", (".bin",)).read_bytes()
            uses = [u for m in members for u in groups[m]["uses"]]
            if (uses != job["uses"] or job["stage"] != item["program"]["stage"]
                    or job["profile"] != item["program"]["profile"]
                    or any(groups[m]["blob"] != blob or groups[m]["raw"] != raw for m in members)):
                raise ValueError(f"{key}: source, bytecode or stage changed; prepare a new work directory")
            remaining.difference_update(members)
            named, text, review, layout = None, None, None, None
            edition = dict(stage=job["stage"], uses=uses)
            if job["named"]:
                layout = read_json(local_file(folder, "symbols.json", (".json",)))
                named = source(local_file(folder, NAMED, (".hlsl",)))
                check_interface(raw, named)
                edition["named"] = named
            if (folder / READING).exists() or (folder / "review.json").exists():
                try:
                    text = source(local_file(folder, READING, (".hlsl",)))
                    review = read_json(local_file(folder, "review.json", (".json",)))
                    edition["readable"] = validate(raw, named, text, review)
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    raise ValueError(f"{key}: {exc}") from exc
                if plan["scope"] == "full" and review["scope"] != "full":
                    raise ValueError(f"{key}: full reconstruction requested, got a key excerpt")
                required.difference_update(f"{u['eid']}:{job['stage']}" for u in uses)
            elif job["required"] or plan["scope"] == "full" or args.raw:
                missing.append(key)
            if named or text:
                editions.append(edition)
            save(db, job, blob, layout, raw, named, text, review)
        if remaining:
            raise ValueError("Missing programs from reading plan")
        if missing or required:
            raise ValueError("Complete shader.readable.hlsl and review.json for: " + ", ".join(missing or sorted(required)))
    return dict(scope=plan["scope"], named=sum("named" in e for e in editions),
                readable=sum("readable" in e for e in editions), editions=editions)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--work", type=Path, required=True)
    cache_options = common.add_mutually_exclusive_group()
    cache_options.add_argument("--cache-dir", type=Path)
    cache_options.add_argument("--no-cache", action="store_true")
    commands = parser.add_subparsers(dest="command", required=True)
    focus = commands.add_parser("slice", parents=[common], help="Read source context without claiming a job")
    focus.add_argument("--job", required=True)
    focus.add_argument("--lines", type=int, nargs="+", help="Trace specific original line numbers")
    focus.add_argument("--depth", type=int, choices=range(1, 17), default=10, metavar="1..16")
    focus.add_argument("--named", action="store_true", help="Use the named source's own line numbers")
    focus.add_argument("--lang", choices=("en", "zh"), help="Override the worksheet language for this slice only")
    for action, help_text in (("status", "Show pending and active programs"),
                              ("next", "Claim the most useful ready program"),
                              ("check", "Validate and save one claimed reconstruction or an authored batch"),
                              ("release", "Return unfinished work without deleting files")):
        cmd = commands.add_parser(action, parents=[common], help=help_text)
        if action != "status":
            cmd.add_argument("--worker", required=True)
            if action == "check":
                selection = cmd.add_mutually_exclusive_group(required=True)
                selection.add_argument("--job", help="Check one claimed program")
                selection.add_argument("--jobs", nargs="+", help="Claim and check independent, already authored programs")
            else:
                cmd.add_argument("--job", required=action != "next", help="Program ID from the worklist")
    receipt = argparse.ArgumentParser(add_help=False, parents=[common])
    receipt.add_argument("input", type=Path, help="study/shaders receipt, or a binary with --raw")
    receipt.add_argument("--raw", type=Path, help="Unmodified Ruri HLSL for an independent binary")
    p = commands.add_parser("prepare", parents=[receipt])
    p.add_argument("--stream", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--scope", choices=("key", "full"))
    p.add_argument("--lang", choices=("en", "zh"),
                   help="Language of worksheet hints and binding comments (default: RDC plan or en)")
    p.add_argument("--key-shaders", nargs="+", metavar="EID:STAGE")
    p.add_argument("--ruri", type=Path, default=os.environ.get("RURI_SHADER_DECOMPILER") or None)
    p.add_argument("--dotnet", type=Path)
    symbols = p.add_mutually_exclusive_group()
    symbols.add_argument("--metadata", type=Path)
    symbols.add_argument("--symbols", type=Path)
    done = commands.add_parser("finish", parents=[receipt])
    done.add_argument("--emit", action="store_true", help="Send validated editions to the RDC report builder")
    args = parser.parse_args()
    try:
        if args.command == "slice":
            print(worklist.focus(args), end="")
            return
        if args.command == "check" and args.jobs:
            result = worklist.check_many(args)
            print(json.dumps(result, ensure_ascii=False, allow_nan=False))
            if result["failed"]:
                parser.exit(1)
            return
        if args.command not in ("prepare", "finish"):
            print(json.dumps(worklist.dispatch(args), ensure_ascii=False, allow_nan=False))
            return
        groups, request = inputs(args)
        if args.command == "prepare":
            args.lang = args.lang or request.get("lang", "en")
            if args.lang not in ("en", "zh"):
                raise ValueError("Expected en or zh for the worksheet language")
            args.scope = args.scope or request.get("scope", "key")
            if args.scope not in ("key", "full") or (request.get("scope") == "full" and args.scope != "full"):
                raise ValueError("Reading mode does not meet the selected receipt's requirements")
            args.key_shaders = [*request.get("required", []), *(args.key_shaders or [])]
            result = prepare(args, groups)
        else:
            result = finish(args, groups, request)
            if not args.emit:
                del result["editions"]
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, sqlite3.Error) as exc:
        parser.exit(1, f"{type(exc).__name__}: {exc}\n")


if __name__ == "__main__":
    main()
