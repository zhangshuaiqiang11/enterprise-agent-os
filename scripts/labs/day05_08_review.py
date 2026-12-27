"""Build a private, offline human review packet from a disposable workshop run."""
from pathlib import Path
import json

from scripts.labs.day05_08_prepare_corpora import ROOT


def build(source: Path) -> Path:
    payload = json.loads(source.read_text(encoding="utf-8"))
    # Only inline escaped data. No rendering of source-provided HTML or active links.
    serialized = json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c")
    html = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    target = source.with_suffix(".html")
    with target.open("w", encoding="utf-8") as stream:
        target.chmod(0o600)
        stream.write(html.replace("/*REPORT*/", serialized))
    return target


if __name__ == "__main__":
    print(build(max((ROOT / "local_data/experiments").glob("lab-*.json"),
                    key=lambda p: p.stat().st_mtime)))
