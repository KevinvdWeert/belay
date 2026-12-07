import subprocess
from pathlib import Path

import pytest

from belay.config import load_config
from belay.evals import load_eval

ROOT = Path(__file__).parent.parent


def test_no_private_strings_in_tracked_files():
    deny = ROOT / "private" / "denylist.txt"
    if not deny.exists():
        pytest.skip("no private denylist")
    words = [w.strip().lower() for w in deny.read_text().splitlines() if w.strip()]
    tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, text=True).stdout
    hits = []
    for f in filter(None, tracked.split("\0")):
        p = ROOT / f
        if p.is_file():
            text = p.read_text(errors="ignore").lower()
            hits += [(f, w) for w in words if w in text]
    assert hits == []


def test_example_config_loads():
    cfg = load_config(ROOT / "belay.example.toml")
    assert {s.collection for s in cfg.sources} == {"code", "notes"}


def test_example_eval_loads():
    assert len(load_eval(ROOT / "evals" / "example.yaml")) == 8


def test_gitignore_covers_private():
    assert {"private/", "belay.toml", "*.db"} <= set((ROOT / ".gitignore").read_text().split())
