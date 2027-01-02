"""Per-work-directory dispatch. Readers can start before the final receipt is available."""
from contextlib import contextmanager
import json
import re
import sqlite3

from assist import repetitions, scaffold
from compose import assemble
from reading_cache import cache, directory, peers, reusable, save
from review import static_review, validate
from slices import slice_text
from unity_symbols import canonical, local_file, read_json
import variants


FILE = ".worklist.sqlite"
RAW, NAMED, READING = "shader.raw.hlsl", "shader.named.hlsl", "shader.readable.hlsl"


def source(path):
    return "\n".join(path.read_text(encoding="utf-8-sig").splitlines())


def write(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as f:
        f.write(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2) + "\n")


@contextmanager
def connect(work, create=False):
    path = work / FILE
    if path.is_symlink():
        raise ValueError("Refusing a linked worklist")
    if not create and not path.is_file():
        raise ValueError("No worklist yet; check the prepare command and --work path")
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute("PRAGMA trusted_schema=OFF")
            yield db
    finally:
        db.close()


@contextmanager
def preparing(args):
    with connect(args.work, True) as db:
        db.execute("CREATE TABLE plan (state TEXT, scope TEXT, library TEXT)")
        db.execute("INSERT INTO plan VALUES ('preparing',?,?)",
                   (args.scope, None if args.no_cache else str(directory(args))))
        db.execute("""CREATE TABLE tasks (id TEXT PRIMARY KEY, job TEXT, required INTEGER, cost INTEGER,
                    blob BLOB, raw TEXT, named TEXT, layout TEXT, owner TEXT UNIQUE, text TEXT, review TEXT,
                    offers TEXT)""")
    try:
        yield
    except BaseException:
        with connect(args.work) as db:
            db.execute("UPDATE plan SET state='failed'")
        raise
    with connect(args.work) as db:
        db.execute("UPDATE plan SET state='ready'")


def publish(folder, job, item, layout, named, text, review):
    lang = job.setdefault("lang", "en")
    raw = item["raw"]
    cost = len(raw.splitlines()) + 4 * raw.count(".Sample") + 2 * raw.count("if (")
    if not text:
        fields = scaffold(raw, named, layout, lang=lang)
        if fields:
            write(folder / "bindings.hlsl", fields)
        hints = repetitions(raw)
        write(folder / "assist.json", dict(cost=cost, repetitions=hints))
        if job["required"]:
            write(folder / "focus.txt", slice_text(raw, hints=hints, lang=lang))
    # Nothing is visible to a worker until all of this program's files are closed.
    with connect(folder.parent) as db:
        db.execute("""INSERT INTO tasks (id,job,required,cost,blob,raw,named,layout,text,review)
                      VALUES (?,?,?,?,?,?,?,?,?,?)""",
                   (job["id"], canonical(job), job["required"], cost, item["blob"], raw, named,
                    canonical(layout), text, canonical(review) if review else None))


def ordered(db):
    return db.execute("SELECT id,required,owner FROM tasks WHERE text IS NULL "
                      "ORDER BY required DESC,cost DESC,id").fetchall()


def status(work):
    with connect(work) as db:
        db.execute("BEGIN")
        plan = db.execute("SELECT * FROM plan").fetchone()
        rows = ordered(db)
        return dict(state=plan["state"], scope=plan["scope"],
                    checked=db.execute("SELECT count(*) FROM tasks WHERE text IS NOT NULL").fetchone()[0],
                    active={r["owner"]: r["id"] for r in rows if r["owner"]},
                    pending=[r["id"] for r in rows if r["required"] and not r["owner"]],
                    candidates=[r["id"] for r in rows if not r["required"] and not r["owner"]])


def claim(db, rows, worker, key):
    mine = next((r for r in rows if r["owner"] == worker), None)
    if mine:
        if key and mine["id"] != key:
            raise ValueError(f"Check or release {mine['id']} first")
        return mine["id"]
    free = [r for r in rows if not r["owner"] and (r["id"] == key if key else r["required"])]
    if not free:
        if key:
            raise ValueError(f"{key} is not available: check its ID, completion and owner")
        return None
    # Start independent families first. Never idle just because a sibling is still being written.
    pick = free[0]
    if len(free) > 1:
        busy = [(json.loads(r["job"])["profile"], variants.features(r["raw"]))
                for r in db.execute("SELECT job, raw FROM tasks WHERE owner IS NOT NULL")]
        if busy:
            for row in free:
                job, raw = db.execute("SELECT job,raw FROM tasks WHERE id=?", (row["id"],)).fetchone()
                profile = json.loads(job)["profile"]
                sketch = variants.features(raw)
                if not any(p == profile and variants.similarity(sketch, f) >= variants.RELATED for p, f in busy):
                    pick = row
                    break
    db.execute("UPDATE tasks SET owner=? WHERE id=?", (worker, pick["id"]))
    return pick["id"]


def verify_inputs(row, folder, job):
    if (canonical(job) != row["job"] or
            local_file(folder, "program.bin", (".bin",)).read_bytes() != row["blob"] or
            source(local_file(folder, RAW, (".hlsl",))) != row["raw"] or
            (job["named"] and source(local_file(folder, NAMED, (".hlsl",))) != row["named"]) or
            (row["layout"] != "null" and canonical(read_json(local_file(folder, "symbols.json", (".json",)))) != row["layout"])):
        raise ValueError(f"{job['id']}: original sources or layout changed; prepare a new work directory")


def focus(args):
    """Inspect a published task without acquiring it, changing its review or opening a library."""
    with connect(args.work) as db:
        if db.execute("SELECT state FROM plan").fetchone()[0] == "failed":
            raise ValueError("Preparation failed; discard the incomplete worklist")
        row = db.execute("SELECT * FROM tasks WHERE id=?", (args.job,)).fetchone()
        if not row or not re.fullmatch(r"shader|E[0-9]+-[a-z]+", args.job):
            raise ValueError("Select a published job ID from status")
        job = json.loads(row["job"])
        verify_inputs(row, args.work / args.job, job)
    kind = "named" if args.named else "raw"
    if not row[kind]:
        raise ValueError(f"No {kind} source for {args.job}")
    lang = getattr(args, "lang", None) or job.get("lang", "zh")
    return slice_text(row[kind], lines=args.lines, depth=args.depth, kind=kind, lang=lang)


def confirm(work, plan):
    if not (work / FILE).exists():  # Work prepared by earlier versions remains usable.
        return
    with connect(work) as db:
        header = db.execute("SELECT * FROM plan").fetchone()
        if (header["state"] != "ready" or header["scope"] != plan["scope"]
                or bool(header["library"]) != plan["cache"]):
            raise ValueError("Worklist is not ready or settings changed")
        for job in plan["jobs"]:
            key = job["id"]
            row = db.execute("SELECT * FROM tasks WHERE id=?", (key,)).fetchone()
            if not row or not re.fullmatch(r"shader|E[0-9]+-[a-z]+", key):
                raise ValueError(f"Unknown program: {key}")
            if row["owner"]:
                raise ValueError(f"Check or release {key} before finishing")
            folder = work / key
            verify_inputs(row, folder, job)
            if (folder / "parts.json").exists():
                if row["text"] is None:
                    raise ValueError(f"Check {key} to assemble parts.json before finishing")
                assemble_files(row, folder, header["scope"], publish=False)


def donors(db, library, job, blob):
    for r in db.execute("SELECT job,raw,named,layout,text,review FROM tasks WHERE text IS NOT NULL AND blob<>?",
                        (blob,)):
        other = json.loads(r["job"])
        if (other["profile"] == job["profile"] and other.get("tool") == job.get("tool")
                and reusable(other, r["raw"])):
            yield r["raw"], r["named"], json.loads(r["layout"]), r["text"], json.loads(r["review"])
    yield from peers(library, job, blob)


def frozen_offers(row, folder):
    offers = json.loads(row["offers"] or "[]")
    path = folder / "reuse.json"
    if path.exists() and read_json(local_file(folder, path.name, (".json",))) != offers:
        raise ValueError("reuse.json changed; use an explicit code section to edit a candidate")
    return offers


def prepare_offers(db, library, row, job, folder):
    # Freeze indices on first claim. A later worker must not interpret a saved {reuse: n} differently.
    if row["offers"] is None:
        db.commit()  # Publish the claim before scanning peers: no writer lock while aligning HLSL.
        offers, changes = [], []
        if reusable(job, row["raw"]):
            offers, changes = variants.match(row["raw"], row["named"], json.loads(row["layout"]),
                                             donors(db, library, job, row["blob"]))
        saved = db.execute("UPDATE tasks SET offers=? WHERE id=? AND owner=? AND offers IS NULL",
                           (canonical(offers), job["id"], row["owner"]))
        if saved.rowcount and changes:
            write(folder / "changes.json", changes)
        row = db.execute("SELECT offers FROM tasks WHERE id=? AND owner=?", (job["id"], row["owner"])).fetchone()
        if row is None:
            raise ValueError("The job was released while looking for variants")
    offers = frozen_offers(row, folder)
    path = folder / "reuse.json"
    if offers and not path.exists():
        write(path, offers)
    return offers


def assemble_files(row, folder, scope, *, publish):
    raw, named = row["raw"], row["named"]
    parts = read_json(local_file(folder, "parts.json", (".json",)))
    bindings = ""
    if any(isinstance(s, dict) and s.get("bindings") for s in parts.get("sections", [])):
        # Older worklists have no language field and used Chinese comments.
        lang = json.loads(row["job"]).get("lang", "zh")
        bindings = scaffold(raw, named, json.loads(row["layout"]), lang=lang)
        if source(local_file(folder, "bindings.hlsl", (".hlsl",))) != bindings.rstrip("\n"):
            raise ValueError("bindings.hlsl changed; use an explicit code section to edit declarations")
    text, review = assemble(parts, raw, named, frozen_offers(row, folder), bindings)
    if scope == "full" and review["scope"] != "full":
        raise ValueError("Expected a full reconstruction")
    text = text.rstrip("\n")
    missing = []
    for name, data in [(READING, text), ("review.json", review)]:
        if publish and not (folder / name).exists():
            missing.append((name, data))
        else:
            path = local_file(folder, name, (".hlsl", ".json"))
            if (source(path) if name == READING else read_json(path)) != data:
                raise ValueError(f"{name} differs from parts.json; keep one authoring method")
    for name, data in missing:
        write(folder / name, data)
    return text, review


def check(db, library, row, job, folder, scope):
    raw, named, layout = row["raw"], row["named"], json.loads(row["layout"])
    if (folder / "parts.json").exists():
        text, review = assemble_files(row, folder, scope, publish=True)
    else:
        text = source(local_file(folder, READING, (".hlsl",)))
        review = read_json(local_file(folder, "review.json", (".json",)))
        validate(raw, named, text, review)
        if scope == "full" and review["scope"] != "full":
            raise ValueError("Expected a full reconstruction")
    save(library, job, row["blob"], layout, raw, named, text, review)
    db.execute("UPDATE tasks SET text=?, review=?, owner=NULL WHERE id=?",
               (text, canonical(static_review(review)), job["id"]))
    return dict(status="checked", id=job["id"], scope=review["scope"], sections=len(review["sections"]))


def check_many(args):
    # A bad citation must not roll back other programs or leave an implicit claim behind.
    checked, failed = [], {}
    for key in dict.fromkeys(args.jobs):
        try:
            if not key:
                raise ValueError("Expected an explicit job ID")
            checked.append(dispatch(args, batch_id=key))
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            failed[key] = f"{type(exc).__name__}: {exc}"
    return dict(checked=checked, failed=failed)


def dispatch(args, *, batch_id=None):
    if args.command == "status":
        return status(args.work)
    with connect(args.work) as db:
        db.execute("BEGIN IMMEDIATE")
        plan = db.execute("SELECT * FROM plan").fetchone()
        if plan["state"] == "failed":
            raise ValueError("Preparation failed; use a fresh work directory")
        if not args.worker.strip():
            raise ValueError("Expected a worker name")
        key = args.job if batch_id is None else batch_id
        if args.command == "next" or batch_id is not None:
            rows = ordered(db)
            key = claim(db, rows, args.worker, key)
            if not key:
                more = plan["state"] != "ready" or any(r["required"] for r in rows)
                return dict(status="waiting" if more else "complete")
        row = db.execute("SELECT * FROM tasks WHERE id=? AND owner=?", (key, args.worker)).fetchone()
        if not row or not re.fullmatch(r"shader|E[0-9]+-[a-z]+", key):
            raise ValueError("Job is not claimed by this worker")
        if args.command == "release":
            refresh = row["offers"] == "[]" and not (args.work / key / "changes.json").exists()
            db.execute("UPDATE tasks SET owner=NULL, offers=? WHERE id=?", (None if refresh else row["offers"], key))
            return dict(status="released", id=key)
        job = json.loads(row["job"])
        folder = args.work / key
        verify_inputs(row, folder, job)
        if plan["library"] and not args.no_cache and str(directory(args)) != plan["library"]:
            raise ValueError("Use the same --cache-dir as prepare, or pass --no-cache")
        with cache(args, bool(plan["library"])) as library:
            if args.command == "check":
                return check(db, library, row, job, folder, plan["scope"])
            offers = prepare_offers(db, library, row, job, folder)
            return dict(status="claimed", job=job, work=str(folder), cost=row["cost"],
                        offers=len(offers), functions=sum(len(o["functions"]) for o in offers),
                        changes=(folder / "changes.json").is_file())
