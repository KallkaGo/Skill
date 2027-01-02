"""Export only selected programs. The installed shader-reconstruction Skill owns DXIL/DXBC decoding."""
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, asynccontextmanager, contextmanager
from pathlib import Path, PureWindowsPath
from queue import SimpleQueue

from language import tr
from fusion import FusionError, binding_summary, connect, read_many, unwrap


STAGES = ("ps", "vs", "hs", "ds", "gs", "cs")


def target(value):
    number, separator, stage = value.partition(":")
    if not separator or not number.isdecimal() or int(number) <= 0 or stage not in STAGES:
        raise ValueError("Expected EID:stage, for example 53:cs")
    return int(number), stage


def reconstruct_script():
    root = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    script = root / "skills/shader-reconstruction/scripts/reconstruct.py"
    if not script.is_file():
        raise FileNotFoundError(f"Install shader-reconstruction or set CODEX_HOME: {script}")
    return script


def tool_version(path):
    stat = path.stat()
    return [path.suffix.lower(), str(stat.st_dev), str(stat.st_ino), stat.st_size, str(stat.st_mtime_ns)]


def valid_program(program, stage):
    return (stage in STAGES and program.get("stage") == stage
            and isinstance(program.get("sid"), str) and program["sid"].strip()
            and isinstance(program.get("profile"), str) and re.fullmatch(stage + r"_\d+_\d+", program["profile"])
            and type(program.get("lines")) is int and program["lines"] > 0)


def reading_command(script, action, base, work, args, *options):
    # The executable is always from the installed Skill, never a path in a receipt.
    cmd = [sys.executable, "-B", "-X", "utf8", str(script), action, str(base), "--work", str(work), *options]
    directory = getattr(args, "shader_cache_dir", None) or getattr(args, "cache_dir", None)
    if getattr(args, "no_cache", False):
        cmd.append("--no-cache")
    elif directory:
        cmd.extend(["--cache-dir", str(directory)])
    return cmd


def reading_job(script, action, base, work, receipt, args, *options):
    cmd = reading_command(script, action, base, work, args, *options)
    result = subprocess.run(cmd, input=json.dumps(receipt), capture_output=True, encoding="utf-8")
    if result.returncode:
        raise ValueError(f"Shader {action}: {result.stderr.strip()}")
    return json.loads(result.stdout)


def load_readings(args, path, receipt, programs):
    """Import checked editions only for an explicitly selected study/shaders receipt."""
    plan = receipt.get("readingPlan")
    work = getattr(args, "reading_dir", None)
    if not plan and not work:
        return
    script = reconstruct_script().with_name("readable.py")
    work = work or path.with_suffix(".media") / "reading"
    request = dict(shaders=receipt["shaders"], readingPlan=plan)
    result = reading_job(script, "finish", path.resolve().parent, work, request, args, "--emit")
    for edition in result["editions"]:
        stage, uses = edition.pop("stage"), edition.pop("uses")
        for use in uses:
            program = programs[use["eid"], stage]
            if program["sid"] != use["sid"] or not program.get("_source"):
                raise ValueError(f"Wrong reading for E{use['eid']}:{stage}")
            program["_edition"] = edition


@contextmanager
def prepare_readings(cmd, work, result, scope, required):
    # Do not block replay on a busy helper's stdin or on large output/diagnostics.
    messages = SimpleQueue()

    def feed():
        try:
            with process.stdin as pipe:
                for line in iter(messages.get, None):
                    pipe.write(line + "\n")
                    pipe.flush()
        except BrokenPipeError:
            pass  # The helper's diagnostic below identifies the failed input.

    with (tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err,
          subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=out, stderr=err, encoding="utf-8") as process,
          ThreadPoolExecutor(max_workers=1) as writer):
        sent = writer.submit(feed)
        try:
            yield messages.put
            sent.result()
            if process.wait():
                err.seek(0)
                raise ValueError(f"Shader prepare: {err.read().decode('utf-8').strip()}")
            out.seek(0)
            plan = json.load(out)
            if (not isinstance(plan, dict) or plan.get("scope") != scope
                    or plan.get("required") != sorted(set(required))
                    or type(plan.get("programs")) is not int or plan["programs"] < 1
                    or not (work / "requests.json").is_file()):
                raise ValueError("Shader prepare: inconsistent reading plan")
            result["readingPlan"] = plan
        except BaseException:
            messages.put(None)
            if process.poll() is None:
                process.kill()
            raise


async def shaders(args, path, folder):
    async with shader_batch(args, path, folder) as result:
        return result


@asynccontextmanager
async def shader_batch(args, path, folder, *, bound=None):
    """Yield static sources first. Commit the reading plan only after the caller's media work."""
    with ExitStack() as tasks:
        result = await collect_shaders(args, path, folder, tasks, bound=bound)
        yield result


async def collect_shaders(args, path, folder, tasks, *, bound=None):
    programs = dict.fromkeys(target(v) for v in args.targets)
    script = reconstruct_script()
    helper = script.with_name("readable.py")
    mode = getattr(args, "readable", None)
    metadata = getattr(args, "metadata", None)
    focus = [target(v) for v in getattr(args, "key_shaders", None) or ()]
    if mode == "off" and (focus or metadata):
        raise ValueError("--metadata and --key-shaders require reading mode")
    if mode != "off" and (mode or focus or metadata) and not helper.is_file():
        raise FileNotFoundError(f"Update shader-reconstruction: {helper}")
    if metadata and not metadata.exists():
        raise FileNotFoundError(metadata)
    if any(pair not in programs for pair in focus):
        raise ValueError("--key-shaders must be selected EID:stage pairs")
    ruri = args.ruri or os.environ.get("RURI_SHADER_DECOMPILER")
    if not ruri or not Path(ruri).is_file():
        raise ValueError("Set --ruri or RURI_SHADER_DECOMPILER to the existing Ruri executable or DLL")
    ruri = Path(ruri).resolve()
    versions = dict(wrapper=tool_version(script), ruri=tool_version(ruri))
    if ruri.suffix.lower() == ".exe" and ruri.with_suffix(".dll").is_file():
        versions["assembly"] = tool_version(ruri.with_suffix(".dll"))
    cache = getattr(args, "cache", None)
    records = {}
    folder.mkdir()
    if cache is not None:
        cache.recovery.produced.append(folder)

    def reconstruct(eid, stage, sid, blob):
        dest = folder / f"E{eid}-{stage}"
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(script), str(dest.with_suffix(".bin")),
                                 str(dest), "--ruri", str(ruri), "--expect-stage", stage],
                                capture_output=True, encoding="utf-8")
        if result.returncode:
            raise RuntimeError(f"E{eid}:{stage} reconstruction failed: {result.stderr.strip()}")
        receipt = json.loads(result.stdout)
        hlsl = (dest / "shader.raw.hlsl").read_bytes().decode("utf-8")
        record = dict(stage=receipt["program"]["stage"], sid=sid, profile=receipt["program"]["profile"],
                      hlsl=hlsl, lines=len(hlsl.splitlines()),
                      binary=base64.b64encode(blob).decode("ascii"))
        if receipt["status"] != "generated" or not hlsl.strip() or not valid_program(record, stage):
            raise ValueError(f"E{eid}:{stage}: inconsistent reconstruction receipt")
        return record

    # Only local processes run concurrently. Consume completions and update SQLite on this thread.
    ready, jobs, by_blob = SimpleQueue(), {}, {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        async with connect(path, args.window_id, cache=cache) as query:
            can_export = False
            if bound is None and cache is not None:
                bound = {}
                requests = [dict(event_id=e) for e in dict.fromkeys(e for e, _ in programs)]
                async for request, item in read_many(query, "get_bindings", requests):
                    eid = request["event_id"]
                    bound[eid] = binding_summary(unwrap(item), eid)["shaders"]
            for eid, stage in programs:
                # A shader may serve many events. Share only the program, never its bindings.
                if bound is not None:
                    sid = bound[eid].get(stage)
                    if not sid:
                        raise FusionError(f"No bound shader for E{eid}:{stage}")
                    programs[eid, stage] = sid
                    if (stage, sid) in records:
                        continue
                    saved = cache.get("reconstruction", dict(stage=stage, sid=sid, tools=versions)) if cache else None
                    if saved is not None:
                        if (not valid_program(saved, stage) or saved["sid"] != sid
                                or not isinstance(saved.get("hlsl"), str) or not saved["hlsl"].strip()
                                or len(saved["hlsl"].splitlines()) != saved["lines"]):
                            raise ValueError(f"E{eid}:{stage}: inconsistent cached reconstruction")
                        records[stage, sid] = saved
                        continue
                if not can_export:
                    listing = unwrap(await query("list_backend_tools"))
                    if not any(t["name"] == "export_shader_raw_bytes" for t in listing["tools"]):
                        raise FusionError("This Fusion GUI cannot export shader bytecode")
                    can_export = True
                dest = folder / f"E{eid}-{stage}.bin"
                raw = unwrap(await query("call_backend_tool", tool_name="export_shader_raw_bytes",
                                         arguments=dict(eid=eid, stage=stage, dest=str(dest))))
                if "result" in raw:
                    raw = unwrap(raw["result"])
                if (raw["eid"] != eid or raw["stage"] != stage or not dest.samefile(raw["dest"])
                        or raw["byte_count"] != dest.stat().st_size
                        or (bound is not None and raw["shader"]["sid"] != programs[eid, stage])):
                    raise FusionError(f"Wrong shader export for E{eid}:{stage}")
                programs[eid, stage] = sid = raw["shader"]["sid"]
                if (stage, sid) not in jobs:
                    # Only share raw decompilation across independently confirmed SIDs.
                    # Symbol layouts and per-draw bindings are resolved later, per use.
                    blob = dest.read_bytes()
                    task = by_blob.get((stage, blob))
                    if task is None:
                        task = pool.submit(reconstruct, eid, stage, sid, blob)
                        if bound is not None:
                            by_blob[stage, blob] = task
                    jobs[stage, sid] = task
                    records[stage, sid] = None

        entries, groups = [], {}
        for (eid, stage), sid in programs.items():
            key = stage, sid
            source = folder / f"E{eid}-{stage}" / "shader.raw.hlsl"
            entry = dict(eid=eid, stage=stage, sid=sid, file=source.relative_to(folder.parent).as_posix())
            uses = groups.setdefault(key, [])
            if not uses:
                binary = source.parent.with_suffix(".bin")
                if key in jobs:
                    entry["bytecode"] = binary.relative_to(folder.parent).as_posix()
                elif records[key].get("binary"):
                    with binary.open("xb") as f:
                        f.write(base64.b64decode(records[key]["binary"], validate=True))
                    entry["bytecode"] = binary.relative_to(folder.parent).as_posix()
            elif "bytecode" in uses[0]:
                entry["bytecode"] = uses[0]["bytecode"]
            uses.append(entry)
            entries.append(entry)

        result = dict(shaders=entries)
        send, stream = None, False
        complete = all("bytecode" in e for e in entries)
        # Legacy raw-only replay cache: keep the raw receipt unless a reading was requested.
        if mode != "off" and helper.is_file() and (complete or mode or metadata or focus):
            work = folder / "reading"
            required = [f"{eid}:{stage}" for eid, stage in focus]
            options = ["--scope", mode or "key", "--ruri", str(ruri)]
            if metadata:
                options.extend(["--metadata", str(metadata)])
            if required:
                options.extend(["--key-shaders", *required])
            stream = complete and helper.with_name("worklist.py").is_file()
            if stream:
                options.append("--stream")
            cmd = reading_command(helper, "prepare", folder.parent, work, args, *options)
            send = tasks.enter_context(prepare_readings(cmd, work, result, mode or "key", required))
            # Older helpers ignore extra receipt fields but reject unknown CLI options.
            header = dict(result, readingPlan={"lang": getattr(args, "lang", "en")})
            if stream:
                send(json.dumps(header))

        # Publish completed key programs first, including byte-identical siblings.
        # Do not reorder GUI seeks, change representative IDs or wait for unfinished keys.
        priority = {(stage, programs[eid, stage]) for eid, stage in focus}
        preferred = {jobs[k] for k in priority if k in jobs}
        for key in sorted(groups, key=lambda k: k not in priority and jobs.get(k) not in preferred):
            if key in jobs:
                jobs[key].add_done_callback(lambda _, key=key: ready.put(key))
            else:
                ready.put(key)
        for _ in groups:
            key = ready.get()
            stage, sid = key
            if key in jobs:
                record = jobs[key].result()
                shared = record["sid"] != sid
                if shared:
                    record = dict(record, sid=sid)
                if cache is not None:
                    cache.put("reconstruction", dict(stage=stage, sid=sid, tools=versions), record)
            else:
                record = records[key]
                shared = True
            for i, entry in enumerate(groups[key]):
                if i or shared:
                    source = folder.parent / entry["file"]
                    source.parent.mkdir()
                    source.write_bytes(record["hlsl"].encode("utf-8"))
                entry.update(profile=record["profile"], lines=record["lines"])
                if stream and not i:
                    send(json.dumps(dict(eid=entry["eid"], stage=stage, profile=entry["profile"], lines=entry["lines"])))
        if send:
            if not stream:
                send(json.dumps(header))
            send(None)
    return result


def programs_from(path, receipt):
    """Only load verified local files, never source text supplied inline in a receipt."""
    base = path.resolve().parent
    programs, files = {}, {}
    for item in receipt["shaders"]:
        eid, stage = item.get("eid"), item.get("stage")
        if type(eid) is not int or eid <= 0 or not valid_program(item, stage):
            raise ValueError("Expected EID, stage, shader ID, matching profile and line count")
        if (eid, stage) in programs:
            raise ValueError(f"E{eid}:{stage}: duplicate shader receipt")
        program = {key: item[key] for key in ("sid", "profile", "lines")}
        programs[eid, stage] = program
        name = item.get("file")
        if name in ("", None):
            continue
        if (not isinstance(name, str) or ":" in name or "\0" in name or PureWindowsPath(name).anchor
                or ".." in PureWindowsPath(name).parts or Path(name).suffix.lower() != ".hlsl"):
            raise ValueError(f"E{eid}:{stage}: expected a relative HLSL file inside the receipt directory")
        try:
            source = (base / name).resolve()
            if not source.is_relative_to(base) or source.suffix.lower() != ".hlsl":
                raise ValueError(f"E{eid}:{stage}: HLSL outside the receipt directory")
            if source not in files:
                files[source] = (stage, item["sid"], source.read_text(encoding="utf-8-sig").splitlines())
        except FileNotFoundError:
            continue  # A legacy reading can still cite unreviewed line numbers.
        except (OSError, RuntimeError, UnicodeError):
            raise ValueError(f"E{eid}:{stage}: cannot read local UTF-8 HLSL") from None
        source_stage, source_sid, lines = files[source]
        if (source_stage, source_sid) != (stage, item["sid"]) or len(lines) != item["lines"]:
            raise ValueError(f"E{eid}:{stage}: HLSL conflicts with shader receipt")
        program["_source"] = lines
    return programs


def share_programs(programs, rows):
    """Resolve static source aliases before constant checks, not just during live collection."""
    shared = {}
    for (_, stage), program in programs.items():
        if not program.get("_source"):
            continue
        sid = program["sid"]
        prior = shared.setdefault((stage, sid), program)
        if prior["_source"] != program["_source"] or prior.get("profile") != program.get("profile"):
            raise ValueError(f"Conflicting sources for {stage} {sid}")
    for row in rows:
        for stage, sid in (row.get("bound") or {}).get("shaders", {}).items():
            if (stage, sid) in shared:
                # Never copy bindings, constants, or an explicit receipt from a different program.
                programs.setdefault((row["eid"], stage), shared[stage, sid])


def attach_programs(spec, programs):
    """Pool complete source once per stage/SID. Keep bindings and readings event-local."""
    sources, by_event = {}, {}
    for (eid, stage), program in programs.items():
        sid = program["sid"]
        by_event.setdefault(eid, {})[stage] = sid
        if not program.get("_source"):
            continue
        key = (stage, sid)
        old = sources.get(key)
        if old and old["_source"] != program["_source"]:
            raise ValueError(f"E{eid}:{stage}: conflicting sources for {sid}; select matching receipts")
        if not old or not old.get("_edition"):
            sources[key] = program

    pool, indices = [], {}
    for node in spec["nodes"]:
        for op in node["ops"]:
            if op["type"] not in ("Draw", "Dispatch") or "IndirectDispatchMesh(" in op["name"]:
                continue
            eid = op["eid"]
            bound = op.get("bound", {}).get("shaders")
            received = by_event.get(eid, {})
            if bound is not None:
                for stage, sid in received.items():
                    if bound.get(stage) != sid:
                        raise ValueError(f"E{eid}:{stage}: shader receipt conflicts with bound program")
            elif not received and eid != node["eid"]:
                continue  # Uninspected event in a range, not a preview anchor.
            refs = op["shaderRefs"] = []
            for stage in STAGES:
                sid = (bound if bound is not None else received).get(stage)
                if not sid:
                    continue
                key = (stage, sid)
                if key not in indices:
                    entry = dict(stage=stage, sid=sid)
                    source = sources.get(key)
                    if source:
                        entry.update(profile=source.get("profile"), text="\n".join(source["_source"]))
                        entry.update(source.get("_edition", {}))
                    indices[key] = len(pool)
                    pool.append(entry)
                refs.append(indices[key])
    spec["shaderPrograms"] = pool


def reader_spec(spec):
    """Keep evidence in local receipts. The page needs only checked HLSL and its binding-to-section map."""
    def public_program(program):
        result = {k: program[k] for k in ("stage", "sid", "profile") if k in program}
        reading = program.get("readable")
        if reading:
            sections = [dict(title=s["title"], span=s["span"], ranges=s.get("raw", s.get("ranges", [])))
                        for s in reading["sections"]]
            result["readable"] = dict(text=reading["text"], scope=reading["scope"],
                                      focus=reading["focus"], sections=sections)
        return result

    data = dict(spec)
    if "shaderPrograms" in data:
        data["shaderPrograms"] = [public_program(p) for p in data["shaderPrograms"]]
    if "nodes" in data:
        data["nodes"] = [dict(n, code=[c for c in n["code"] if c["kind"] == "reading"]) if n.get("code") else n
                         for n in data["nodes"]]
    return data


def shader_digest(programs):
    """Line locators, not a data-flow analysis. Keep a bounded sample of each kind of evidence."""
    groups = {}
    for (eid, stage), program in programs.items():
        groups.setdefault((stage, program["sid"]), []).append(eid)
    digest = []
    for (stage, sid), eids in groups.items():
        program = next((programs[e, stage] for e in eids if programs[e, stage].get("_source")),
                       programs[eids[0], stage])
        events = ",".join(f"E{e}" for e in eids)
        digest.append(f"## {events} {stage} {sid} {program['profile']} L1–{program['lines']}")
        source = program.get("_source")
        if not source:
            digest.append(tr("Local HLSL unavailable", "缺少本地 HLSL"))
            continue
        selected = set()
        for pattern, limit in (
            (r"\bregister\s*\(\s*[tu]\d+|:\s*SV_(?:Target|Depth|Position)", 12),
            (r"\.\s*(?:Sample|Gather|Load)\w*\s*\(", 10),
            (r"\b(?:discard|clip|if|switch)\b", 4),
            (r"\b(?:mad|dot|lerp|pow|clamp|saturate|normalize|rsqrt)\s*\(", 6),
            (r"^(?:SV_\w+|gl_\w+|TEXCOORD\w*)(?:\.\w+)?\s*=(?!\s*stage_input\.)"
             r"|\.\s*Store\w*\(|\]\s*=(?!=)|^return\b", 16),
        ):
            match = re.compile(pattern, re.I).search
            hits = [i for i, line in enumerate(source) if match(line.strip())]
            selected.update(hits[:limit // 2] + hits[-limit // 2:])
        if not selected:
            selected.update(range(max(0, len(source) - 8), len(source)))
        previous = -1
        for i in sorted(selected):
            line = source[i].strip()
            prefix = "… " if i > previous + 1 else ""
            digest.append(f"{prefix}L{i+1} {line if len(line) <= 200 else line[:200] + '…'}")
            previous = i
        if previous < len(source) - 1:
            digest.append("…")
    return "\n".join(digest)


def interval(span, size):
    return (isinstance(span, list) and len(span) == 2 and all(type(n) is int for n in span)
            and 1 <= span[0] <= span[1] <= size)


def quote(program, first, last, match):
    """Build a recipe citation from a reviewed source range, not a paraphrase."""
    source = program.get("_source")
    if not source or not interval([first, last], len(source)):
        raise ValueError(f"Missing local HLSL or invalid range L{first}–{last}")
    text = "\n".join(source[first-1:last]) + "\n"
    if not isinstance(match, str) or not match.strip() or match not in text:
        raise ValueError(f"Expected HLSL expression missing at L{first}–{last}")
    return [first, last, text]


def expand_steps(eid, code, programs):
    """Expand study-only shorthand into a normal, independently checkable recipe."""
    stage = code.get("stage")
    program = programs.get((eid, stage)) if isinstance(stage, str) else None
    if not program or code.get("sid", program["sid"]) != program["sid"]:
        raise ValueError(f"E{eid}: shader stage or SID does not match this event")
    parts = code.get("parts")
    if not isinstance(parts, list) or not parts or "reading" in code or "steps" in code:
        raise ValueError(f"E{eid}: supply non-empty parts instead of reading and steps")
    lines, steps = [], []
    for part in parts:
        if (not isinstance(part, list) or len(part) < 3 or not isinstance(part[0], list)
                or not all(isinstance(s, str) for s in part[0])
                or not all(isinstance(ref, list) and len(ref) == 3 for ref in part[2:])):
            raise ValueError(f"E{eid}: expected [lines, fact, [first, last, expression], ...]")
        start = len(lines) + 1
        lines.extend(part[0])
        steps.append(dict(span=[start, len(lines)], fact=part[1],
                          refs=[quote(program, *ref) for ref in part[2:]]))
    result = dict(code, sid=program["sid"], reading=lines, steps=steps)
    del result["parts"]
    result.setdefault("focus", next((i for i in range(len(lines), 0, -1) if lines[i-1].strip()), 0))
    reading(eid, result, programs)
    return result


def explanation(eid, code, lines, source):
    if source is None:
        raise ValueError(f"E{eid}: computation steps require the local HLSL file")
    if not isinstance(code["steps"], list) or not code["steps"]:
        raise ValueError(f"E{eid}: expected non-empty computation steps")
    covered, steps, ranges = set(), [], []
    for step in code["steps"]:
        if (not isinstance(step, dict) or not interval(step.get("span"), len(lines))
                or not isinstance(step.get("fact"), str) or not step["fact"].strip()
                or not isinstance(step.get("refs"), list) or not step["refs"]):
            raise ValueError(f"E{eid}: each computation needs a reading span, fact and HLSL references")
        start, end = step["span"]
        span = range(start, end + 1)
        if not covered.isdisjoint(span) or not any(lines[i-1].strip() for i in span):
            raise ValueError(f"E{eid}: empty or overlapping computation at reading L{start}–{end}")
        covered.update(span)
        citations = []
        for ref in step["refs"]:
            if (not isinstance(ref, list) or len(ref) != 3 or not interval(ref[:2], len(source))
                    or not isinstance(ref[2], str) or not ref[2].strip()):
                raise ValueError(f"E{eid}: expected [first, last, exact HLSL text] inside the original")
            a, b, text = ref
            if [s.strip() for s in source[a-1:b]] != [s.strip() for s in text.splitlines()]:
                raise ValueError(f"E{eid}: HLSL quotation mismatch at L{a}–{b}")
            citations.append([a, b])
            if [a, b] not in ranges:
                ranges.append([a, b])
        steps.append(dict(span=step["span"], ranges=citations, fact=step["fact"]))
    if any(s.strip() and i not in covered for i, s in enumerate(lines, 1)):
        raise ValueError(f"E{eid}: every nonblank reading line must belong to a computation")
    if "ranges" in code and code["ranges"] != ranges:
        raise ValueError(f"E{eid}: omit ranges or match the referenced ranges in first-use order")
    return steps, ranges


def reading(eid, code, programs):
    program = programs.get((eid, code["stage"]))
    if program is None or program["sid"] != code["sid"]:
        raise ValueError(f"E{eid}: supply --shaders for this capture, stage and shader ID")
    lines = code["reading"]
    focus = code["focus"]
    if (not isinstance(lines, list) or not all(isinstance(s, str) and len(s.splitlines()) <= 1 for s in lines)
            or type(focus) is not int or not 1 <= focus <= len(lines) <= 120 or not lines[focus-1].strip()):
        raise ValueError(f"E{eid}: expected HLSL lines and a one-based reading focus")
    if (not isinstance(code.get("why"), str) or not code["why"].strip()
            or any(not isinstance(code.get(k, ""), str) for k in ("inference", "fixed"))):
        raise ValueError(f"E{eid}: explain the computation in why; use text for inference and fixed")
    source = program.get("_source")
    if "steps" in code:
        if code.get("mode", "reading") != "reading" or any(k in code for k in ("first", "last", "file_index")):
            raise ValueError(f"E{eid}: do not mix source excerpts and reading steps")
        steps, ranges = explanation(eid, code, lines, source)
        check = tr("Source excerpts verified", "已核对原稿引文")
    else:
        steps, ranges = [], code.get("ranges")
        if (not isinstance(ranges, list) or not ranges
                or any(not interval(r, program["lines"]) for r in ranges)):
            raise ValueError(f"E{eid}: cite valid reconstructed HLSL line ranges")
        check = tr("Unverified: source unavailable", "未复核：缺少原稿") if source is None else tr("Only source line ranges verified", "仅核对原稿行范围")
    return dict(kind="reading", stage=code["stage"], sid=program["sid"], profile=program["profile"],
                focus=focus, ranges=ranges, why=code["why"], check=check, steps=steps,
                inference=code.get("inference", ""), fixed=code.get("fixed", ""),
                lines=[dict(line=i, text=s) for i, s in enumerate(lines, 1)])
