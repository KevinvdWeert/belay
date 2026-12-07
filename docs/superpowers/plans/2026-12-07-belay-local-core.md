# Belay Local Core Implementation Plan (Plan 1 of 2)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A local `belay` CLI that indexes git repos and an Obsidian vault into one SQLite file and answers hybrid (keyword + vector) searches with exact line ranges, plus the eval and token report that gate deployment.

**Architecture:** Sources are read straight from git objects at a configured branch (`git ls-tree` / `git cat-file --batch`), never from working trees, so the laptop and the future server index the same thing. Files are filtered (denylist, secret scan), chunked (Markdown by heading, code by tree-sitter definitions, fallback line windows), deduplicated by SHA-256, embedded with FastEmbed and stored in SQLite with FTS5 and sqlite-vec. Search fuses BM25 and vector rankings with RRF and prints compact, token-capped text.

**Tech Stack:** Python 3.12 (pinned with `uv`, same on laptop and VPS), `sqlite3` + FTS5, `sqlite-vec`, `fastembed` (`BAAI/bge-small-en-v1.5`), `tree-sitter-language-pack`, `PyYAML`, `pytest`. CLI with `argparse`.

**Spec:** `docs/superpowers/specs/2026-12-07-belay-design.md`

**Out of scope here (Plan 2, written after the eval gate passes):** MCP server and tools, OAuth, `save_note`, GitHub polling and clones on the VPS, nginx/systemd, connector setup.

## Global Constraints

- The repo is public: no hostnames, IPs, domains, repo names, tokens, emails, eval questions or measurements from anyone's instance in any committed file. Real config, eval questions and reports live in `private/` (gitignored).
- Ignored by git: `private/`, `belay.toml`, `*.db`, `*.db-*`, `.venv/`.
- Embedding model `BAAI/bge-small-en-v1.5`, 384 dimensions; model name stored on every chunk row.
- Search response hard cap 1,500 tokens, estimated as `len(text) // 4`. Default `k = 5`.
- FTS candidates 50, vector candidates 50, RRF constant 60.
- Code chunks over 120 lines are split into 60-line windows with 10 lines overlap; files without a parser use the same windows.
- Denylist: `.env*`, `wp-config.php`, `*.pem`, `*.key`, `id_*`, `*secret*`, `*credential*`, lockfiles (`package-lock.json`, `yarn.lock`, `pnpm-lock.yaml`, `composer.lock`, `poetry.lock`, `Cargo.lock`, `uv.lock`), `*.min.*`, any path segment `vendor/`, `node_modules/`, `dist/`, `build/`; files over 500 KB; binary files (NUL byte in the first 8,000 bytes).
- Secret-scan matches drop the chunk and log path and line only, never the value.
- Notes under the top-level `Claude/` folder get `author = "claude"`, all other notes `author = "owner"`; code chunks have `author = NULL`.
- Commit messages: one short line, no trailers.
- No comments added to code beyond what is needed to understand a non-obvious line.

## Review Focus

1. **Search text with FTS5 syntax characters** (`what's foo()?`, `"quoted"`, `a-b`, `*`, `AND`, `NEAR`): must never raise; the query is reduced to word tokens. Test in Task 6.
2. **`#` lines inside fenced code blocks in Markdown** (shell comments, Python comments): must not start a new heading chunk. Test in Task 3.
3. **Files that aren't valid UTF-8** (Latin-1 PHP in older WordPress themes): decoded with replacement characters, indexed, and never abort the run. Test in Task 8.
4. **Generated files under 500 KB that aren't named `.min.`** (one 300 KB line of bundled JS): skipped when any line exceeds 1,000 characters, so they don't become giant chunks. Test in Task 2.
5. **A source whose branch or path no longer exists** (feature branch deleted after merge): that source reports a clear error, the other sources still index, and the command exits non-zero. Test in Task 8.

---

### Task 1: Project skeleton and config

**Files:**
- Create: `pyproject.toml`, `.python-version`, `src/belay/__init__.py`, `src/belay/config.py`, `src/belay/cli.py` (entry point stub), `tests/test_config.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) SourceConfig(name: str, collection: Literal["code","notes"], branch: str, path: Path | None, url: str | None)`
  - `@dataclass(frozen=True) Config(data_dir: Path, model: str, k: int, response_cap_tokens: int, deny: list[str], sources: list[SourceConfig])` with property `db_path -> Path` = `data_dir / "belay.db"`
  - `load_config(path: Path) -> Config` (uses `tomllib`; expands `~` in `data_dir` and `path`)
  - `default_config_path() -> Path`: `$BELAY_CONFIG` if set, else `~/.config/belay/belay.toml`
  - `class ConfigError(Exception)`
  - Console script `belay = "belay.cli:main"`; `main(argv: list[str] | None = None) -> int`

TOML shape (sources are `[[source]]` tables):

```toml
data_dir = "~/.local/share/belay"
model = "BAAI/bge-small-en-v1.5"
k = 5
response_cap_tokens = 1500
deny = []

[[source]]
name = "api-server"
collection = "code"
branch = "main"
path = "~/Projects/api-server"
url = "https://github.com/you/api-server.git"
```

- [ ] **Step 1: Set up the project**

`uv init --package --name belay`, `uv python pin 3.12`, add dependencies `fastembed sqlite-vec tree-sitter-language-pack pyyaml`, dev dependency `pytest`. Register pytest marker `slow` in `pyproject.toml` and exclude it by default (`addopts = "-m 'not slow'"`).

- [ ] **Step 2: Write the failing tests**

```python
def test_loads_defaults_and_sources(tmp_path):
    cfg = load_config(write(tmp_path, MINIMAL_TOML))  # one source, only name/collection/branch/path set
    assert cfg.model == "BAAI/bge-small-en-v1.5"
    assert cfg.k == 5 and cfg.response_cap_tokens == 1500 and cfg.deny == []
    assert cfg.sources[0].path == Path.home() / "Projects/api-server"
    assert cfg.db_path == cfg.data_dir / "belay.db"

def test_rejects_duplicate_source_names(tmp_path): ...      # raises ConfigError mentioning the name
def test_rejects_unknown_collection(tmp_path): ...          # collection = "docs" -> ConfigError
def test_rejects_source_without_path_or_url(tmp_path): ...  # ConfigError
def test_default_config_path_honours_env(monkeypatch, tmp_path): ...
```

- [ ] **Step 3: Run tests, expect FAIL** — `uv run pytest tests/test_config.py -v`
- [ ] **Step 4: Implement `config.py` and the `main()` stub** (stub prints usage, returns 2)
- [ ] **Step 5: Run tests, expect PASS** — same command
- [ ] **Step 6: Commit** — `git add -A && git commit -m "Add project skeleton and config"`

---

### Task 2: File filters and secret scan

**Files:**
- Create: `src/belay/filters.py`, `tests/test_filters.py`

**Interfaces:**
- Produces:
  - `is_denied(path: str, extra: list[str] = []) -> bool` (path-only check, glob patterns matched against the basename and against each path segment for the directory rules)
  - `is_indexable(path: str, data: bytes, extra: list[str] = []) -> bool` (denylist + size > 500 KB + binary + any line longer than 1,000 characters)
  - `find_secret(text: str) -> int | None` (1-based line number of the first match within `text`, or `None`)

Secret patterns (regexes): `-----BEGIN [A-Z ]*PRIVATE KEY-----`; `AKIA[0-9A-Z]{16}`; `gh[pousr]_[A-Za-z0-9]{36,}`; `github_pat_[A-Za-z0-9_]{50,}`; `sk-[A-Za-z0-9_-]{20,}`; `sk_live_[A-Za-z0-9]{20,}`; `(?i)(password|passwd|secret|api_?key|token)\s*[:=]\s*['"][^'"\s]{8,}['"]`.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("p", [".env", ".env.local", "wp-config.php", "certs/site.pem", "id_rsa",
    "config/secrets.yml", "aws_credentials", "package-lock.json", "uv.lock", "app.min.js",
    "vendor/a/b.php", "web/node_modules/x/index.js", "dist/app.js", "build/out.css"])
def test_denied(p): assert is_denied(p)

@pytest.mark.parametrize("p", ["src/env.py", "theme/functions.php", "README.md", "src/builder.ts"])
def test_allowed(p): assert not is_denied(p)

def test_extra_patterns(): assert is_denied("fixtures/big.sql", extra=["*.sql"])
def test_rejects_large_files(): assert not is_indexable("a.py", b"x\n" * 300_000)
def test_rejects_binary(): assert not is_indexable("a.py", b"abc\x00def")
def test_rejects_generated_long_lines(): assert not is_indexable("bundle.js", b"var a=1;" * 40_000)
def test_accepts_normal_file(): assert is_indexable("a.py", b"def f():\n    return 1\n")

def test_finds_secret_line():
    assert find_secret("x = 1\nAPI_KEY = 'abcd1234efgh'\n") == 2
def test_ignores_password_without_literal():
    assert find_secret("password = os.environ['DB_PASSWORD']") is None
def test_finds_private_key(): assert find_secret("-----BEGIN RSA PRIVATE KEY-----") == 1
```

- [ ] **Step 2: Run tests, expect FAIL** — `uv run pytest tests/test_filters.py -v`
- [ ] **Step 3: Implement `filters.py`**
- [ ] **Step 4: Run tests, expect PASS**
- [ ] **Step 5: Commit** — `git commit -am "Add file filters and secret scan"` (add new files first)

---

### Task 3: Chunk model, line windows and Markdown chunker

**Files:**
- Create: `src/belay/chunking/__init__.py`, `src/belay/chunking/model.py`, `src/belay/chunking/windows.py`, `src/belay/chunking/markdown.py`, `tests/test_chunk_markdown.py`, `tests/test_windows.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) Chunk(path: str, start_line: int, end_line: int, symbol: str | None, lang: str, text: str, tags: list[str])` — lines 1-based inclusive. `text` is always `header + "\n" + body`, where the header is one line; property `body -> str` returns `text` without its first line; property `sha256 -> str` is the hex SHA-256 of `text`.
  - `window_chunks(path: str, lines: list[str], lang: str, first_line: int = 1, size: int = 60, overlap: int = 10, symbol: str | None = None) -> list[Chunk]` — header `f"{path} · {symbol}"` or `path` when no symbol.
  - `chunk_markdown(path: str, content: str) -> list[Chunk]` — `lang = "markdown"`.

Markdown rules: optional YAML frontmatter (`---` … `---` at the top) parsed with `yaml.safe_load`; `tags` = frontmatter `tags` (list or comma string) plus every `[[wikilink]]` target in the note (as `link:<target>`). Title = frontmatter `title` or the filename stem. Split on ATX headings of level 1–3 that are outside fenced code blocks (``` or ~~~). Text before the first heading (excluding frontmatter) is its own chunk with `symbol = title` if non-blank. Each chunk's `symbol` is the heading path joined with `" > "`; header line is `f"{title} > {symbol}"` (or just `title` for the preamble). Line numbers refer to the original file, frontmatter included. Empty notes produce no chunks.

- [ ] **Step 1: Write the failing tests**

````python
NOTE = """---
tags: [webhooks, api]
---
Intro line about [[Idempotency]].

# Webhooks
Retry logic.

## Retries
```bash
# not a heading
curl -X POST
```
Double firing happens when...
"""

def test_markdown_splits_on_headings_outside_fences():
    cs = chunk_markdown("Areas/api.md", NOTE)
    assert [c.symbol for c in cs] == ["api", "Webhooks", "Webhooks > Retries"]
    assert cs[2].start_line == 9 and cs[2].end_line == 14
    assert "# not a heading" in cs[2].body

def test_markdown_tags_include_frontmatter_and_links():
    assert set(chunk_markdown("Areas/api.md", NOTE)[0].tags) == {"webhooks", "api", "link:Idempotency"}

def test_markdown_header_line_has_title_path(): 
    assert chunk_markdown("Areas/api.md", NOTE)[2].text.splitlines()[0] == "api > Webhooks > Retries"

def test_empty_note_has_no_chunks(): assert chunk_markdown("a.md", "") == []

def test_windows_cover_all_lines_with_overlap():
    cs = window_chunks("a.txt", [f"l{i}" for i in range(1, 131)], "text")
    assert [(c.start_line, c.end_line) for c in cs] == [(1, 60), (51, 110), (101, 130)]

def test_windows_respect_first_line_offset():
    assert window_chunks("a.txt", ["x"] * 5, "text", first_line=200)[0].start_line == 200

def test_sha_is_stable_and_text_based():
    a, b = window_chunks("a.txt", ["x"], "text")[0], window_chunks("a.txt", ["x"], "text")[0]
    assert a.sha256 == b.sha256
````

- [ ] **Step 2: Run tests, expect FAIL** — `uv run pytest tests/test_chunk_markdown.py tests/test_windows.py -v`
- [ ] **Step 3: Implement `model.py`, `windows.py`, `markdown.py`**
- [ ] **Step 4: Run tests, expect PASS**
- [ ] **Step 5: Commit** — `git commit -m "Add Markdown chunker and line windows"`

---

### Task 4: Code chunker (tree-sitter)

**Files:**
- Create: `src/belay/chunking/code.py`, `tests/test_chunk_code.py`, `tests/fixtures/code/sample.php`, `sample.py`, `sample.ts`, `sample.css`

**Interfaces:**
- Consumes: `Chunk`, `window_chunks` (Task 3)
- Produces:
  - `language_for(path: str) -> str | None` — `.php→php`, `.py→python`, `.js/.mjs/.cjs/.jsx→javascript`, `.ts→typescript`, `.tsx→tsx`, `.css→css`, `.scss→scss`; else `None`.
  - `chunk_code(path: str, content: str) -> list[Chunk]` — `lang` = `language_for(path)` or the file extension without the dot (or `"text"`).
  - `chunk_file(path: str, content: str) -> list[Chunk]` in `chunking/__init__.py` — dispatches: `.md` → `chunk_markdown`, otherwise `chunk_code`.

Algorithm (parser from `tree_sitter_language_pack.get_parser(lang)`):

```
definitions = DEFINITION_TYPES[lang]   # see below; empty set for css/scss
pending = []                           # consecutive non-definition top-level nodes
for node in top_level_nodes(root):     # children of root; for PHP also children of a namespace body
    if node.type in definitions:
        flush(pending)                 # pack pending nodes into chunks of up to 60 lines, symbol None
        emit node as one chunk, symbol = name field text (prefix "export " nodes: use the inner declaration's name)
        if it spans > 120 lines: window_chunks(..., symbol=name) over its lines instead
    else:
        pending.append(node)
flush(pending)
```

`DEFINITION_TYPES`: python `function_definition, class_definition, decorated_definition`; javascript/typescript/tsx `function_declaration, class_declaration, export_statement, lexical_declaration` (the last only when its value is an arrow function or function expression; otherwise treat as pending), `interface_declaration, type_alias_declaration` (ts/tsx); php `function_definition, class_declaration, interface_declaration, trait_declaration, enum_declaration`. Header line: `f"{path} · {symbol}"` or `path`. If no parser is available or the parse tree's root has an error at the top level covering the whole file, fall back to `window_chunks`. Line numbers come from node start/end points (+1).

- [ ] **Step 1: Write the failing tests**

```python
def test_php_functions_and_class_become_chunks():
    cs = chunk_code("theme/functions.php", read_fixture("sample.php"))
    # sample.php: add_action(...) call, function belay_enqueue(), function belay_menu(), class Belay_Walker
    assert [c.symbol for c in cs if c.symbol] == ["belay_enqueue", "belay_menu", "Belay_Walker"]
    assert any("add_action" in c.body and c.symbol is None for c in cs)

def test_python_decorated_function_named():
    assert "handler" in [c.symbol for c in chunk_code("app.py", read_fixture("sample.py"))]

def test_ts_exported_function_named():
    assert "retryWebhook" in [c.symbol for c in chunk_code("src/retry.ts", read_fixture("sample.ts"))]

def test_long_definition_is_windowed():
    src = "def big():\n" + "".join(f"    x{i} = {i}\n" for i in range(200))
    cs = chunk_code("big.py", src)
    assert len(cs) == 4 and all(c.symbol == "big" for c in cs) and cs[0].end_line == 60

def test_css_rules_are_packed_by_boundaries():
    cs = chunk_code("style.css", read_fixture("sample.css"))  # 30 rules of 4 lines each, no blank lines
    assert all(c.end_line - c.start_line + 1 <= 60 for c in cs) and len(cs) == 2

def test_unknown_extension_uses_windows():
    assert chunk_code("notes.txt", "a\n" * 70)[1].start_line == 51

def test_every_line_is_covered():
    src = read_fixture("sample.php"); cs = chunk_code("f.php", src)
    covered = {n for c in cs for n in range(c.start_line, c.end_line + 1)}
    nonblank = {i for i, l in enumerate(src.splitlines(), 1) if l.strip()}
    assert nonblank <= covered
```

- [ ] **Step 2: Run tests, expect FAIL** — `uv run pytest tests/test_chunk_code.py -v`
- [ ] **Step 3: Write the fixtures and implement `code.py` and `chunk_file`**
- [ ] **Step 4: Run tests, expect PASS**
- [ ] **Step 5: Commit** — `git commit -m "Add tree-sitter code chunker"`

---

### Task 5: Git source reader

**Files:**
- Create: `src/belay/gitsrc.py`, `tests/conftest.py` (fixture `make_repo`), `tests/test_gitsrc.py`

**Interfaces:**
- Produces:
  - `class GitError(Exception)`
  - `head(repo: Path, ref: str) -> str` — full commit SHA of `ref`; `GitError` if the repo or ref doesn't exist.
  - `list_files(repo: Path, ref: str) -> list[str]` — `git ls-tree -r -z --name-only <ref>`
  - `changed_files(repo: Path, old: str, new: str) -> list[str]` — `git diff --name-only -z --no-renames old new` (a rename shows as delete + add)
  - `class BlobReader` — context manager over one `git cat-file --batch` process: `BlobReader(repo: Path)`, `read(ref: str, path: str) -> bytes | None` (`None` when missing)
  - Test fixture `make_repo` → factory `make_repo(name: str = "repo") -> RepoHelper` with `write(path, text)`, `write_bytes(path, data)`, `mv(old, new)`, `commit(msg) -> str`, `branch(name)` (create and switch), `path`.

- [ ] **Step 1: Write the failing tests**

```python
def test_lists_committed_files_not_working_tree(make_repo):
    r = make_repo(); r.write("a.py", "x"); r.commit("1"); r.write("b.py", "y")   # b uncommitted
    assert list_files(r.path, "main") == ["a.py"]

def test_reads_blob_at_ref(make_repo):
    r = make_repo(); r.write("a.py", "one"); c1 = r.commit("1"); r.write("a.py", "two"); r.commit("2")
    with BlobReader(r.path) as b:
        assert b.read(c1, "a.py") == b"one" and b.read("main", "a.py") == b"two"
        assert b.read("main", "missing.py") is None

def test_changed_files_reports_rename_as_delete_and_add(make_repo):
    r = make_repo(); r.write("a.py", "x"); c1 = r.commit("1"); r.mv("a.py", "b.py"); c2 = r.commit("2")
    assert sorted(changed_files(r.path, c1, c2)) == ["a.py", "b.py"]

def test_head_of_missing_branch_raises(make_repo):
    r = make_repo(); r.write("a", "x"); r.commit("1")
    with pytest.raises(GitError, match="feature/gone"): head(r.path, "feature/gone")

def test_paths_with_spaces_and_unicode(make_repo):
    r = make_repo(); r.write("Notes/Één idee.md", "x"); r.commit("1")
    assert list_files(r.path, "main") == ["Notes/Één idee.md"]
```

- [ ] **Step 2: Run tests, expect FAIL** — `uv run pytest tests/test_gitsrc.py -v`
- [ ] **Step 3: Implement `gitsrc.py` and the fixture** (`make_repo` runs `git init -b main` with a local user name/email config)
- [ ] **Step 4: Run tests, expect PASS**
- [ ] **Step 5: Commit** — `git commit -m "Add git source reader"`

---

### Task 6: SQLite store

**Files:**
- Create: `src/belay/store.py`, `tests/test_store.py`

**Interfaces:**
- Consumes: `Chunk` (Task 3)
- Produces:
  - `@dataclass(frozen=True) ChunkRow(id: int, collection: str, source: str, branch: str, path: str, start_line: int, end_line: int, symbol: str | None, lang: str, text: str, sha256: str, commit: str, author: str | None, tags: list[str], indexed_at: str, model: str)` with property `body` (text without the header line)
  - `@dataclass(frozen=True) SourceState(name: str, branch: str, commit: str, indexed_at: str)`
  - `@dataclass(frozen=True) SourceStats(name: str, collection: str, files: int, chunks: int, branch: str, commit: str, indexed_at: str)`
  - `@dataclass(frozen=True) FileMeta(collection: str, source: str, branch: str, commit: str, author: str | None, model: str)`
  - `class Store`:
    - `__init__(self, path: Path, dim: int)` — opens/creates, loads sqlite-vec (`sqlite_vec.load`), WAL mode, creates schema
    - `get_source(name: str) -> SourceState | None`; `set_source(name: str, branch: str, commit: str) -> None`
    - `known_hashes(source: str, path: str) -> set[str]`
    - `apply_file(path: str, meta: FileMeta, chunks: list[Chunk], vectors: dict[str, list[float]]) -> tuple[int, int]` — makes the file's rows equal `chunks`: rows whose sha is still present are kept and get updated lines/symbol/commit; new shas are inserted with `vectors[sha]`; the rest are deleted. Returns `(added, removed)`. One transaction.
    - `delete_file(source: str, path: str) -> int`; `delete_source(name: str) -> None`
    - `fts_search(query: str, limit: int, collection: str | None = None, source: str | None = None) -> list[int]`
    - `vec_search(vector: list[float], limit: int, collection: str | None = None, source: str | None = None) -> list[int]`
    - `get_chunks(ids: list[int]) -> list[ChunkRow]` (same order as `ids`)
    - `stats() -> list[SourceStats]`
    - `close() -> None`

Schema: `chunks` table with the `ChunkRow` columns (`tags` as JSON text) and an index on `(source, path)`; `chunks_fts` = `fts5(text, symbol, path, content='chunks', content_rowid='id', tokenize="unicode61 tokenchars '_'")` kept in sync by the store (not triggers, so writes stay explicit in `apply_file`); `chunks_vec` = `vec0(embedding float[{dim}] distance_metric=cosine, collection text, source text)` with `rowid = chunks.id`; `sources(name primary key, branch, commit, indexed_at)`. Vectors are written with `sqlite_vec.serialize_float32`. Vector filters use the vec0 metadata columns in the `WHERE` clause alongside `embedding MATCH ? AND k = ?`.

FTS query building: extract `\w+` tokens from the query (Unicode), drop tokens shorter than 2 characters, wrap each in double quotes, join with ` OR `; an empty token list returns `[]` without querying. Order by `bm25(chunks_fts)`.

- [ ] **Step 1: Write the failing tests** (use `dim=4` and hand-made vectors)

```python
def test_apply_file_insert_keep_and_delete(tmp_path):
    s = Store(tmp_path / "t.db", dim=4)
    a, b = chunk("a", 1, 3), chunk("b", 4, 6)
    assert s.apply_file("x.py", META, [a, b], {a.sha256: V1, b.sha256: V2}) == (2, 0)
    a_moved = chunk("a", 10, 12)                          # same text, new lines
    assert s.apply_file("x.py", META, [a_moved], {}) == (0, 1)
    [row] = s.get_chunks(s.fts_search("a", 10))
    assert (row.start_line, row.end_line) == (10, 12)

def test_known_hashes(tmp_path): ...                      # returns the shas of the stored chunks for that file
def test_delete_file_removes_fts_and_vec_rows(tmp_path): ...  # fts_search and vec_search no longer return its ids

@pytest.mark.parametrize("q", ["what's foo()?", '"quoted', "a-b", "*", "AND", "NEAR(x y)", "", "?!"])
def test_fts_query_never_raises(tmp_path, q):
    s = seeded_store(tmp_path); s.fts_search(q, 10)       # no exception

def test_fts_matches_identifier_with_underscore(tmp_path):
    s = seeded_store(tmp_path)                            # contains a chunk with "handle_refund"
    assert s.get_chunks(s.fts_search("handle_refund", 5))[0].symbol == "handle_refund"

def test_vec_search_orders_by_cosine_and_filters_collection(tmp_path): ...
def test_source_state_roundtrip_and_stats(tmp_path): ...  # stats counts distinct files and chunks per source
def test_reopen_existing_db(tmp_path): ...                # data survives close/reopen
```

- [ ] **Step 2: Run tests, expect FAIL** — `uv run pytest tests/test_store.py -v`
- [ ] **Step 3: Implement `store.py`**
- [ ] **Step 4: Run tests, expect PASS**
- [ ] **Step 5: Commit** — `git commit -m "Add SQLite store"`

---

### Task 7: Embedder

**Files:**
- Create: `src/belay/embed.py`, `tests/test_embed.py`; add `FakeEmbedder` to `tests/conftest.py`

**Interfaces:**
- Produces:
  - `class Embedder(Protocol)`: `name: str`, `dim: int`, `embed_documents(texts: list[str]) -> list[list[float]]`, `embed_query(text: str) -> list[float]`
  - `class FastEmbedder` — `__init__(self, model: str = "BAAI/bge-small-en-v1.5", threads: int | None = None)`; uses `fastembed.TextEmbedding` (`embed` for documents in batches of 64, `query_embed` for queries); `dim` read from the first embedding (384 for the default)
  - `make_embedder(cfg: Config) -> Embedder`
  - Test-only `FakeEmbedder(dim=8)`: deterministic vectors from word hashes, so texts sharing words are close

- [ ] **Step 1: Write the failing tests**

```python
def test_fake_embedder_similarity():
    e = FakeEmbedder()
    q = e.embed_query("webhook retry")
    near, far = e.embed_documents(["retry the webhook", "css grid layout"])
    assert cosine(q, near) > cosine(q, far)

@pytest.mark.slow
def test_fastembed_default_model():
    e = FastEmbedder()
    [v] = e.embed_documents(["def handle_refund(order): ..."])
    assert e.dim == 384 and len(v) == 384
    assert len(e.embed_query("refund handling")) == 384
```

- [ ] **Step 2: Run tests, expect FAIL** — `uv run pytest tests/test_embed.py -v -m "slow or not slow"`
- [ ] **Step 3: Implement `embed.py` and `FakeEmbedder`**
- [ ] **Step 4: Run tests, expect PASS** — same command (first run downloads the model, ~70 MB)
- [ ] **Step 5: Commit** — `git commit -m "Add embedder"`

---

### Task 8: Indexer

**Files:**
- Create: `src/belay/index.py`, `tests/test_index.py`

**Interfaces:**
- Consumes: `SourceConfig`, `Config` (Task 1); `is_indexable`, `find_secret` (Task 2); `chunk_file` (Task 4); `head`, `list_files`, `changed_files`, `BlobReader`, `GitError` (Task 5); `Store`, `FileMeta` (Task 6); `Embedder` (Task 7)
- Produces:
  - `@dataclass IndexResult(source: str, files: int = 0, added: int = 0, removed: int = 0, secrets_skipped: int = 0, error: str | None = None)`
  - `class Indexer`: `__init__(self, store: Store, embedder: Embedder, cfg: Config)`; `index_source(self, src: SourceConfig, full: bool = False) -> IndexResult`; `index_all(self, names: list[str] | None = None, full: bool = False) -> list[IndexResult]`

Behaviour of `index_source`:
1. `repo = src.path`; `new = head(repo, src.branch)`. Any `GitError` or missing path → return `IndexResult(error=...)` naming the source, branch and path.
2. `state = store.get_source(src.name)`. If `full`, no state, or `state.branch != src.branch`: `store.delete_source(src.name)` and take every file from `list_files`. Else if `state.commit == new`: nothing to do. Else: `changed_files(repo, state.commit, new)`.
3. For each path: if not present at `new` → `delete_file`. If `src.collection == "notes"` and the path doesn't end in `.md`, skip. If `is_indexable` fails → `delete_file` (it may have been indexed before). Decode with `utf-8`, `errors="replace"`. `chunk_file`; drop chunks where `find_secret(chunk.body)` is not `None`, logging `f"secret skipped: {source}:{path}:{chunk.start_line + n - 1}"` where `n` is the body line `find_secret` returned to stderr; embed only chunks whose sha isn't in `known_hashes`; `apply_file` with `FileMeta(author=...)` per Global Constraints and `model = embedder.name`.
4. `store.set_source(src.name, src.branch, new)` only after all files succeed.

- [ ] **Step 1: Write the failing tests** (use `make_repo` and `FakeEmbedder`)

```python
def test_first_index_then_incremental(make_repo, tmp_path):
    r = make_repo(); r.write("a.py", "def f():\n    return 1\n"); r.write("b.py", "def g(): pass\n"); r.commit("1")
    ix = indexer(tmp_path, source(r))
    assert ix.index_source(SRC).files == 2
    r.write("a.py", "def f():\n    return 2\n"); r.commit("2")
    res = ix.index_source(SRC)
    assert res.files == 1 and res.added == 1 and res.removed == 1

def test_unchanged_commit_is_noop(...): ...                    # files == 0, embedder not called
def test_deleted_file_rows_removed(...): ...
def test_branch_change_reindexes_from_scratch(...): ...        # only files from the new branch remain

def test_secret_chunk_dropped(make_repo, tmp_path, capsys):
    r = make_repo(); r.write("cfg.py", "def ok(): pass\n\nAPI_KEY = 'abcd1234efgh'\n"); r.commit("1")
    res = indexer(tmp_path, source(r)).index_source(SRC)
    assert res.secrets_skipped == 1 and "abcd1234efgh" not in capsys.readouterr().err

def test_denied_files_skipped(...): ...                        # .env and wp-config.php never indexed
def test_notes_author_and_md_only(...): ...                    # Claude/x.md -> claude, Areas/y.md -> owner, img.png skipped

def test_latin1_file_indexed(make_repo, tmp_path):
    r = make_repo(); r.write_bytes("old.php", "<?php // café\nfunction f() {}\n".encode("latin-1")); r.commit("1")
    assert indexer(tmp_path, source(r)).index_source(SRC).error is None

def test_missing_branch_errors_but_others_index(make_repo, tmp_path):
    good, bad = make_repo("good"), make_repo("bad")             # bad configured with branch "feature/gone"
    results = indexer(tmp_path, source(good), source(bad, branch="feature/gone")).index_all()
    assert results[0].error is None and "feature/gone" in results[1].error
```

- [ ] **Step 2: Run tests, expect FAIL** — `uv run pytest tests/test_index.py -v`
- [ ] **Step 3: Implement `index.py`**
- [ ] **Step 4: Run tests, expect PASS**
- [ ] **Step 5: Commit** — `git commit -m "Add incremental indexer"`

---

### Task 9: Hybrid search and output format

**Files:**
- Create: `src/belay/search.py`, `tests/test_search.py`

**Interfaces:**
- Consumes: `Store`, `ChunkRow` (Task 6); `Embedder` (Task 7)
- Produces:
  - `rrf(rankings: list[list[int]], k: int = 60) -> list[int]` — score `Σ 1/(k + rank)`, rank starting at 1; ties broken by first appearance
  - `search(store: Store, embedder: Embedder, query: str, k: int = 5, collection: str | None = None, source: str | None = None, path: str | None = None, lang: str | None = None) -> list[ChunkRow]` — 50 FTS + 50 vector candidates, RRF, then `path` (`fnmatch` glob) and `lang` filters, then top `k`
  - `format_hits(hits: list[ChunkRow], cap_tokens: int = 1500) -> str`

Output per hit, blocks separated by a blank line:

```
[1] code · api-server · src/webhooks/retry.ts:110-145 · retryWebhook() · dev@a1b2c3d
<body>
```

`symbol` gets `()` appended for code chunks whose lang isn't css/scss/markdown; omitted (with its ` · `) when `None`. Commit is the first 7 characters. For notes the first line is `[n] notes · vault · Areas/api.md:9-14 · Webhooks > Retries`. When adding a block would pass the cap, trim its body by whole lines to fit and end it with `… trimmed at line N, use read_lines`; if not even the header fits, stop. No hits → `No results.`

- [ ] **Step 1: Write the failing tests**

```python
def test_rrf_rewards_agreement(): assert rrf([[1, 2, 3], [3, 1, 4]])[:2] == [1, 3]
def test_search_combines_keyword_and_vector(seeded): ...        # identifier-only query and paraphrase query both find the target chunk
def test_path_and_lang_filters(seeded): ...
def test_format_header_and_body(seeded):
    out = format_hits([code_row()], 1500)
    assert out.startswith("[1] code · api-server · src/webhooks/retry.ts:110-145 · retryWebhook() · dev@a1b2c3d\n")
def test_format_respects_cap():
    out = format_hits([big_row(lines=400)] * 3, 1500)
    assert len(out) // 4 <= 1500 and "use read_lines" in out
def test_no_results(): assert format_hits([], 1500) == "No results."
```

- [ ] **Step 2: Run tests, expect FAIL** — `uv run pytest tests/test_search.py -v`
- [ ] **Step 3: Implement `search.py`**
- [ ] **Step 4: Run tests, expect PASS**
- [ ] **Step 5: Commit** — `git commit -m "Add hybrid search"`

---

### Task 10: CLI — index, reindex, search, sources

**Files:**
- Modify: `src/belay/cli.py`
- Create: `tests/test_cli.py`

**Interfaces:**
- Consumes: `load_config`, `default_config_path` (Task 1); `Indexer` (Task 8); `search`, `format_hits` (Task 9); `Store.stats` (Task 6); `make_embedder` (Task 7)
- Produces (all accept `--config PATH`):
  - `belay index [--source NAME ...] [--full]` — one line per source: `name: N files, +A −R chunks, S secrets skipped` or `name: ERROR <message>`; exit 1 if any source errored
  - `belay reindex [--source NAME ...]` — same as `index --full`
  - `belay search QUERY [--collection code|notes] [--source NAME] [--path GLOB] [--lang L] [-k N]` — prints `format_hits` with `cfg.response_cap_tokens`
  - `belay sources` — table from `Store.stats()`
  - `main()` builds the embedder lazily so `belay sources` doesn't load the model

- [ ] **Step 1: Write the failing tests** (monkeypatch `make_embedder` to return `FakeEmbedder`)

```python
def test_index_then_search_end_to_end(make_repo, tmp_path, capsys):
    cfg = write_config(tmp_path, make_repo_with_retry_code())
    assert main(["--config", str(cfg), "index"]) == 0
    assert main(["--config", str(cfg), "search", "retryWebhook"]) == 0
    assert "retryWebhook()" in capsys.readouterr().out

def test_index_exit_code_on_source_error(...): ...   # one bad branch -> exit 1, good source still indexed
def test_reindex_is_full(...): ...
def test_sources_lists_counts(...): ...
def test_missing_config_message(tmp_path, capsys):   # exit 2, message names the path
```

- [ ] **Step 2: Run tests, expect FAIL** — `uv run pytest tests/test_cli.py -v`
- [ ] **Step 3: Implement the subcommands**
- [ ] **Step 4: Run tests, expect PASS**
- [ ] **Step 5: Commit** — `git commit -m "Add index, search and sources commands"`

---

### Task 11: Eval runner and question drafting

**Files:**
- Create: `src/belay/evals.py`, `src/belay/transcripts.py`, `tests/test_evals.py`, `tests/test_transcripts.py`, `tests/fixtures/transcripts/session1.jsonl`
- Modify: `src/belay/cli.py`

**Interfaces:**
- Consumes: `search` (Task 9); `Config` (Task 1); `list_files` (Task 5)
- Produces:
  - `transcripts.iter_sessions(root: Path = Path("~/.claude/projects").expanduser(), since: date | None = None, until: date | None = None) -> Iterator[Session]`
  - `@dataclass Session(id: str, cwd: str | None, turns: list[Turn])`; `@dataclass Turn(user_text: str | None, usage: Usage | None, tool_calls: list[ToolCall])`; `@dataclass Usage(input: int, cache_read: int, cache_write: int, output: int)`; `@dataclass ToolCall(name: str, input: dict, result_chars: int)` — parsed from the JSONL lines (`type` `user`/`assistant`, `message.content` lists, `tool_use` / `tool_result` blocks matched by id, `message.usage`). Unparseable lines are skipped.
  - `@dataclass EvalItem(q: str, expect: list[str], source: str | None = None)`; `load_eval(path: Path) -> list[EvalItem]` (YAML list of `{q, expect, source?}`)
  - `@dataclass EvalResult(recall: float, total: int, misses: list[tuple[EvalItem, list[str]]])`; `run_eval(store, embedder, items: list[EvalItem], k: int = 5) -> EvalResult` — a hit when any expected path equals a returned `path` (and `source` matches if given)
  - `draft_eval(sessions: Iterable[Session], cfg: Config, limit: int = 40) -> list[EvalItem]` — for each user prompt longer than 20 characters in a session whose `cwd` is inside a configured source `path`: the files that `Read`/`Edit`/`Write` tool calls touched in the turns until the next user prompt, made relative to the source path and kept only if indexed (`list_files` at the source branch); prompts with no such files are dropped; newest first
  - CLI: `belay eval FILE [--min 0.8] [-k 5]` prints `recall@k: 0.84 (21/25)` and each miss with its top paths, exits 1 below `--min`; `belay eval-draft --out FILE [--limit 40]` writes YAML

- [ ] **Step 1: Write the failing tests**

```python
def test_parses_usage_and_tool_results():
    [s] = list(iter_sessions(FIXTURES / "transcripts"))
    assert s.turns[1].usage.cache_read == 55208
    assert s.turns[1].tool_calls[0].name == "Bash" and s.turns[1].tool_calls[0].result_chars == 1234

def test_skips_corrupt_lines(): ...
def test_run_eval_recall(seeded_store_with_known_files): ...   # 2 of 3 items hit -> recall 0.667, one miss listed
def test_draft_eval_maps_reads_to_source_paths(tmp_path): ...  # Read of /x/repo/src/a.py in cwd /x/repo -> expect ["src/a.py"]
def test_draft_eval_drops_prompts_without_files(...): ...
def test_eval_cli_exit_code_below_min(...): ...
```

- [ ] **Step 2: Run tests, expect FAIL** — `uv run pytest tests/test_evals.py tests/test_transcripts.py -v`
- [ ] **Step 3: Implement `transcripts.py`, `evals.py`, the two subcommands, and the fixture** (fixture hand-written, no real data)
- [ ] **Step 4: Run tests, expect PASS**
- [ ] **Step 5: Commit** — `git commit -m "Add eval runner and drafting"`

---

### Task 12: Token report

**Files:**
- Create: `src/belay/report.py`, `tests/test_report.py`
- Modify: `src/belay/cli.py`

**Interfaces:**
- Consumes: `iter_sessions`, `Session` (Task 11)
- Produces:
  - `@dataclass ReportRow(label: str, value: str)`; `build_report(sessions: Iterable[Session]) -> list[ReportRow]`
  - CLI `belay report [--since YYYY-MM-DD] [--until YYYY-MM-DD]`

Rows, in this order: sessions; context before first message (median, first assistant turn's `input + cache_read + cache_write`); peak context per session (median / max); cache-read tokens (sum); output tokens (sum); exploration calls and output (`Bash` whose command starts, after an optional `cd …&&`/`;`, with `grep rg cat find ls head tail sed awk tree wc`, plus `Read`, `Grep`, `Glob`; output ≈ `result_chars // 4`); `belay search` calls (tool names ending in `belay__search` or `__search` on a server named `belay`) and their output. Numbers formatted with thousands separators.

- [ ] **Step 1: Write the failing tests**

```python
def test_report_values_from_fixture():
    rows = dict((r.label, r.value) for r in build_report(iter_sessions(FIXTURES / "transcripts")))
    assert rows["Sessions"] == "1"
    assert rows["Context before first message (median)"] == "55,208"
    assert rows["Exploration calls"] == "2 calls, ~617 tokens"

def test_report_date_filter(...): ...
def test_report_empty(): assert dict(...)["Sessions"] == "0"
```

- [ ] **Step 2: Run tests, expect FAIL** — `uv run pytest tests/test_report.py -v`
- [ ] **Step 3: Implement `report.py` and the subcommand**
- [ ] **Step 4: Run tests, expect PASS**
- [ ] **Step 5: Commit** — `git commit -m "Add token report"`

---

### Task 13: Public repo readiness

**Files:**
- Create: `README.md`, `LICENSE`, `belay.example.toml`, `evals/example.yaml`, `tests/test_public_repo.py`

**Interfaces:**
- Consumes: everything above

Content decisions:
- `LICENSE`: MIT, copyright line `Copyright (c) 2026 Belay contributors`.
- `belay.example.toml`: the TOML shape from Task 1, placeholder values only (`you/api-server`, `~/Projects/api-server`, a `notes` source named `vault`).
- `evals/example.yaml`: 8 questions about Belay's own code, with this repo as the source (e.g. "where are secrets detected?" → `src/belay/filters.py`; "how are search results merged?" → `src/belay/search.py`).
- `README.md` sections: what Belay is (map, not workplace; one paragraph), how it saves tokens (one paragraph), install with `uv`, config, `belay index` / `search` / `eval` / `report`, the suggested `CLAUDE.md` line, roadmap (server, connector, `save_note` = Plan 2), license.

- [ ] **Step 1: Write the failing tests**

```python
def test_no_private_strings_in_tracked_files():
    deny = Path("private/denylist.txt")                  # one string per line; gitignored; test skips if absent
    if not deny.exists(): pytest.skip("no private denylist")
    words = [w.strip() for w in deny.read_text().splitlines() if w.strip()]
    tracked = subprocess.run(["git", "ls-files", "-z"], capture_output=True, text=True).stdout.split("\0")
    hits = [(f, w) for f in tracked if f and Path(f).is_file() for w in words if w.lower() in Path(f).read_text(errors="ignore").lower()]
    assert hits == []

def test_example_config_loads(): load_config(Path("belay.example.toml"))
def test_example_eval_loads(): assert len(load_eval(Path("evals/example.yaml"))) == 8
def test_gitignore_covers_private(): assert {"private/", "belay.toml", "*.db"} <= set(Path(".gitignore").read_text().split())
```

- [ ] **Step 2: Create `private/denylist.txt`** with the server IP, the owner's domains, GitHub username, email domain and org name (taken from `private/instance.md`); not committed.
- [ ] **Step 3: Run tests, expect FAIL** — `uv run pytest tests/test_public_repo.py -v`
- [ ] **Step 4: Write the files**
- [ ] **Step 5: Run the full suite, expect PASS** — `uv run pytest -v`
- [ ] **Step 6: Self-index check** — write `private/self.toml` with this repo as one `code` source, run `uv run belay --config private/self.toml index` then `uv run belay --config private/self.toml eval evals/example.yaml`. Expected: `recall@5` ≥ 0.8, i.e. at least 7 of 8.
- [ ] **Step 7: Commit** — `git commit -m "Add README, license and example config"`

---

### Task 14: Eval gate on the owner's real sources (manual, private)

Nothing in this task is committed; results go in `private/`.

- [ ] **Step 1: Write `private/belay.toml`** with the sources listed in `private/instance.md` (own repos and the org repos, each at its currently checked-out branch, plus the vault).
- [ ] **Step 2: Index and time it** — `/usr/bin/time -v uv run belay --config private/belay.toml index`. Record wall time, max RSS, chunk count (`belay sources`) in `private/instance.md`.
- [ ] **Step 3: Baseline report** — `uv run belay report --until 2026-12-07 > private/report-baseline.txt`.
- [ ] **Step 4: Draft questions** — `uv run belay --config private/belay.toml eval-draft --out private/evals/draft.yaml --limit 40`.
- [ ] **Step 5: Owner review** — the owner edits `private/evals/draft.yaml` into `private/evals/code.yaml` with at least 25 questions whose expected files are right. Stop here until that's done.
- [ ] **Step 6: Run the gate** — `uv run belay --config private/belay.toml eval private/evals/code.yaml --min 0.8`. Expected: exit 0. If it fails, look at the misses, adjust chunking or ranking in a separate, tested change, and rerun. Record the final recall in `private/instance.md`.
- [ ] **Step 7: Query latency and memory** — run 20 searches from `code.yaml` with `/usr/bin/time -v`; record p95 and max RSS. RSS must be under 400 MB.

When the gate passes, Plan 2 (server) gets written from the spec and these measurements.
