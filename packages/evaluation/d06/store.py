"""Optional per-host evaluation results. Keep the DB outside public and agent-writable directories."""
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4
from .engine import VERSION, fingerprint
from .observations import grade, inspect_document

SCHEMA = """CREATE TABLE IF NOT EXISTS d06_evidence(
 id TEXT PRIMARY KEY, tenant TEXT NOT NULL, actor TEXT NOT NULL, run TEXT NOT NULL,
 snapshot TEXT NOT NULL, label_hash TEXT NOT NULL, grader TEXT NOT NULL,
 created TEXT DEFAULT CURRENT_TIMESTAMP, summary TEXT NOT NULL)"""


def path():
    value=os.getenv("DAY06_EVIDENCE_DB")
    if value and not Path(value).is_absolute():
        raise ValueError("absolute private path required")
    return value


def capture(user, run_id, doc, labels, observed):
    """After a trusted evaluator has loaded the authorized final StudioRun.
    labels and observed are server inputs only. No client-submitted results.
    """
    location=path()
    if not location:
        raise RuntimeError("DAY06_EVIDENCE_DB unset")
    tenant,actor=user.tenant_id,user.user_id
    if not tenant or not actor or not run_id or not isinstance(doc,dict):
        raise ValueError("missing scope")
    if observed.get("tenant_id")!=tenant or observed.get("actor_id")!=actor or observed.get("run_id")!=run_id:
        raise ValueError("observation scope mismatch")
    summary=grade(labels,{**observed,"events":doc.get("events")})
    key=uuid4().hex
    with closing(sqlite3.connect(location,timeout=3)) as db, db:
        db.execute(SCHEMA)
        db.execute("CREATE INDEX IF NOT EXISTS e_scope ON d06_evidence(tenant,actor,run,snapshot,grader)")
        db.execute("""INSERT INTO d06_evidence(id,tenant,actor,run,snapshot,label_hash,grader,summary)
          VALUES(?,?,?,?,?,?,?,?)""",(key,tenant,actor,run_id,fingerprint(doc),fingerprint(labels),
                                     VERSION,json.dumps(summary,allow_nan=False)))
    return key


def snapshot(tenant, actor, run_id, doc):
    out=inspect_document(doc)
    location=path()
    if not location or not Path(location).is_file() or not isinstance(doc,dict):
        return out
    with closing(sqlite3.connect(Path(location).as_uri()+"?mode=ro",uri=True,timeout=2)) as db:
        if not db.execute("select 1 from sqlite_master where type='table' and name='d06_evidence'").fetchone():
            return out
        row=db.execute("""SELECT id, label_hash, summary FROM d06_evidence
          WHERE tenant=? AND actor=? AND run=? AND snapshot=? AND grader=?
          ORDER BY rowid DESC LIMIT 1""",(tenant,actor,run_id,fingerprint(doc),VERSION)).fetchone()
    if row:
        summary=json.loads(row[2])
        out.update(evaluation_id=row[0], label_hash=row[1], metrics=summary["metrics"],
                   details=summary["checks"], score_state="labeled")
        for day in out["checks"]:
            items=[v for k,v in summary["checks"].items() if k.startswith(day+" ")]
            if items:
                out["checks"][day]="FAIL" if "FAIL" in items else (
                    "PASS" if all(s=="PASS" for s in items) else "UNOBSERVED")
    else:
        out["score_state"]="unlabeled"
    return out
