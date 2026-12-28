"""Prepare local shader work for Codex, then check and reuse its HLSL without a model API."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
import sys

from reconstruct import inspect_program, run_ruri, ruri_command
from review import check_interface, static_review, validate
from unity_symbols import canonical, load_index, local_file, parameters, read_json, resolve


VERSION = 1
RAW, NAMED, READING = "shader.raw.hlsl", "shader.named.hlsl", "shader.readable.hlsl"


def write(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as f:
        f.write(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def source(path):
    return "\n".join(path.read_text(encoding="utf-8-sig").splitlines())


def inputs(args):
    """Use only explicit receipt paths. The RDC bridge sends its fresh list before media export ends."""
    if args.raw:
        blob = args.input.read_bytes()
        program = inspect_program(blob)
        raw = source(args.raw)
        if not raw.strip():
            raise ValueError("Expected original Ruri HLSL in --raw")
        return {"shader": dict(blob=blob, raw=raw, program=program, uses=[])}, {}
    if args.input.is_dir():
        base, data = args.input, json.load(sys.stdin)
    else:
        base, data = args.input.parent, read_json(args.input)
    groups, by_sid, seen = {}, {}, set()
    for row in data["shaders"]:
        eid, stage, sid = row["eid"], row["stage"], row["sid"]
        if type(eid) is not int or eid <= 0 or (eid, stage) in seen or not isinstance(sid, str) or not sid:
            raise ValueError("Missing or duplicate EID, stage or SID")
        seen.add((eid, stage))
        file = local_file(base, row["file"], (".hlsl",))
        raw = source(file)
        key = by_sid.setdefault((stage, sid), f"E{eid}-{stage}")
        if not row.get("bytecode"):
            raise ValueError(f"{key}: missing bytecode; use a fresh shader receipt with --no-cache")
        blob = local_file(base, row["bytecode"], (".bin", ".dxbc", ".dxil")).read_bytes()
        if key not in groups:
            groups[key] = dict(blob=blob, raw=raw, program=inspect_program(blob), uses=[])
        item = groups[key]
        if (item["program"]["stage"] != stage or item["program"]["profile"] != row["profile"]
                or item["blob"] != blob or not raw.strip() or len(raw.splitlines()) != row["lines"] or item["raw"] != raw):
            raise ValueError(f"{key}: bytecode, profile or HLSL conflicts with shader receipt")
        item["uses"].append(dict(eid=eid, sid=sid))
    if not groups:
        raise ValueError("No shader programs")
    return groups, data.get("readingPlan") or {}


@contextmanager
def cache(args, enabled=True):
    if args.no_cache or not enabled:
        yield None
        return
    folder = args.cache_dir or Path.cwd() / "analysis"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ".shader-readings.sqlite"
    if path.is_symlink():
        raise ValueError("Refusing a linked shader cache")
    db = sqlite3.connect(path)
    try:
        with db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("CREATE TABLE IF NOT EXISTS readings (blob BLOB, identity TEXT, raw TEXT, named TEXT, "
                       "text TEXT, review TEXT, PRIMARY KEY(blob,identity)) WITHOUT ROWID")
            yield db
    finally:
        db.close()


def ruri_version(ruri):
    paths = [ruri]
    if ruri.suffix.lower() == ".exe" and ruri.with_suffix(".dll").is_file():
        paths.append(ruri.with_suffix(".dll"))
    return [[s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns] for s in (p.stat() for p in paths)]


def identity(job, layout):
    return canonical([VERSION, job["stage"], job["profile"], job.get("tool"), layout])


def cached(db, item, job, layout):
    if db is None:
        return None
    return db.execute("SELECT named,text,review FROM readings WHERE blob=? AND identity=? AND raw=?",
                      (item["blob"], identity(job, layout), item["raw"])).fetchone()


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


def prepare(args, groups):
    requested = set(args.key_shaders or [])
    if requested - {f"{u['eid']}:{g['program']['stage']}" for g in groups.values() for u in g["uses"]}:
        raise ValueError("Key shader is not present in this receipt")
    if args.symbols and not args.raw:
        raise ValueError("--symbols is for one explicit bytecode input; use --metadata for RDC")
    blobs = {item["blob"] for item in groups.values()}
    index = load_index(args.metadata, blobs) if args.metadata else {}
    single = parameters(read_json(args.symbols)) if args.symbols else None
    if single or index:
        command = ruri_command(args.ruri, args.dotnet)
        tool = ruri_version(Path(command[-1]))
    draws = defaultdict(set)
    for item in groups.values():
        for use in item["uses"]:
            draws[use["eid"]].add(item["blob"])
    jobs, unique, tasks = [], {}, []
    args.work.mkdir(parents=True, exist_ok=False)
    with cache(args) as db, ThreadPoolExecutor(max_workers=3) as pool:
        for key, item in groups.items():
            blob, raw, prog = item["blob"], item["raw"], item["program"]
            layout, warning = single, None
            if args.metadata:
                others = [draws[u["eid"]] - {blob} for u in item["uses"]]
                layout, warning = resolve(index.get(blob, []), others or [set()])
            # Several SIDs can refer to exactly the same compiled program.
            signature = (blob, canonical(layout), raw, warning)
            required = (args.scope == "full" or bool(args.raw)
                        or any(f"{u['eid']}:{prog['stage']}" in requested for u in item["uses"]))
            if signature in unique:
                job = unique[signature]
                job["members"].append(key)
                job["uses"].extend(item["uses"])
                job["required"] |= required
                continue
            job = dict(id=key, stage=prog["stage"], profile=prog["profile"], members=[key],
                       uses=list(item["uses"]), required=required, cached=False, named=False)
            unique[signature] = job
            jobs.append(job)
            folder = args.work / key
            folder.mkdir()
            write(folder / RAW, raw)
            (folder / "program.bin").write_bytes(blob)
            if warning:
                job["warning"] = warning
            if layout:
                job["tool"] = tool
                write(folder / "symbols.json", layout)
            hit = None if warning else cached(db, item, job, layout)
            if hit:
                named, text, review = hit
                if named:
                    check_interface(raw, named)
                    write(folder / NAMED, named)
                    job["named"] = True
                if text:
                    review = json.loads(review)
                    validate(raw, named, text, review)
                    if args.scope != "full" or review["scope"] == "full":
                        write(folder / READING, text)
                        write(folder / "review.json", review)
                        job["cached"] = True
            if layout and not job["named"]:
                tasks.append((job, pool.submit(name_program, folder, item, command)))
        for job, future in tasks:
            warning = future.result()
            if warning:
                job["warning"] = warning
            else:
                job["named"] = True
    write(args.work / "requests.json", dict(version=VERSION, scope=args.scope, cache=not args.no_cache, jobs=jobs))
    return dict(scope=args.scope, required=sorted(requested), programs=len(jobs), named=sum(j["named"] for j in jobs),
                reused=sum(j["cached"] for j in jobs),
                pending=[j["id"] for j in jobs if not j["cached"] and j["required"]],
                candidates=[j["id"] for j in jobs if not j["cached"] and not j["required"]],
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
            if db is not None and (named or text) and not job.get("warning"):
                hit = cached(db, item, job, layout)
                if hit and hit[1] and (not text or json.loads(hit[2])["scope"] == "full" and review["scope"] != "full"):
                    continue  # An excerpt cannot displace a complete reading.
                reusable = static_review(review) if review else None
                db.execute("INSERT OR REPLACE INTO readings VALUES (?,?,?,?,?,?)",
                           (blob, identity(job, layout), raw, named, text, canonical(reusable)))
        if remaining:
            raise ValueError("Missing programs from reading plan")
        if missing or required:
            raise ValueError("Complete shader.readable.hlsl and review.json for: " + ", ".join(missing or sorted(required)))
    return dict(scope=plan["scope"], named=sum("named" in e for e in editions),
                readable=sum("readable" in e for e in editions), editions=editions)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("input", type=Path, help="study/shaders receipt, or a binary with --raw")
    common.add_argument("--raw", type=Path, help="Unmodified Ruri HLSL for an independent binary")
    common.add_argument("--work", type=Path, required=True)
    cache_options = common.add_mutually_exclusive_group()
    cache_options.add_argument("--cache-dir", type=Path)
    cache_options.add_argument("--no-cache", action="store_true")
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("prepare", parents=[common])
    p.add_argument("--scope", choices=("key", "full"))
    p.add_argument("--key-shaders", nargs="+", metavar="EID:STAGE")
    p.add_argument("--ruri", type=Path, default=os.environ.get("RURI_SHADER_DECOMPILER") or None)
    p.add_argument("--dotnet", type=Path)
    symbols = p.add_mutually_exclusive_group()
    symbols.add_argument("--metadata", type=Path)
    symbols.add_argument("--symbols", type=Path)
    done = commands.add_parser("finish", parents=[common])
    done.add_argument("--emit", action="store_true", help="Send validated editions to the RDC report builder")
    args = parser.parse_args()
    try:
        groups, request = inputs(args)
        if args.command == "prepare":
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
