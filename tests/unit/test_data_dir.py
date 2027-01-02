from pathlib import Path

from packages.runtime.data_dir import data_root, default_data_root, repo_root


def test_default_data_root_stays_outside_the_repository():
    root = default_data_root().resolve()
    repo = repo_root().resolve()
    assert repo not in root.parents and root != repo
    assert "enterprise-agent-os" in str(root)


def test_data_root_honors_override(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_OS_DATA_DIR", str(tmp_path / "runtime-data"))
    root = data_root()
    assert root == Path(tmp_path / "runtime-data")
    assert root.is_dir()
