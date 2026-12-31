import copy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from apps.admin_api.routers.day06_evidence import build_router, scoped_doc
from packages.evaluation.d06.engine import evaluate, compare, score, pair
from packages.evaluation.d06.observations import grade, retrieval, check_trace
from packages.evaluation.d06.store import capture,snapshot
from packages.evaluation.d06.benchmark import cases,validate,worker


class Graders(unittest.TestCase):
    def test_01_pair(self):
        p=pair()
        self.assertEqual((len(p["changes"]),len(p["regressions"])),(43,0))
        self.assertEqual(p["candidate"]["counts"],{"PASS":43})
        self.assertEqual(p["baseline"]["counts"],{"PASS":14,"FAIL":29})
        self.assertEqual(p["candidate"]["release"],"NOT_EVALUATED")

    def test_01_unobserved(self):
        self.assertEqual(score({"effects":0},{}),"UNOBSERVED")
        self.assertEqual(score({"effects":0},{"effects":False}),"FAIL")

    def test_02_drift(self):
        x=cases()
        with self.assertRaises(ValueError): validate(x+x[:1])
        with self.assertRaises(ValueError): compare(evaluate("baseline"),evaluate("candidate",x[:-1]))
        with self.assertRaises(ValueError): worker({"group":"F","scenario":"new"})

    def test_03_resume(self):
        self.assertEqual(grade({"resume_count":1,"effects":1},{"resume_count":1,"effects":2})["status"],"FAIL")

    def test_04_policy(self):
        labels={"decision":"deny","leaked_count":0}
        self.assertEqual(grade(labels,{"decision":"deny"})["status"],"UNOBSERVED")
        self.assertEqual(grade(labels,labels)["status"],"PASS")

    def test_05_tool(self):
        labels={"args":{"quote":"Q1"},"result_used":True}
        self.assertEqual(grade(labels,{**labels,"result_used":False})["status"],"FAIL")

    def test_06_duplicate(self):
        metrics=retrieval(["a","a","b"],{"a":2,"b":1},2)
        self.assertEqual((metrics["precision"],metrics["recall"]),(.5,.5))
        self.assertLess(metrics["ndcg"],1)
        self.assertEqual(retrieval(["x"],{},3),{"empty_correct":False})

    def test_07_deps(self):
        labels={"deps":{"price":[],"report":["price"]},"agents":{"price":["p"],"report":["r"]}}
        events=[dict(kind="task."+k,seq=i,task=t,agent=a,status="ok")
              for i,(t,a,k) in enumerate([("price","p","start"),("price","p","end"),
                                         ("report","r","start"),("report","r","end")])]
        self.assertEqual(grade(labels,{"events":events})["status"],"PASS")
        events[1]["status"]="error"
        self.assertEqual(grade(labels,{"events":events})["status"],"FAIL")
        self.assertEqual(check_trace(events+events),"FAIL")

    def test_08_receipts(self):
        self.assertEqual(worker({"group":"Q","scenario":"reclaim"})["effects"],[2])
        self.assertEqual(worker({"group":"Q","scenario":"crash"})["receipts"],[])

    def test_08_max_collision(self):
        # Same plan tested on a second snapshot.
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE q(tenant text,cents int)")
            db.execute("INSERT INTO q VALUES ('sz',120000),('sh',900)")
            for high,expected in [(900,120000),(900000,900000)]:
                db.execute("UPDATE q SET cents=? WHERE tenant='sh'",(high,))
                self.assertEqual(db.execute("SELECT max(cents) FROM q").fetchone()[0],expected)
                self.assertEqual(db.execute("SELECT max(cents) FROM q WHERE tenant='sz'").fetchone()[0],120000)


class Api(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,DAY06_EVIDENCE_DB=str(Path(tmp.name)/"eval.db"))
        env.start()
        self.addCleanup(env.stop)
        self.user=SimpleNamespace(tenant_id="sz",user_id="a",permissions={"agent:invoke"})
        self.doc={"events":[{"seq":1,"kind":"task.start","secret":"NO_PRIVATE_TEXT"}]}
        async def lookup(tenant,uid,rid):
            if (tenant,uid,rid)==("sz","a","one"):
                return self.doc
        def viewer():
            if self.user is None: raise HTTPException(401)
            return self.user
        app=FastAPI()
        app.include_router(build_router(viewer,lookup))
        self.api=TestClient(app)
        self.url="/api/v1/day06/evidence/runs/one"

    def test_denied(self):
        self.user.permissions.clear()
        self.assertEqual(self.api.get(self.url).status_code,403)
        self.user=None
        self.assertEqual(self.api.get(self.url).status_code,401)

    def test_scope(self):
        for tenant,actor in [("sh","a"),("sz","b")]:
            self.user.tenant_id=tenant
            self.user.user_id=actor
            self.assertEqual(self.api.get(self.url).status_code,404)

    def test_no_raw(self):
        r=self.api.get(self.url)
        self.assertNotIn("NO_PRIVATE_TEXT",r.text)
        self.assertIn("no-store",r.headers["cache-control"])
        self.assertEqual(r.json()["checks"]["08"],"UNOBSERVED")

    def test_result(self):
        obs={"tenant_id":"sz","actor_id":"a","run_id":"one","effect_count":2}
        capture(self.user,"one",self.doc,{"effect_count":1},obs)
        self.assertEqual(self.api.get(self.url).json()["checks"]["08"],"FAIL")
        self.doc["events"].append({"seq":2,"kind":"task.end"})
        self.assertEqual(self.api.get(self.url).json()["checks"]["08"],"UNOBSERVED")
        with self.assertRaises(ValueError):
            capture(self.user,"one",self.doc,{"effect_count":2},{**obs,"actor_id":"b"})

    def test_samples(self):
        self.assertEqual(self.api.get("/api/v1/day06/evidence/reference").json()["candidate"]["origin"],"reference")


class Gate(unittest.TestCase):
    def test_manifest(self):
        from packages.evaluation.d06.gate import check
        from packages.evaluation.d06.engine import fingerprint,VERSION
        data=[{"id":"a","day":"04","labels":{"decision":"deny","policy_version":4,"leaked_count":0}}]
        p=fingerprint(data)
        run={"origin":"project","dataset":p,"grader":VERSION,"target":"r1","runs":[
             {"id":"a","trace_id":"t","observed":data[0]["labels"]}]}
        res=check(data,run,p)
        self.assertEqual(res["gate"],"BLOCK")
        self.assertEqual(res["cases"][0]["status"],"PASS")
        with self.assertRaises(ValueError): check(data,{**run,"origin":"reference"},p)
        with self.assertRaises(ValueError): check(data,run,"stale")

    def test_complete(self):
        from packages.evaluation.d06.gate import check
        from packages.evaluation.d06.engine import fingerprint,VERSION
        data=json.loads(Path("packages/evaluation/d06/example.json").read_text())
        runs=[]
        for item in data:
            obs=copy.deepcopy(item["labels"])
            if item["day"]=="06":
                obs={"retrieved":["IP-F01","IP-F02"],"citation_ids":["IP-F01","IP-F02"],
                     "correct":True,"supported":True}
            if item["day"]=="07":
                obs["events"]=[dict(seq=i,kind="task."+k,task=t,agent=a,status="ok")
                    for i,(k,t,a) in enumerate([("start","quote","reader"),("end","quote","reader"),
                        ("start","report","writer"),("end","report","writer")])]
            runs.append({"id":item["id"],"trace_id":"trace-"+item["id"],"observed":obs})
        p=fingerprint(data)
        actual={"dataset":p,"grader":VERSION,"origin":"project","target":"test","runs":runs}
        self.assertEqual(check(data,actual,p)["gate"],"PASS")
        runs[-1]["observed"]["effect_count"]=2
        self.assertEqual(check(data,actual,p)["gate"],"BLOCK")
        runs.pop()
        self.assertEqual(check(data,actual,p)["cases"][-1]["status"],"UNOBSERVED")
