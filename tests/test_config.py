from pathlib import Path

import pytest

from belay.config import ConfigError, default_config_path, load_config

SOURCE = """
[[source]]
name = "api-server"
collection = "code"
branch = "main"
path = "~/Projects/api-server"
"""
MINIMAL_TOML = 'data_dir = "~/.local/share/belay"\n' + SOURCE


def write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "belay.toml"
    p.write_text(text)
    return p


def test_loads_defaults_and_sources(tmp_path):
    cfg = load_config(write(tmp_path, MINIMAL_TOML))
    assert cfg.model == "BAAI/bge-small-en-v1.5"
    assert cfg.k == 5 and cfg.response_cap_tokens == 1500 and cfg.deny == []
    assert cfg.data_dir == Path.home() / ".local/share/belay"
    src = cfg.sources[0]
    assert (src.name, src.collection, src.branch, src.url) == ("api-server", "code", "main", None)
    assert src.path == Path.home() / "Projects/api-server"
    assert cfg.db_path == cfg.data_dir / "belay.db"


def test_rejects_duplicate_source_names(tmp_path):
    with pytest.raises(ConfigError, match="api-server"):
        load_config(write(tmp_path, MINIMAL_TOML + SOURCE))


def test_rejects_unknown_collection(tmp_path):
    with pytest.raises(ConfigError, match="docs"):
        load_config(write(tmp_path, MINIMAL_TOML.replace('"code"', '"docs"')))


def test_rejects_source_without_path_or_url(tmp_path):
    text = MINIMAL_TOML.replace('path = "~/Projects/api-server"', "")
    with pytest.raises(ConfigError, match="api-server"):
        load_config(write(tmp_path, text))


def test_default_config_path_honours_env(monkeypatch, tmp_path):
    monkeypatch.setenv("BELAY_CONFIG", str(tmp_path / "x.toml"))
    assert default_config_path() == tmp_path / "x.toml"
    monkeypatch.delenv("BELAY_CONFIG")
    assert default_config_path() == Path.home() / ".config/belay/belay.toml"
