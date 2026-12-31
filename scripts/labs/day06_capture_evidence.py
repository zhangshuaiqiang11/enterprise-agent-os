"""Capture labeled Studio observations into the private Day06 evidence DB."""
import argparse
import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import select

from packages.database.models import StudioRun
from packages.database.session import SessionLocal
from packages.evaluation.d06.live import observe_run, scenario_of
from packages.evaluation.d06.store import capture, path


LABELS = Path("packages/evaluation/datasets/day06_live_labels.json")


async def load_run(run_id: str):
    async with SessionLocal() as db:
        row = await db.scalar(select(StudioRun).where(StudioRun.id == run_id))
        if row is None:
            raise SystemExit(f"run not found: {run_id}")
        return row


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run_id", nargs="+")
    args = parser.parse_args()
    location = path()
    if not location:
        raise SystemExit("DAY06_EVIDENCE_DB unset")
    Path(location).parent.mkdir(parents=True, exist_ok=True)
    frozen = json.loads(LABELS.read_text(encoding="utf-8"))["cases"]
    for run_id in args.run_id:
        row = await load_run(run_id)
        scenario = scenario_of(row.doc)
        user = SimpleNamespace(tenant_id=row.tenant, user_id=row.owner)
        observed = observe_run(row.doc, user, run_id)
        if not scenario or scenario not in frozen:
            print(json.dumps({"run_id": run_id, "score_state": "unlabeled", "scenario": scenario}, ensure_ascii=False))
            continue
        labels = frozen[scenario]["labels"]
        key = capture(user, run_id, row.doc, labels, observed)
        print(json.dumps({
            "run_id": run_id,
            "scenario": scenario,
            "evaluation_id": key,
            "observed": {k: observed[k] for k in labels},
            "labels": labels,
        }, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
