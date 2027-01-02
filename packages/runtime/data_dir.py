"""本机运行数据目录。

用户生成物、日志、离线对象不能写进代码仓库。
仓库里的 local_data 只保留旧数据兼容，新写入一律走仓库外目录。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def repo_root() -> Path:
    """返回当前仓库根目录，只用来识别旧的 local_data。"""
    return Path(__file__).resolve().parents[2]


def default_data_root() -> Path:
    """按系统习惯给出仓库外的默认数据目录。"""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "enterprise-agent-os"
    xdg = os.getenv("XDG_DATA_HOME")
    if xdg:
        return Path(xdg).expanduser() / "enterprise-agent-os"
    return Path.home() / ".local" / "share" / "enterprise-agent-os"


def data_root() -> Path:
    """读取 AGENT_OS_DATA_DIR，未配置时使用仓库外默认目录。"""
    override = (os.getenv("AGENT_OS_DATA_DIR") or "").strip()
    root = Path(override).expanduser() if override else default_data_root()
    root.mkdir(parents=True, exist_ok=True)
    return root


def legacy_local_data() -> Path:
    """旧版本把运行数据放在仓库内的 local_data，仅用于兼容读取。"""
    return repo_root() / "local_data"


def ensure_dir(*parts: str) -> Path:
    """在数据根目录下创建子目录并返回路径。"""
    path = data_root().joinpath(*parts)
    path.mkdir(parents=True, exist_ok=True)
    return path


def run_dir() -> Path:
    """应用进程日志和 pid 文件目录。"""
    return ensure_dir("run")


def offline_objects_dir() -> Path:
    """离线文件系统对象存储目录。"""
    return ensure_dir("offline_objects")


def experiments_dir() -> Path:
    """本地实验报告目录。"""
    return ensure_dir("experiments")
