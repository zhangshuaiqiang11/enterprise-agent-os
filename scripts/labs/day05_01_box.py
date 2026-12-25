import subprocess
from uuid import uuid4

from packages.storage.asset_gate import read_for_task

from scripts.labs.day05_01 import (
    BOARD,
    CATALOG,
    EDITOR,
    SAMPLE,
    TASK,
)

IMAGE = "litellm/litellm-database:v1.101.0"


WORKER = """
import sys

rows = sys.stdin.buffer.read().decode("utf-8").splitlines()

print(sum(row.startswith("镜头") for row in rows))
"""


def count_shots(data: bytes) -> int:

    if len(data) > 65536:
        raise ValueError("教学输入上限为 64 KiB")

    name = "day05-" + uuid4().hex

    command = [
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "-i",
        "--name",
        name,
        "--network=none",
        "--read-only",
        "--user",
        "65534:65534",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--memory=128m",
        "--cpus=0.5",
        "--pids-limit=32",
        "--entrypoint=python3",
        IMAGE,
        "-I",
        "-B",
        "-S",
        "-c",
        WORKER,
    ]

    try:
        result = subprocess.run(
            command,
            input=data,
            capture_output=True,
            timeout=15,
            check=True,
        )

    except subprocess.TimeoutExpired:

        subprocess.run(
            [
                "docker",
                "rm",
                "-f",
                name,
            ],
            timeout=10,
            check=False,
        )

        raise

    return int(result.stdout)


def demo(file_id, task=TASK):

    calls = []

    def load(key):

        calls.append(key)

        return {
            BOARD.key: SAMPLE,
        }[key]

    decision, data = read_for_task(
        EDITOR,
        task,
        file_id,
        CATALOG,
        load,
    )

    if not decision.allowed:

        assert not calls
        assert data is None

        print(
            file_id,
            decision.reason,
            "reads=0 starts=0",
        )

        return

    assert data is not None
    assert len(calls) == 1

    shots = count_shots(data)

    print(
        file_id,
        decision.reason,
        "reads=1 starts=1",
        f"shots={shots}",
    )

    return shots


if __name__ == "__main__":

    demo("ep02")

    demo("contract")

    shots = demo("ep03")

    assert shots == 3
