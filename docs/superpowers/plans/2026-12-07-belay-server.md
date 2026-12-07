# Belay Server Implementation Plan (Plan 2 of 2)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run Belay as a remote MCP server on a small VPS: four tools (`search`, `read_lines`, `save_note`, `sources`) behind GitHub login, with sources kept current by polling GitHub, usable as one custom connector from claude.ai, the Claude phone app and Claude Code.

**Architecture:** One Python process (`belay serve`) runs a FastMCP streamable-HTTP app on `127.0.0.1:<port>` behind nginx, plus a background sync thread. The sync thread keeps a bare clone per source under `<data_dir>/repos/<name>.git`, polls `git ls-remote` every interval, fetches changed branches and runs the Plan 1 indexer. `save_note` writes a new file into the vault's `Claude/` folder with git plumbing (no working tree), pushes it and indexes it. Two SQLite connections share `belay.db` in WAL mode: a writer used only under a writer lock (sync, `save_note`) and a reader for the tools, so searches never wait for an index run.

**Tech Stack:** Plan 1 stack plus `fastmcp` 4.2.x (`GitHubProvider` OAuth proxy, `FileTreeStore` + `FernetEncryptionWrapper` from `py-key-value-aio` for persistent login state), git CLI, systemd, nginx.

**Spec:** `docs/superpowers/specs/2026-12-07-belay-design.md` (§6.1, §6.4, §6.6–6.10, §7, §8)

**Verified external facts (2026-12-07):**
- claude.ai custom connectors: client registration via Client ID Metadata Documents (preferred) or Dynamic Client Registration; redirect URL `https://claude.ai/api/mcp/auth_callback` (web, desktop and mobile); streamable HTTP; public HTTPS on port 443 only; on a 401 the server must send `WWW-Authenticate: Bearer resource_metadata="…"`, and that metadata's `resource` must equal the URL the user enters; PKCE S256. Connectors added on the web appear in the mobile app. (claude.com/docs/connectors/building/authentication)
- Claude Code: `claude mcp add --transport http belay --scope user https://<host>/mcp`, then `/mcp` to log in; random loopback redirect `http://localhost:<port>/callback`; supports DCR and CIMD. Tool output above 25,000 tokens is cut; upfront tool descriptions are cut at 4,096 characters. (code.claude.com/docs/en/mcp)
- FastMCP 4.2.7 `GitHubProvider(client_id, client_secret, base_url, redirect_path="/auth/callback", allowed_client_redirect_uris, client_storage, jwt_signing_key, enable_cimd=True, …)`. Verified tokens carry `claims["login"]`. No built-in user allowlist. Default storage is a dev-only disk store; production needs `jwt_signing_key` and `client_storage`. The GitHub OAuth App's callback is `<base_url>/auth/callback`.

**Out of scope:** webhooks, multi-user, editing notes, wikilink expansion, a hosted service.

## Global Constraints

- Everything from Plan 1's Global Constraints still holds (public repo, no personal data committed; 1,500-token cap; denylist; secret handling; one-line commits, no trailers; no added comments).
- Resident memory of `belay serve` ≤ 400 MB including the model (spec §7). Embedding batch stays 4.
- The GitHub token never appears in argv, URLs, logs, error messages or files other than the operator's token file. Git gets it through `GIT_ASKPASS` and an environment variable only.
- Belay writes only new files under the vault's top-level `Claude/` folder. It never modifies or deletes an existing file in any repo.
- Tool descriptions: one or two sentences each, all four together under 1,000 characters.
- Only GitHub logins listed in `allowed_users` can use the server; everyone else gets HTTP 401.
- `read_lines` returns at most 200 lines; denied paths are refused; lines matching the secret scan are replaced with `[redacted: possible secret]`.
- Poll interval default 300 s. Sources without a `path` are cloned to `<data_dir>/repos/<name>.git`.
- No Docker. The systemd unit sets `Nice=10` and `MemoryMax=450M`.

## Review Focus

1. **Token leakage through git errors** (a fetch fails and git prints the remote URL or prompt text): `GitError` messages and logs never contain the token. Test in Task 2.
2. **Hostile note titles** (`../../etc/passwd`, `Claude/../x`, empty, 300 characters, emoji): the file always lands at `Claude/<date>-<slug>.md` with a safe ASCII slug; an existing name gets `-2`, `-3`. Test in Task 3.
3. **The vault moved on GitHub while a note was being saved** (Obsidian Git pushed in between): the push is retried on top of the new head without losing either change. Test in Task 3.
4. **A force-pushed branch** (history rewritten on GitHub): the fetch updates the local ref and the index reflects the new tree. Test in Task 2.
5. **A GitHub user not on the allowlist** completes OAuth: every MCP request from them gets 401. Test in Task 5.

---

### Task 1: Server config

**Files:**
- Modify: `src/belay/config.py`, `belay.example.toml`, `tests/test_config.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) ServerConfig(base_url: str, host: str = "127.0.0.1", port: int = 8765, poll_interval: int = 300, github_token_file: Path | None = None, oauth_client_id: str = "", oauth_client_secret_file: Path | None = None, jwt_key_file: Path | None = None, allowed_users: list[str] = [], notes_source: str | None = None, git_author: str = "Belay <belay@localhost>")`
  - `Config.server: ServerConfig | None` (from an optional `[server]` table; `~` expanded in the file paths)
  - A source with `url` and no `path` gets `path = data_dir / "repos" / f"{name}.git"` (so the Plan 1 "no local path" error now only fires when neither is set).
  - `notes_source_of(cfg) -> SourceConfig` — `server.notes_source` if set, else the only `notes` source; `ConfigError` when none or ambiguous.

- [ ] **Step 1: Write the failing tests**

```python
def test_server_section_parsed(tmp_path):
    cfg = load_config(write(tmp_path, MINIMAL_TOML + SERVER))  # SERVER: base_url, allowed_users = ["someone"], github_token_file = "~/t"
    assert cfg.server.base_url == "https://belay.example.com" and cfg.server.port == 8765
    assert cfg.server.allowed_users == ["someone"] and cfg.server.github_token_file == Path.home() / "t"

def test_no_server_section_is_none(tmp_path): assert load_config(write(tmp_path, MINIMAL_TOML)).server is None
def test_url_only_source_gets_repo_path(tmp_path): ...       # path == data_dir/"repos"/"api.git"
def test_server_requires_base_url_and_users(tmp_path): ...   # ConfigError naming the missing key
def test_notes_source_of(tmp_path): ...                      # one notes source -> it; two without notes_source -> ConfigError
```

- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_config.py -v`
- [ ] **Step 3: Implement**; add a commented `[server]` section with placeholders to `belay.example.toml`
- [ ] **Step 4: Run the full suite, expect PASS** — `uv run pytest`
- [ ] **Step 5: Commit** — `git commit -am "Add server config"`

---

### Task 2: Git sync (clone, poll, fetch)

**Files:**
- Create: `src/belay/gitsync.py`, `tests/test_gitsync.py`
- Modify: `tests/conftest.py` (helper to make a bare "remote" from a `RepoHelper`)

**Interfaces:**
- Consumes: `SourceConfig`, `Config` (Task 1); `head`, `GitError` (Plan 1 `gitsrc`); `Indexer`, `IndexResult` (Plan 1)
- Produces:
  - `class GitAuth` — `__init__(self, token_file: Path | None, workdir: Path)`; `env() -> dict[str, str]`: when a token exists, writes `<workdir>/askpass.sh` (mode 0700, contains no secret: prints `x-access-token` for a Username prompt, else `$BELAY_GIT_TOKEN`) and returns `GIT_ASKPASS`, `BELAY_GIT_TOKEN`, `GIT_TERMINAL_PROMPT=0`; without a token returns only `GIT_TERMINAL_PROMPT=0`. `scrub(text) -> str` replaces the token with `***`.
  - `remote_head(url: str, branch: str, auth: GitAuth) -> str` — `git ls-remote <url> refs/heads/<branch>`; `GitError` (scrubbed) when the branch is missing.
  - `ensure_clone(src: SourceConfig, auth: GitAuth) -> None` — `git clone --bare --single-branch --branch <branch> <url> <path>` when `path` doesn't exist.
  - `fetch_branch(src: SourceConfig, auth: GitAuth) -> str` — `git fetch <url> +refs/heads/<b>:refs/heads/<b>`; returns the new head.
  - `class Syncer` — `__init__(self, cfg: Config, indexer: Indexer, lock: threading.Lock, auth: GitAuth)`; `poll_once() -> list[IndexResult]`: for each source with a `url`, ensure the clone, compare `remote_head` with the local branch head, fetch when they differ, then (under `lock`) `indexer.index_source(src)`; a failing source is reported as an `IndexResult` error and the others continue; sources with only a `path` are indexed as in Plan 1. `run_forever(stop: threading.Event) -> None` loops `poll_once` every `poll_interval` seconds and logs one line per source that changed or failed.

Local paths work as git URLs, so tests use bare repos made from `make_repo` as remotes.

- [ ] **Step 1: Write the failing tests**

```python
def test_first_poll_clones_and_indexes(make_repo, tmp_path): ...       # bare clone exists, chunks indexed, result.error is None
def test_unchanged_remote_does_not_fetch(make_repo, tmp_path, monkeypatch): ...  # fetch_branch not called on 2nd poll
def test_new_commit_is_fetched_and_indexed(make_repo, tmp_path): ...    # push a change to the remote; next poll indexes it
def test_force_push_updates_index(make_repo, tmp_path): ...             # rewrite remote history (amend + force); old file content gone from search
def test_missing_branch_errors_others_continue(make_repo, tmp_path): ...
def test_askpass_never_contains_token(tmp_path):
    auth = GitAuth(token_file, tmp_path)   # token "ghp_SECRETVALUE..."
    env = auth.env()
    assert "SECRETVALUE" not in Path(env["GIT_ASKPASS"]).read_text() and os.stat(env["GIT_ASKPASS"]).st_mode & 0o777 == 0o700
def test_git_errors_are_scrubbed(tmp_path): ...                         # a GitError built from output containing the token shows ***
```

- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_gitsync.py -v`
- [ ] **Step 3: Implement `gitsync.py`**
- [ ] **Step 4: Run the full suite, expect PASS**
- [ ] **Step 5: Commit** — `git commit -m "Add git sync with polling"`

---

### Task 3: Saving notes

**Files:**
- Create: `src/belay/notes.py`, `tests/test_notes.py`

**Interfaces:**
- Consumes: `GitAuth`, `fetch_branch` (Task 2); `SourceConfig` (Task 1)
- Produces:
  - `slugify(title: str) -> str` — ASCII lowercase, `[a-z0-9-]`, runs of other characters become one `-`, trimmed, at most 60 characters, `note` when empty.
  - `render_note(title: str, body: str, tags: list[str], links: list[str], day: date) -> str` — YAML frontmatter `type: note`, `date`, `tags`, `author: claude`; then `# <title>`, the body, and a `Links:` line of `[[link]]` items when `links` is non-empty.
  - `save_note(src: SourceConfig, auth: GitAuth, author: str, title: str, body: str, tags: list[str] = [], links: list[str] = [], day: date | None = None) -> str` — returns the new path `Claude/<YYYY-MM-DD>-<slug>.md` (suffix `-2`, `-3`… when taken). Builds the commit with plumbing in the bare clone: `hash-object -w`, a temporary index (`GIT_INDEX_FILE`) from `read-tree <head>`, `update-index --add --cacheinfo`, `write-tree`, `commit-tree -p <head>` with `author` as author and committer, then `git push <url> <commit>:refs/heads/<branch>`. On a rejected push: `fetch_branch`, rebuild on the new head (re-checking the name), retry up to 3 times; then update the local ref. Never overwrites, never touches other paths.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("title,slug", [("Webhook retries", "webhook-retries"), ("../../etc/passwd", "etc-passwd"),
    ("", "note"), ("Één idee 🚀", "een-idee"), ("x" * 300, "x" * 60)])
def test_slugify(title, slug): assert slugify(title) == slug

def test_render_note_frontmatter(): ...                     # yaml.safe_load of the frontmatter has type/date/tags/author: claude
def test_save_note_pushes_new_file_only(make_repo, tmp_path): ...   # remote gets Claude/2026-12-07-x.md; every other path unchanged
def test_save_note_never_overwrites(make_repo, tmp_path): ...       # same title twice -> -2 suffix, first file intact
def test_save_note_retries_when_remote_moved(make_repo, tmp_path, monkeypatch):
    ...  # a commit lands on the remote between fetch and push (patch the first push to push a foreign commit first); both changes end up on the remote
def test_save_note_hostile_title_stays_in_claude_folder(make_repo, tmp_path): ...
```

- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_notes.py -v`
- [ ] **Step 3: Implement `notes.py`**
- [ ] **Step 4: Run the full suite, expect PASS**
- [ ] **Step 5: Commit** — `git commit -m "Add note saving"`

---

### Task 4: Tool functions

**Files:**
- Create: `src/belay/tools.py`, `tests/test_tools.py`
- Modify: `src/belay/store.py` (`Store(..., threads: bool = False)` passes `check_same_thread=not threads`), `src/belay/cli.py` (move the `sources` table into `format_sources(stats: list[SourceStats]) -> str`, used by `cmd_sources` and `Tools.sources`)

**Interfaces:**
- Consumes: `search`, `format_hits` (Plan 1); `Store`, `SourceStats` (Plan 1); `BlobReader`, `is_denied`, `find_secret` (Plan 1); `save_note`, `notes_source_of` (Tasks 1, 3); `Indexer` (Plan 1)
- Produces (each returns compact text, never raises to the caller; errors come back as one line starting with `Error:`):
  - `class Tools` — `__init__(self, cfg: Config, reader: Store, embedder: Embedder, indexer: Indexer, write_lock: threading.Lock, auth: GitAuth)`
  - `search(query: str, collection: str | None = None, source: str | None = None, path: str | None = None, k: int = 5) -> str` — `k` clamped to 1–10; `format_hits` with `cfg.response_cap_tokens`
  - `read_lines(source: str, path: str, start: int, end: int) -> str` — reads the blob at the source's indexed commit (`reader.get_source`), header line `source · path:start-end · branch@commit7`, then the lines; at most 200 lines; unknown source, missing file, denied path and binary file give an `Error:` line; secret lines redacted
  - `save_note(title: str, body: str, tags: list[str] | None = None, links: list[str] | None = None) -> str` — under `write_lock`: `notes.save_note`, then `indexer.index_source(notes source)`; returns `Saved <path>` 
  - `sources() -> str` — `format_sources(reader.stats())`

- [ ] **Step 1: Write the failing tests** (real store and repos, `FakeEmbedder`)

```python
def test_search_returns_formatted_hits(...): ...
def test_search_clamps_k(...): ...                          # k=50 -> at most 10 blocks
def test_read_lines_range_and_header(...): ...
def test_read_lines_caps_at_200(...): ...
def test_read_lines_refuses_denied_path(...): ...           # ".env" -> "Error: ..."
def test_read_lines_redacts_secret_lines(...): ...
def test_read_lines_unknown_source(...): ...
def test_save_note_is_searchable_immediately(...): ...      # save_note then search finds it, author claude
def test_sources_lists_counts(...): ...
```

- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_tools.py -v`
- [ ] **Step 3: Implement `tools.py` and the `Store` flag**
- [ ] **Step 4: Run the full suite, expect PASS**
- [ ] **Step 5: Commit** — `git commit -m "Add MCP tool functions"`

---

### Task 5: MCP server, login and `belay serve`

**Files:**
- Create: `src/belay/server.py`, `tests/test_server.py`
- Modify: `src/belay/cli.py`, `pyproject.toml` (add `fastmcp>=4.2,<5`)

**Interfaces:**
- Consumes: `Tools` (Task 4); `Syncer`, `GitAuth` (Task 2); `ServerConfig` (Task 1)
- Produces:
  - `class AllowlistGitHubProvider(GitHubProvider)` — `__init__(self, allowed_users: list[str], **kwargs)`; `async load_access_token(token) -> AccessToken | None` returns the parent's result only when `claims["login"]` is in `allowed_users` (case-insensitive), else `None` (FastMCP answers 401).
  - `make_auth(cfg: Config) -> AllowlistGitHubProvider` — client id from config, secret and JWT key read from their files; `base_url = server.base_url`; `allowed_client_redirect_uris = ["https://claude.ai/api/mcp/auth_callback", "http://localhost:*/callback", "http://127.0.0.1:*/callback"]`; `client_storage = FernetEncryptionWrapper(FileTreeStore(data_directory=data_dir / "oauth"), source_material=<jwt key>, salt="belay")`; `jwt_signing_key = <jwt key>`.
  - `build_server(tools: Tools, auth=None) -> FastMCP` — registers the four tools with these descriptions (exact copy):
    - `search`: "Find code or notes by meaning or identifier. Returns a few snippets with source, path, line range and commit; call this before grep or opening files."
    - `read_lines`: "Read up to 200 lines of an indexed file, e.g. to see past a trimmed search hit."
    - `save_note`: "Save a new note (a decision, postmortem or summary) to the vault's Claude/ folder. Never edits existing notes."
    - `sources`: "List the indexed repositories and the vault with their branch, commit and size."
  - `serve(cfg: Config) -> None` — opens the writer and reader stores (`threads=True`), one embedder, the `Indexer` on the writer, a `threading.Lock`, the `Syncer` thread (`daemon=True`), and runs `build_server(...).run(transport="http", host=server.host, port=server.port, path="/mcp")` with `allowed_hosts` set to the host of `base_url` plus `127.0.0.1`.
  - CLI: `belay serve`, `belay sync` (one `poll_once`, prints the Plan 1 index lines, exit 1 on any error), `belay prefetch` (downloads the embedding model and the tree-sitter grammars for every supported language, so the server never fetches them during indexing).

- [ ] **Step 1: Write the failing tests**

```python
async def test_tools_listed_with_short_descriptions(server):        # fastmcp.Client(build_server(tools)) in memory
    names = {t.name: t.description for t in await client.list_tools()}
    assert set(names) == {"search", "read_lines", "save_note", "sources"}
    assert sum(len(d) for d in names.values()) < 1000

async def test_search_tool_end_to_end(server): ...                  # call_tool("search", {"query": ...}) text contains the hit header
async def test_allowlist_rejects_other_users(monkeypatch):
    # patch GitHubProvider.load_access_token to return AccessToken(claims={"login": "intruder"}) -> None; "Owner" vs allowed ["owner"] -> passes
async def test_make_auth_reads_secret_files(tmp_path): ...           # secret not in repr/logs; storage under data_dir/oauth
def test_sync_command_exit_codes(make_repo, tmp_path): ...
```

- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_server.py -v` (async tests use `anyio`, which FastMCP already depends on; mark with `@pytest.mark.anyio`)
- [ ] **Step 3: Implement `server.py` and the CLI commands**
- [ ] **Step 4: Local smoke test** — from a throwaway script in `$CLAUDE_JOB_DIR/tmp` (no auth switch is added to the product), run `build_server(tools).run(transport="http", host="127.0.0.1", port=<port>, path="/mcp")` against `private/belay.toml`, call it with `fastmcp.Client("http://127.0.0.1:<port>/mcp")` and record RSS after 20 searches. Expected: < 400 MB.
- [ ] **Step 5: Run the full suite, expect PASS**
- [ ] **Step 6: Commit** — `git commit -m "Add MCP server with GitHub login"`

---

### Task 6: Deployment files and docs

**Files:**
- Create: `deploy/belay.service`, `deploy/nginx-belay.conf.example`, `tests/test_deploy_files.py`
- Modify: `README.md`, `belay.example.toml`

Content decisions:
- `belay.service`: `User=belay`, `WorkingDirectory=/opt/belay`, `ExecStart=/opt/belay/.venv/bin/belay serve --config /etc/belay/belay.toml`, `Environment=FASTEMBED_CACHE_PATH=/srv/belay/models`, `Nice=10`, `MemoryMax=450M`, `Restart=on-failure`, `NoNewPrivileges=yes`, `ProtectSystem=strict`, `ReadWritePaths=/srv/belay`, `PrivateTmp=yes`.
- nginx example: `server_name belay.example.com`; `location /` proxies to `127.0.0.1:8765` with `proxy_http_version 1.1`, `proxy_buffering off`, `proxy_read_timeout 300s`, `Host` and `X-Forwarded-Proto` headers; TLS lines left to certbot.
- README "Run the server" section: create a GitHub OAuth App (callback `https://<host>/auth/callback`), a fine-grained token (Contents read on the code repos, read/write on the vault; org repos may need approval), the JWT key file (`python -c "import secrets; print(secrets.token_urlsafe(48))"`), `uv sync`, `belay prefetch`, copy a laptop-built `belay.db` to `data_dir` (optional bootstrap), systemd + nginx + certbot, then add the connector in claude.ai (Settings → Connectors → Add custom connector → `https://<host>/mcp`) and in Claude Code (`claude mcp add --transport http belay --scope user https://<host>/mcp`, then `/mcp`).

- [ ] **Step 1: Write the failing test** — `tests/test_deploy_files.py`: the unit file has `MemoryMax=`, `Nice=` and no hostnames; the nginx example contains `proxy_buffering off` and only `example.com` hosts.
- [ ] **Step 2: Run, expect FAIL**
- [ ] **Step 3: Write the files and README section**
- [ ] **Step 4: Run the full suite, expect PASS** (includes `test_public_repo.py`)
- [ ] **Step 5: Commit** — `git commit -m "Add systemd unit, nginx example and server docs"`

---

### Task 7: Deploy to the owner's VPS (manual, private)

Nothing here is committed; facts go to `private/instance.md`. Every step that changes the server, DNS or GitHub is confirmed with the owner first.

- [ ] **Step 1: Owner prerequisites** — DNS record for the Belay host; GitHub OAuth App; fine-grained token (incl. org approval); allowed GitHub login.
- [ ] **Step 2: Server config** — generate `private/server.toml` from `private/belay.toml`: same names, branches and deny list; `url` from each repo's `origin` (HTTPS form) instead of `path`; `[server]` section.
- [ ] **Step 3: Install** — `belay` system user; `/opt/belay` (code copied with rsync), `/srv/belay` (data), `/etc/belay` (config, secrets mode 0600 owned by `belay`); `uv sync`; `belay prefetch`; copy the laptop `belay.db`.
- [ ] **Step 4: First sync** — `belay sync` as the `belay` user; expected: every source clones; changes since the laptop index are re-indexed; no errors.
- [ ] **Step 5: Service and proxy** — install the unit and nginx vhost, certbot, start. Check `curl -i https://<host>/mcp` returns 401 with `WWW-Authenticate: Bearer resource_metadata=...` and that the metadata's `resource` equals `https://<host>/mcp`.
- [ ] **Step 6: Connect** — add the connector in claude.ai, check it on the phone, add it in Claude Code; run one `search`, one `read_lines`, one `save_note` (then delete that test note by hand in Obsidian).
- [ ] **Step 7: Measure** — RSS of the service after a day, search p95 from the server log or 20 timed calls, swap use of the other services before and after. Targets: < 400 MB, p95 < 300 ms, no swap increase.

After two weeks of use, `belay report --since <deploy date>` against the baseline in `private/report-baseline.txt` (spec §10: exploration output per session down ≥ 50%).
