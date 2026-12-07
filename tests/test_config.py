from pathlib import Path

import pytest

from belay.config import ConfigError, default_config_path, load_config, notes_source_of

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


SERVER = """
[server]
base_url = "https://belay.example.com"
allowed_users = ["someone"]
github_token_file = "~/t"
"""


def test_server_section_parsed(tmp_path):
    cfg = load_config(write(tmp_path, MINIMAL_TOML + SERVER))
    assert cfg.server.base_url == "https://belay.example.com" and cfg.server.port == 8765
    assert cfg.server.allowed_users == ["someone"] and cfg.server.github_token_file == Path.home() / "t"
    assert cfg.server.host == "127.0.0.1" and cfg.server.poll_interval == 300
    assert cfg.server.jwt_key_file is None and cfg.server.notes_source is None


def test_no_server_section_is_none(tmp_path):
    assert load_config(write(tmp_path, MINIMAL_TOML)).server is None


def test_url_only_source_gets_repo_path(tmp_path):
    text = 'data_dir = "/data/belay"\n[[source]]\nname = "api"\ncollection = "code"\nurl = "https://example.com/api.git"\n'
    cfg = load_config(write(tmp_path, text))
    assert cfg.sources[0].path == Path("/data/belay/repos/api.git")


@pytest.mark.parametrize("missing", ["base_url", "allowed_users"])
def test_server_requires_base_url_and_users(tmp_path, missing):
    lines = [ln for ln in SERVER.splitlines() if not ln.startswith(missing)]
    with pytest.raises(ConfigError, match=missing):
        load_config(write(tmp_path, MINIMAL_TOML + "\n".join(lines)))


def test_notes_source_of(tmp_path):
    notes = '[[source]]\nname = "{}"\ncollection = "notes"\npath = "/n/{}"\n'
    with pytest.raises(ConfigError, match="notes"):
        notes_source_of(load_config(write(tmp_path, MINIMAL_TOML)))
    one = load_config(write(tmp_path, MINIMAL_TOML + notes.format("vault", "v")))
    assert notes_source_of(one).name == "vault"
    two = MINIMAL_TOML + notes.format("a", "a") + notes.format("b", "b")
    with pytest.raises(ConfigError, match="notes_source"):
        notes_source_of(load_config(write(tmp_path, two)))
    chosen = load_config(write(tmp_path, two + '[server]\nbase_url = "https://belay.example.com"\nallowed_users = ["x"]\nnotes_source = "b"\n'))
    assert notes_source_of(chosen).name == "b"


@pytest.mark.parametrize("bad", ['"someone"', "[1, 2]", "[]"])
def test_server_allowed_users_must_be_list_of_strings(tmp_path, bad):
    text = SERVER.replace('["someone"]', bad)
    with pytest.raises(ConfigError, match="allowed_users"):
        load_config(write(tmp_path, MINIMAL_TOML + text))


@pytest.mark.parametrize("key", ["port", "poll_interval"])
def test_server_ints_must_be_ints(tmp_path, key):
    with pytest.raises(ConfigError, match=key):
        load_config(write(tmp_path, MINIMAL_TOML + SERVER + f'{key} = "1"\n'))
