"""把仓库内 local_data 复制到仓库外数据目录。

只复制，不删除旧目录。确认新目录可用后，再由人工决定是否清理旧文件。
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packages.runtime.data_dir import data_root, legacy_local_data


def relocate() -> Path:
    source = legacy_local_data()
    target = data_root()
    if not source.exists():
        return target
    for item in source.iterdir():
        destination = target / item.name
        if item.is_dir():
            shutil.copytree(item, destination, dirs_exist_ok=True)
        elif not destination.exists():
            shutil.copy2(item, destination)
    marker = target / ".relocated-from-repo"
    marker.write_text("copied from repository local_data; original left in place\n", encoding="utf-8")
    return target


if __name__ == "__main__":
    print(relocate())
