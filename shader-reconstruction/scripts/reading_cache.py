"""Workspace library of reviewed calculations. No capture identities or live draw values."""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3

from review import bindings, static_review
from unity_symbols import canonical

VERSION = 1


def directory(args):
    return (args.cache_dir or Path.cwd() / "analysis").resolve()


@contextmanager
def cache(args, enabled=True):
    if args.no_cache or not enabled:
        yield None
        return
    folder = directory(args)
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


def identity(job, layout):
    return canonical([VERSION, job["stage"], job["profile"], job.get("tool"), layout])


def reusable(job, raw):
    # Unity also emits empty parameter tables for programs with no resources, e.g. a depth-only pass.
    return not job.get("warning") or (job["warning"] == "no named bindings" and not bindings(raw))


def cached(db, item, job, layout):
    if db is None or not reusable(job, item["raw"]):
        return None
    return db.execute("SELECT named,text,review FROM readings WHERE blob=? AND identity=? AND raw=?",
                      (item["blob"], identity(job, layout), item["raw"])).fetchone()


def save(db, job, blob, layout, raw, named, text, review):
    if db is None or not (named or text) or not reusable(job, raw):
        return
    # Another worker may have finished a full version since prepare. Do not downgrade it.
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    key = blob, identity(job, layout)
    existing = db.execute("SELECT raw,named,text,review FROM readings WHERE blob=? AND identity=?", key).fetchone()
    value = raw, named, text, canonical(static_review(review)) if review else None
    if existing == value:
        return
    if existing and existing[2] and (not text or
            (review["scope"] != "full" and json.loads(existing[3])["scope"] == "full")):
        return
    db.execute("INSERT OR REPLACE INTO readings VALUES (?,?,?,?,?,?)", (*key, *value))


def peers(db, job, blob):
    if db is None:
        return
    prefix = canonical([VERSION, job["stage"], job["profile"], job.get("tool")])[:-1] + ","
    rows = db.execute("SELECT identity,raw,named,text,review FROM readings "
                      "WHERE substr(identity,1,?)=? AND text IS NOT NULL AND blob<>?",
                      (len(prefix), prefix, blob))
    for key, raw, named, text, review in rows:
        yield raw, named, json.loads(key)[-1], text, json.loads(review)
