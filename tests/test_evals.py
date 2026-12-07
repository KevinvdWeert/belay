from pathlib import Path

import pytest

import belay.cli
from belay.chunking.model import Chunk
from belay.cli import main
from belay.config import Config, SourceConfig
from belay.evals import EvalItem, draft_eval, load_eval, run_eval
from belay.store import FileMeta, Store
from belay.transcripts import Session, ToolCall, Turn
from conftest import FakeEmbedder

META = FileMeta("code", "api", "main", "c1", None, "fake")


@pytest.fixture
def seeded(tmp_path):
    emb = FakeEmbedder(dim=16)
    s = Store(tmp_path / "t.db", dim=emb.dim)
    for path, text in [("src/refund.py", "handle_refund money back"), ("src/mail.ts", "sendMail smtp"),
                       ("src/grid.css", "grid layout")]:
        c = Chunk(path, 1, 2, None, "x", f"{path}\n{text}", [])
        s.apply_file(path, META, [c], {c.sha256: emb.embed_documents([c.text])[0]})
    return s, emb


def test_load_eval(tmp_path):
    p = tmp_path / "e.yaml"
    p.write_text("- q: where is refund\n  expect: [src/refund.py]\n- q: mail\n  expect: [src/mail.ts]\n  source: api\n")
    assert load_eval(p) == [EvalItem("where is refund", ["src/refund.py"]), EvalItem("mail", ["src/mail.ts"], "api")]


def test_run_eval_recall(seeded):
    s, emb = seeded
    items = [EvalItem("handle_refund", ["src/refund.py"]), EvalItem("sendMail", ["src/mail.ts"], "api"),
             EvalItem("sendMail", ["src/missing.py"])]
    res = run_eval(s, emb, items, k=1)
    assert res.total == 3 and round(res.recall, 3) == 0.667
    assert len(res.misses) == 1 and res.misses[0][0].expect == ["src/missing.py"]
    assert res.misses[0][1] == ["src/mail.ts"]


def test_run_eval_source_must_match(seeded):
    s, emb = seeded
    assert run_eval(s, emb, [EvalItem("handle_refund", ["src/refund.py"], "other")], k=5).recall == 0.0


def session(cwd: str, *turns: Turn) -> Session:
    return Session("s", cwd, list(turns))


def read(path: str) -> Turn:
    return Turn(None, None, [ToolCall("Read", {"file_path": path}, 10)])


def cfg_for(repo) -> Config:
    return Config(data_dir=Path("/unused"), sources=[
        SourceConfig(name="repo", collection="code", branch="main", path=repo.path, url=None)])


def edit(path: str, name: str = "Edit") -> Turn:
    return Turn(None, None, [ToolCall(name, {"file_path": path}, 10)])


def test_draft_eval_maps_edits_to_source_paths(make_repo):
    r = make_repo(); r.write("src/a.py", "x = 1\n"); r.write("src/b.py", "y\n"); r.commit("1")
    s = session(str(r.path),
                Turn("make the a module compute x twice", None, []), read(f"{r.path}/src/b.py"),
                edit(f"{r.path}/src/a.py"),
                Turn(None, None, [ToolCall("Write", {"file_path": f"{r.path}/notes.txt"}, 5),
                                  ToolCall("MultiEdit", {"file_path": "src/b.py"}, 5)]))
    assert draft_eval([s], cfg_for(r)) == [EvalItem("make the a module compute x twice", ["src/a.py", "src/b.py"], "repo")]


def test_draft_eval_maps_by_file_not_by_cwd(make_repo, tmp_path):
    r = make_repo(); r.write("src/a.py", "x\n"); r.commit("1")
    s = session("/", Turn("fix the rounding bug in module a please", None, []), edit(f"{r.path}/src/a.py"))
    assert [i.expect for i in draft_eval([s], cfg_for(r))] == [["src/a.py"]]


def test_draft_eval_drops_prompts_without_edits(make_repo, tmp_path):
    r = make_repo(); r.write("src/a.py", "x\n"); r.commit("1")
    s = session(str(r.path), Turn("short", None, []), edit(f"{r.path}/src/a.py"),
                Turn("a long prompt where claude only read things", None, []), read(f"{r.path}/src/a.py"))
    assert draft_eval([s], cfg_for(r)) == []


@pytest.mark.parametrize("prompt", [
    "<command-name>/compact</command-name> lots of text after it",
    "[Request interrupted by user for tool use] and more text",
    "This session is being continued from a previous conversation that ran out of context.",
    "<pasted_content id=\"x\">a very long pasted log that is not a request</pasted_content>",
    "[Image #1] [Image #2]",
])
def test_draft_eval_skips_noise_prompts(make_repo, prompt):
    r = make_repo(); r.write("src/a.py", "x\n"); r.commit("1")
    s = session(str(r.path), Turn(prompt, None, []), edit(f"{r.path}/src/a.py"))
    assert draft_eval([s], cfg_for(r)) == []


def test_draft_eval_strips_pasted_blocks_and_image_markers(make_repo):
    r = make_repo(); r.write("src/a.py", "x\n"); r.commit("1")
    prompt = "[Image #1] fix this layout shift <pasted_content id=\"x\">log</pasted_content> on mobile"
    s = session(str(r.path), Turn(prompt, None, []), edit(f"{r.path}/src/a.py"))
    assert [i.q for i in draft_eval([s], cfg_for(r))] == ["fix this layout shift  on mobile"]


def test_draft_eval_keeps_the_first_three_edited_files(make_repo):
    r = make_repo()
    for i in range(7):
        r.write(f"src/m{i}.py", "x\n")
    r.commit("1")
    s = session(str(r.path), Turn("rename the helper across the whole codebase", None, []),
                *[edit(f"{r.path}/src/m{i}.py") for i in range(7)])
    assert draft_eval([s], cfg_for(r))[0].expect == ["src/m0.py", "src/m1.py", "src/m2.py"]


def test_draft_eval_newest_first_and_limit(make_repo):
    r = make_repo(); r.write("src/a.py", "x\n"); r.commit("1")
    older = session(str(r.path), Turn("first change to module a", None, []), edit(f"{r.path}/src/a.py"))
    newer = session(str(r.path), Turn("second change to module a", None, []), edit(f"{r.path}/src/a.py"))
    items = draft_eval([older, newer], cfg_for(r), limit=1)
    assert [i.q for i in items] == ["second change to module a"]


def test_eval_cli_exit_code_below_min(make_repo, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(belay.cli, "make_embedder", lambda cfg: FakeEmbedder())
    r = make_repo("api"); r.write("src/retry.ts", "export function retryWebhook() {}\n"); r.commit("1")
    cfg = tmp_path / "belay.toml"
    cfg.write_text(f'data_dir = "{tmp_path / "d"}"\n[[source]]\nname = "api"\ncollection = "code"\npath = "{r.path}"\n')
    ev = tmp_path / "e.yaml"
    ev.write_text("- q: retryWebhook\n  expect: [src/retry.ts]\n- q: nothing\n  expect: [src/none.ts]\n")
    main(["--config", str(cfg), "index"])
    capsys.readouterr()
    assert main(["--config", str(cfg), "eval", str(ev)]) == 1
    out = capsys.readouterr().out
    assert "recall@5: 0.50 (1/2)" in out and "src/none.ts" in out
    assert main(["--config", str(cfg), "eval", str(ev), "--min", "0.5"]) == 0


def test_eval_draft_cli_writes_yaml(make_repo, tmp_path, monkeypatch):
    r = make_repo("api"); r.write("src/a.py", "x\n"); r.commit("1")
    s = session(str(r.path), Turn("question about module a here", None, []), edit(f"{r.path}/src/a.py"))
    monkeypatch.setattr(belay.cli, "iter_sessions", lambda **kw: iter([s]))
    cfg = tmp_path / "belay.toml"
    cfg.write_text(f'data_dir = "{tmp_path / "d"}"\n[[source]]\nname = "api"\ncollection = "code"\npath = "{r.path}"\n')
    out = tmp_path / "draft.yaml"
    assert main(["--config", str(cfg), "eval-draft", "--out", str(out)]) == 0
    assert load_eval(out) == [EvalItem("question about module a here", ["src/a.py"], "api")]


def test_draft_eval_uses_only_the_first_prompt_of_a_session(make_repo):
    r = make_repo(); r.write("src/a.py", "x\n"); r.write("src/b.py", "y\n"); r.commit("1")
    s = session(str(r.path), Turn("add caching to the module a loader", None, []), edit(f"{r.path}/src/a.py"),
                Turn("ok looks good, now go on with point two", None, []), edit(f"{r.path}/src/b.py"))
    assert draft_eval([s], cfg_for(r)) == [EvalItem("add caching to the module a loader", ["src/a.py", "src/b.py"], "repo")]


def test_draft_eval_counts_edits_after_follow_ups(make_repo):
    r = make_repo(); r.write("src/a.py", "x\n"); r.commit("1")
    s = session(str(r.path), Turn("the module a loader is slow on big inputs", None, []), read(f"{r.path}/src/a.py"),
                Turn("ok go ahead", None, []), edit(f"{r.path}/src/a.py"))
    assert [i.expect for i in draft_eval([s], cfg_for(r))] == [["src/a.py"]]


def test_run_eval_scopes_search_to_item_source(tmp_path):
    emb = FakeEmbedder(dim=16)
    s = Store(tmp_path / "t.db", dim=emb.dim)
    for source in ("aaa", "bbb"):
        meta = FileMeta("code", source, "main", "c1", None, "fake")
        c = Chunk("src/refund.py", 1, 2, None, "x", f"src/refund.py\nhandle_refund {source}", [])
        s.apply_file("src/refund.py", meta, [c], {c.sha256: emb.embed_documents([c.text])[0]})
    items = [EvalItem("handle_refund", ["src/refund.py"], "aaa"), EvalItem("handle_refund", ["src/refund.py"], "bbb")]
    assert run_eval(s, emb, items, k=1).recall == 1.0
