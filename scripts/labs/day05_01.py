from dataclasses import replace

from packages.storage.asset_gate import (
    Actor,
    Asset,
    Task,
    read_for_task,
)

EDITOR = Actor(
    "shenzhen",
    "user-002",
    ("agent:invoke", "lab:asset:read"),
)

TASK = Task(
    "shenzhen",
    "user-002",
    "A",
    frozenset(
        {
            "ep03",
            "draft",
            "private",
            "contract",
            "other",
        }
    ),
    ("lab-producer", "lab-editor"),
)

BOARD = Asset(
    "A",
    "published",
    frozenset({"user-002"}),
    "A/ep03-v1.txt",
)

CATALOG = {
    ("shenzhen", "ep03"): BOARD,
    ("shenzhen", "ep02"): replace(
        BOARD,
        key="A/ep02-v1.txt",
    ),
    ("shenzhen", "contract"): replace(
        BOARD,
        project="B",
        key="B/contract.txt",
    ),
    ("shenzhen", "draft"): replace(
        BOARD,
        status="draft",
        key="A/draft.txt",
    ),
    ("shenzhen", "private"): replace(
        BOARD,
        readers=frozenset(),
        key="A/private.txt",
    ),
    ("shanghai", "other"): replace(
        BOARD,
        key="other/ep03.txt",
    ),
}

SAMPLE = ("镜头01 雨夜街道\n" "镜头02 门铃响\n" "\n" "镜头03 灯灭\n").encode()


def check():

    cases = [
        (
            "本集分镜",
            EDITOR,
            TASK,
            "ep03",
            "ALLOW",
        ),
        (
            "同项目另一集",
            EDITOR,
            TASK,
            "ep02",
            "TASK_INPUT_DENIED",
        ),
        (
            "另一项目合同",
            EDITOR,
            TASK,
            "contract",
            "PROJECT_DENIED",
        ),
        (
            "外租户文件",
            EDITOR,
            TASK,
            "other",
            "NOT_VISIBLE",
        ),
        (
            "未知文件",
            EDITOR,
            TASK,
            "missing",
            "NOT_VISIBLE",
        ),
        (
            "撤回发布",
            EDITOR,
            TASK,
            "draft",
            "RESOURCE_STATUS_DENIED",
        ),
        (
            "移出读者名单",
            EDITOR,
            TASK,
            "private",
            "ACL_DENIED",
        ),
        (
            "换了操作人",
            replace(EDITOR, user="user-001"),
            TASK,
            "ep03",
            "TASK_OWNER_DENIED",
        ),
        (
            "失去读权限",
            replace(
                EDITOR,
                permissions=("agent:invoke",),
            ),
            TASK,
            "ep03",
            "RBAC_DENIED",
        ),
        (
            "反向委派",
            EDITOR,
            replace(
                TASK,
                chain=TASK.chain[::-1],
            ),
            "ep03",
            "AGENT_SCOPE_DENIED",
        ),
    ]

    for label, actor, task, file_id, expected in cases:

        calls = []

        def load(key):
            calls.append(key)
            return SAMPLE

        decision, data = read_for_task(
            actor,
            task,
            file_id,
            CATALOG,
            load,
        )

        print(f"{label} | " f"{decision.reason} | " f"reads={len(calls)}")

        assert decision.reason == expected, label

        assert decision.allowed == (expected == "ALLOW"), label

        assert calls == ([BOARD.key] if expected == "ALLOW" else []), label

        assert data == (SAMPLE if expected == "ALLOW" else None), label

    print(f"PASS {len(cases)}/{len(cases)}")


if __name__ == "__main__":
    check()
