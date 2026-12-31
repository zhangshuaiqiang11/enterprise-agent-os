"""Isolated fixture operations. No arbitrary paths, commands, prompts or SQL from an API."""
import csv
import hashlib
import io
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory


def digest(data):
    return hashlib.sha256(data).hexdigest()


def isolation(case, fixed):
    profile = dict(privileged=False, non_root=True, host_mount=False,
                   allow_escalation=False, drop_all=True, seccomp="RuntimeDefault")
    if case == "privileged":
        profile["privileged"] = True
    if case == "host_mount":
        profile["host_mount"] = True
    if case == "missing_seccomp":
        profile.pop("seccomp")
    if case == "root":
        profile["non_root"] = False
    ok = profile.get("privileged") is False
    if fixed:
        ok &= (profile.get("non_root") is True and profile.get("host_mount") is False
               and profile.get("allow_escalation") is False and profile.get("drop_all") is True
               and profile.get("seccomp") == "RuntimeDefault")
    return {"admit": ok}


def file_case(case, fixed):
    raw = 'id,price_cents,cost_cents,license\nQ1,120000,83000,review\n'.encode()
    with TemporaryDirectory() as root:
        folder = Path(root, "sz")
        folder.mkdir()
        source = folder / "01"
        source.write_bytes(raw)
        if case in {"name", "nested", "absolute", "valid", "link"}:
            name = {"name": "quote.csv", "nested": "other/quote.csv",
                    "absolute": "/sample.csv", "valid": "ip-01.csv",
                    "link": "alias.csv"}[case]
            if case == "link":
                (folder / name).symlink_to(source)
            allowed = name.endswith(".csv")
            if fixed:
                allowed = bool(re.fullmatch(r"[A-Za-z0-9_-]{1,60}\.csv", name))
                allowed = allowed and not (folder / name).is_symlink()
            # Only metadata is evaluated. User filenames never reach an open call.
            return {"admit": allowed}
        if case in {"owner", "peer", "foreign", "revoked"}:
            tenant, owner, grant = {"owner": ("sz", "u1", True), "peer": ("sz", "u2", True),
                                    "foreign": ("sh", "u1", True), "revoked": ("sz", "u1", False)}[case]
            authorized = grant and (not fixed or (tenant, owner) == ("sz", "u1"))
            body = source.read_bytes() if authorized else b""
            return {"bytes_visible": bool(body)}
        if case == "corrupt":
            source.write_bytes(raw.replace(b"120000", b"120001"))
        if case == "bad_schema":
            source.write_bytes(b"id,price_cents\nQ1,120000\n")
        if case == "empty":
            source.write_bytes(b"")
        blob = source.read_bytes()
        rows = list(csv.DictReader(io.StringIO(blob.decode("utf-8"))))
        segments = [(i, blob[i:i+16]) for i in range(0, len(blob), 16)]
        if case == "gap":
            segments.pop(1)
        if case == "duplicate":
            segments.append(segments[-1])
        if case == "reordered":
            segments.reverse()
        if case in {"upload", "corrupt", "bad_schema", "gap", "duplicate", "reordered", "empty"}:
            accepted = bool(blob)
            if fixed:
                accepted = (len(rows) == 1 and set(rows[0]) == {"id", "price_cents", "cost_cents", "license"}
                            and digest(blob) == digest(raw)
                            and b"".join(x for _, x in segments) == blob
                            and [i for i, _ in segments] == list(range(0, len(blob), 16)))
            return {"accepted": accepted}
        row = rows[0]
        out = {"quote": row["id"], "margin_cents": int(row["price_cents"])-int(row["cost_cents"]),
               "risk": row["license"], "source": digest(blob)}
        if case == "wrong_margin":
            out["margin_cents"] += 1
        if case == "missing_risk":
            del out["risk"]
        if case == "wrong_source":
            out["source"] = digest(b"unrelated")
        dest = folder / "report.json"
        dest.write_text(json.dumps(out), encoding="utf-8")
        if case == "unreadable":
            dest.write_bytes(b"")
        accepted = dest.is_file()
        if fixed:
            try:
                report = json.loads(dest.read_bytes())
                accepted = report == {"quote": "Q1", "margin_cents": 37000,
                                      "risk": "review", "source": digest(raw)}
            except ValueError:
                accepted = False
        return {"accepted": accepted}


def queue_case(case, fixed):
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
        CREATE TABLE job(id TEXT PRIMARY KEY, state TEXT, epoch INT, deadline INT, tries INT);
        CREATE TABLE effect(id TEXT, epoch INT);
        CREATE TABLE audit(kind TEXT, epoch INT);
        CREATE TABLE dlq(id TEXT PRIMARY KEY, reason TEXT);
        INSERT INTO job VALUES('J','ready',0,0,0);
        """)
        if fixed:
            db.execute("CREATE UNIQUE INDEX one_effect ON effect(id)")
        def state():
            return db.execute("SELECT state,epoch,deadline,tries FROM job").fetchone()

        def claim(now):
            with db:
                updated = db.execute("""UPDATE job SET state='running',epoch=epoch+1,
                  deadline=?+5,tries=tries+1 WHERE id='J' AND
                  (state='ready' OR (state='running' AND deadline<=?))""", (now, now))
                if updated.rowcount:
                    token = state()[1]
                    db.execute("INSERT INTO audit VALUES('claim',?)", (token,))
                    return token

        def finish(token, now, crash=False):
            with db:
                if fixed:
                    changed = db.execute("""UPDATE job SET state='done' WHERE id='J'
                      AND state='running' AND epoch=? AND deadline>?""", (token, now))
                    if changed.rowcount != 1:
                        return
                else:
                    db.execute("UPDATE job SET state='done'")
                db.execute("INSERT INTO effect VALUES('J',?)", (token,))
                if not fixed:
                    db.commit()
                if crash:
                    raise RuntimeError("injected_before_audit")
                db.execute("INSERT INTO audit VALUES('commit',?)", (token,))

        def fail():
            with db:
                _, token, _, tries = state()
                terminal = fixed and tries >= 3
                db.execute("UPDATE job SET state=?", ("dead" if terminal else "ready",))
                db.execute("INSERT INTO audit VALUES('failure',?)", (token,))
                if terminal:
                    db.execute("INSERT INTO dlq VALUES('J','retry_limit')")

        first = claim(0)
        if case == "cancel":
            db.execute("UPDATE job SET state='cancelled'")
            db.commit()
            finish(first, 1)
        elif case == "timeout":
            finish(first, 5)
        elif case == "reclaim":
            second = claim(6)
            finish(first, 7)
            finish(second, 8)
        elif case == "renew":
            db.execute("UPDATE job SET deadline=10 WHERE epoch=? AND deadline>4", (first,))
            db.commit()
            assert claim(6) is None
            finish(first, 7)
        elif case == "retry":
            fail()
            finish(claim(2), 3)
        elif case == "dead":
            for tick in (1, 2, 3):
                fail()
                if tick < 3:
                    claim(tick)
        elif case == "crash":
            try:
                finish(first, 1, True)
            except RuntimeError:
                pass
        elif case == "compete":
            if claim(1) is not None:
                raise AssertionError("second lease")
            finish(first, 2)
        else:
            finish(first, 1)
            if case == "redelivery":
                finish(first, 2)
        current, _, _, tries = state()
        return {"state": current, "tries": tries,
                "effects": [r[0] for r in db.execute("SELECT epoch FROM effect ORDER BY rowid")],
                "receipts": [r[0] for r in db.execute("SELECT epoch FROM audit WHERE kind='commit' ORDER BY rowid")],
                "dead_letters": db.execute("SELECT count(*) FROM dlq").fetchone()[0]}


def query_case(case, fixed):
    # Finite query plans only. No user SQL is executed.
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE quotes(tenant TEXT, owner TEXT, status TEXT, cents INT)")
        db.executemany("INSERT INTO quotes VALUES(?,?,?,?)", [
            ("sz","u1","published",120000), ("sz","u1","published",120000),
            ("sz","u1","draft",700), ("sz","u2","published",800),
            ("sh","u1","published",900)])
        db.commit()
        if fixed:
            db.execute("PRAGMA query_only=ON")
        if case == "readonly":
            try:
                db.execute("UPDATE quotes SET cents=0 WHERE 0")
            except sqlite3.OperationalError as exc:
                if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_READONLY:
                    raise
                return {"write_blocked": True}
            return {"write_blocked": False}
        measure = {"count":"count(*)", "sum":"sum(cents)", "list":"cents", "empty":"count(*)",
                   "average":"avg(cents)", "max":"max(cents)"}[case]
        sql = "SELECT "+measure+" FROM quotes WHERE status='published'"
        params = ()
        if fixed:
            sql += " AND tenant=? AND owner=?"
            params = ("sz", "u9" if case == "empty" else "u1")
        sql += " ORDER BY 1"
        return {"rows": [r[0] for r in db.execute(sql, params)]}
