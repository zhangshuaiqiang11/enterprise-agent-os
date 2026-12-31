"""Ten deterministic node roles, in-memory checkpoint, temporary local artifact."""
import asyncio
import json
import operator
import tempfile
import unittest
from pathlib import Path
from typing import TypedDict, Annotated
from packages.evaluation.d06.observations import grade

class State(TypedDict):
    parts: Annotated[list,operator.add]


class GraphTest(unittest.IsolatedAsyncioTestCase):
    async def test_checkpoint(self):
        from langgraph.graph import StateGraph,START,END
        from langgraph.types import Command,interrupt
        from langgraph.checkpoint.memory import InMemorySaver
        deps={"quote":[],"cost":[],"ip":[],"policy":[],"margin":["quote","cost"],
              "risk":["ip","policy"],"report":["risk","margin"],"verify":["report"],
              "approval":["verify"],"deliver":["approval"]}
        events=[]
        active=peak=0
        with tempfile.TemporaryDirectory() as d:
            file=Path(d)/"report.json"
            def node(k):
                async def execute(state):
                    nonlocal peak,active
                    values=dict(state["parts"])
                    if k=="approval":
                        if interrupt({"reason":"license_review"})!="approve":
                            raise ValueError("approval required")
                    events.append(dict(seq=len(events),kind="task.start",task=k,agent=k))
                    active+=1
                    peak=max(peak,active)
                    await asyncio.sleep(.003)
                    result={"quote":120000,"cost":83000,"ip":"IP-F01","policy":"review"}.get(k,True)
                    if k=="margin":
                        result=values["quote"]-values["cost"]
                    if k=="risk":
                        result=[values["ip"],values["policy"]]
                    if k=="report":
                        result={"margin":values["margin"],"risk":values["risk"]}
                    if k=="verify":
                        self.assertEqual(values["report"],{"margin":37000,"risk":["IP-F01","review"]})
                    if k=="deliver":
                        with file.open("x") as f: json.dump(values["report"],f)
                    active-=1
                    events.append(dict(seq=len(events),kind="task.end",task=k,agent=k,status="ok"))
                    return {"parts":[(k,result)]}
                return execute
            graph=StateGraph(State)
            for k in deps:
                graph.add_node(k,node(k))
            for k,parents in deps.items():
                graph.add_edge(parents or START,k)
            graph.add_edge("deliver",END)
            app=graph.compile(checkpointer=InMemorySaver())
            cfg={"configurable":{"thread_id":"day06-test"}}
            first=await app.ainvoke({"parts":[]},cfg)
            self.assertTrue(first["__interrupt__"])
            self.assertFalse(file.exists())
            end=await app.ainvoke(Command(resume="approve"),cfg)
            self.assertEqual(peak,4)
            self.assertEqual(len(end["parts"]),10)
            self.assertEqual(json.loads(file.read_bytes()),{"margin":37000,"risk":["IP-F01","review"]})
            outcome=grade({"deps":deps,"agents":{k:[k] for k in deps}},{"events":events})
            self.assertEqual(outcome["status"],"PASS")
