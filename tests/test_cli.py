import pytest

import belay.cli
from belay.cli import main
from conftest import FakeEmbedder


@pytest.fixture(autouse=True)
def fake_model(monkeypatch):
    monkeypatch.setattr(belay.cli, "make_embedder", lambda cfg: FakeEmbedder())


def write_config(tmp_path, *repos, branches=None) -> str:
    text = f'data_dir = "{tmp_path / "data"}"\n'
    for i, r in enumerate(repos):
        branch = (branches or {}).get(r.path.name, "main")
        text += f'\n[[source]]\nname = "{r.path.name}"\ncollection = "code"\nbranch = "{branch}"\npath = "{r.path}"\n'
    p = tmp_path / "belay.toml"
    p.write_text(text)
    return str(p)


def retry_repo(make_repo, name="api"):
    r = make_repo(name)
    r.write("src/retry.ts", "export function retryWebhook(url: string) {\n  return fetch(url);\n}\n")
    r.commit("1")
    return r


def test_index_then_search_end_to_end(make_repo, tmp_path, capsys):
    cfg = write_config(tmp_path, retry_repo(make_repo))
    assert main(["--config", cfg, "index"]) == 0
    assert "api: 1 files, +1 −0 chunks, 0 secrets skipped" in capsys.readouterr().out
    assert main(["--config", cfg, "search", "retryWebhook"]) == 0
    assert "retryWebhook()" in capsys.readouterr().out


def test_search_filters_and_no_results(make_repo, tmp_path, capsys):
    cfg = write_config(tmp_path, retry_repo(make_repo))
    main(["--config", cfg, "index"])
    capsys.readouterr()
    assert main(["--config", cfg, "search", "retryWebhook", "--collection", "notes", "-k", "3"]) == 0
    assert capsys.readouterr().out.strip() == "No results."


def test_index_exit_code_on_source_error(make_repo, tmp_path, capsys):
    good, bad = retry_repo(make_repo, "good"), retry_repo(make_repo, "bad")
    cfg = write_config(tmp_path, good, bad, branches={"bad": "feature/gone"})
    assert main(["--config", cfg, "index"]) == 1
    out = capsys.readouterr().out
    assert "good: 1 files" in out and "bad: ERROR" in out


def test_reindex_is_full(make_repo, tmp_path, capsys):
    cfg = write_config(tmp_path, retry_repo(make_repo))
    main(["--config", cfg, "index"])
    main(["--config", cfg, "index"])
    assert "api: 0 files" in capsys.readouterr().out
    assert main(["--config", cfg, "reindex", "--source", "api"]) == 0
    assert "api: 1 files" in capsys.readouterr().out


def test_sources_lists_counts(make_repo, tmp_path, capsys, monkeypatch):
    cfg = write_config(tmp_path, retry_repo(make_repo))
    main(["--config", cfg, "index"])
    capsys.readouterr()
    monkeypatch.setattr(belay.cli, "make_embedder", lambda cfg: pytest.fail("model loaded"))
    assert main(["--config", cfg, "sources"]) == 0
    out = capsys.readouterr().out
    assert "api" in out and "code" in out and " 1 " in out


def test_sources_without_index(tmp_path, capsys, make_repo):
    cfg = write_config(tmp_path, retry_repo(make_repo))
    assert main(["--config", cfg, "sources"]) == 0
    assert "belay index" in capsys.readouterr().out


def test_missing_config_message(tmp_path, capsys):
    missing = tmp_path / "nope.toml"
    assert main(["--config", str(missing), "sources"]) == 2
    assert str(missing) in capsys.readouterr().err


def test_no_command_prints_usage(capsys):
    assert main([]) == 2


def test_model_dimension_change_is_a_clear_error(make_repo, tmp_path, capsys, monkeypatch):
    cfg = write_config(tmp_path, retry_repo(make_repo))
    main(["--config", cfg, "index"])
    monkeypatch.setattr(belay.cli, "make_embedder", lambda cfg: FakeEmbedder(dim=16))
    assert main(["--config", cfg, "index"]) == 2
    assert "dimension" in capsys.readouterr().err
