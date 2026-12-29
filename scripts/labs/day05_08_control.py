"""Run the current grader against the course's fixed, pre-change retrieval code."""
import argparse
import asyncio
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import packages.knowledge

BASE = "841a18887c5aa172a3c5cbfe30b2d66a8addeb7d"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase")
    parser.add_argument("--fresh", choices=["v2", "v3", "v4", "v5"], default="v3")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9_-]+", args.phase):
        parser.error("非法批次名")
    with TemporaryDirectory(prefix="day05-baseline-") as folder:
        for module in ("retrieval.py", "service.py", "agentic.py"):
            original = subprocess.check_output(["git", "show", f"{BASE}:packages/knowledge/{module}"],
                                               cwd=Path(__file__).resolve().parents[2])
            (Path(folder) / module).write_bytes(original)
        packages.knowledge.__path__.insert(0, folder)
        try:
            from scripts.labs import day05_08_evidence_eval as lab
            for module in (lab.retrieval, lab.service, lab.agentic):
                if Path(module.__file__).parent != Path(folder):
                    raise RuntimeError("基线加载失败")
            asyncio.run(lab.main(args.phase, args.fresh))
        finally:
            packages.knowledge.__path__.remove(folder)


if __name__ == "__main__":
    main()
