# Belay — design

Date: 2026-12-07 · Status: approved

Belay is open source. This document describes the software in general
terms. The facts about the author's own instance (server, domain,
repositories, measurements) are kept in `private/instance.md`, which is
gitignored and never published.

## 1. Intent

People on Claude Pro/Max plans hit their usage limits largely because of
context tokens, not output. A typical Claude Code session spends many turns
exploring with `grep`, `cat`, `find` and `Read`. That output is paid for once
when it arrives and again on every later turn, because the whole history is
re-read. Cutting exploration cuts both. (The author measured this on their own
sessions: exploration output was a large share of context, and the history
re-read dwarfed output tokens about 200 to 1.)

Belay is a small self-hosted server that:

1. holds a search index over your code repositories and your Obsidian vault
   (your "second brain"), and
2. lets Claude look things up there through an MCP connector, getting back a
   few exact line ranges, so it doesn't dig through files with `grep`/`cat`.

Because it is a remote MCP server, the same memory works from the Claude
phone app, claude.ai in a browser, and Claude Code on a laptop. You own the
data and the server.

Belay is a **map**, not a workplace. Coding still happens wherever you run
Claude Code: Claude asks Belay where to look, then opens and edits the local
file. Belay never edits code. From the phone, you ask questions and save
notes; you don't code.

## 2. Goals

- G1. Claude can answer "where/how does X work" about your code and notes
  with one `search` call returning ≤ ~1,500 tokens.
- G2. Works from the Claude phone app, claude.ai, and Claude Code, through
  one custom connector.
- G3. The index stays current without manual steps: new commits on GitHub
  are re-indexed within minutes; a saved note is indexed immediately.
- G4. Claude can save a decision or postmortem as a new note in the vault.
- G5. Success is measurable: a retrieval eval and a token report (§9).
- G6. Someone else can clone the repo and run their own instance by
  following the README and editing one config file.

## 3. Non-goals (v1)

- No chat UI, no desktop GUI, no own agent loop. Anthropic's apps are the
  front end.
- No editing code through Belay, and no coding from the phone.
- No automatic injection of snippets into every prompt. Claude calls
  `search` when it needs to; injecting on every message wastes tokens on
  messages that don't need context. Can be revisited after the eval.
- No multi-user or hosted service. Each person runs their own instance for
  themselves.
- No wikilink graph expansion in search (v2 candidate).
- No indexing of uncommitted laptop changes (§6.4 explains the consequence).
- No editing notes from the phone (v1).

## 4. Anti-goals (failure even if it "works")

- Code or notes reachable from the internet without login.
- Secrets (`.env`, `wp-config.php`, keys, tokens) indexed or returned to
  Claude.
- Search returns plausible-but-wrong snippets often enough that Claude
  trusts them and edits the wrong thing. The eval (§9) guards this.
- Belay writes anywhere in the vault outside its own folder, or edits the
  owner's notes.
- Tool descriptions and responses so verbose that Belay itself becomes
  context bloat.
- A system its owner can't understand or repair: no Docker requirement, no
  extra database servers.
- Personal data in the public repo: no hostnames, IPs, domains, repo names,
  tokens, eval questions or measurements from anyone's instance.

## 5. Approaches considered

| | Approach | Trade-off | Verdict |
|---|---|---|---|
| 1 | **One Python service**: MCP server + SQLite (FTS5 + sqlite-vec) + FastEmbed, behind an existing reverse proxy | Lightest, one DB file, full control over chunking; chunking/search/sync are our own code (~800–1,200 lines) | **Chosen** |
| 2 | Existing parts: Qdrant + off-the-shelf MCP server + embedding service in Docker | Less code at first; 3 containers, more RAM, generic chunking that splits functions, usually vector-only search | Rejected |
| 3 | Postgres + pgvector + Postgres full-text | Solid; only worth it if Postgres already runs on the server | Rejected |

**SQLite vs Qdrant**: a personal set of repos is typically 1–2M lines,
about 40–100k chunks. sqlite-vec brute-force search handles that in tens of
milliseconds, and FTS5 gives real BM25 keyword search, which matters for
exact identifiers (`handle_refund`, `wp_enqueue_script`). Qdrant adds a
service and RAM for scale 10–20× beyond that, and does keyword search only
through sparse vectors. Decision: SQLite, with all storage code in
`store.py`, so moving to Qdrant later touches one file.

## 6. Design

### 6.1 Components

```
Internet ──HTTPS──> reverse proxy (nginx example shipped; any works)
                      └─> belay (Python, systemd, 127.0.0.1:<port>)
                            ├─ MCP server, streamable HTTP, OAuth
                            ├─ store.py   SQLite: chunks, FTS5, sqlite-vec
                            ├─ embed.py   FastEmbed ONNX on CPU
                            ├─ chunk.py   Markdown + code chunkers
                            ├─ index.py   (re)index files, dedupe by hash
                            └─ sync.py    poll GitHub, fetch -> reindex
<data_dir>/repos/<name>/        clone of each source, indexed branch checked out
<data_dir>/belay.db             the index (one file)
<config>/belay.toml             config (never committed)
```

### 6.2 Data model (SQLite)

`chunks`: `id`, `collection` (`code` | `notes`), `source` (source name),
`branch`, `path`, `start_line`, `end_line`, `symbol` (function/class or
heading), `lang`, `text`, `sha256`, `commit`, `author` (`owner` | `claude`,
notes only), `tags`, `indexed_at`, `model`.

`chunks_fts`: FTS5 over `text`, `symbol`, `path`, external content
`chunks`. Tokenizer must keep identifiers searchable (`unicode61` with
`tokenchars '_'`; builder may tune).

`chunks_vec`: sqlite-vec `vec0` table, 384-dim float, rowid = chunk id.

Re-indexing a file: chunk it, hash each chunk, keep rows whose hash still
exists, delete rows that disappeared, embed only new hashes. A deleted or
renamed file deletes its rows.

### 6.3 Chunking

- **Markdown** (vault): split on headings `#`–`###`. Keep YAML frontmatter
  as metadata (`tags`, `type`, `project`) and prefix each chunk's text with
  its note title and heading path, so a chunk makes sense alone. Wikilinks
  are stored in metadata for later use, not expanded.
- **Code**: tree-sitter (via `tree-sitter-language-pack`) for PHP, JS/TS,
  Python, CSS/SCSS; one chunk per top-level function/class/method. A chunk
  over 120 lines is split into 60-line windows with 10 lines overlap. Files
  with no parser: 60-line windows with 10 lines overlap. Each chunk's text is
  prefixed with `path` and `symbol`.
- **What gets indexed**: only `git ls-files` of the configured branch, so
  `.gitignore` is respected. Then a denylist: `.env*`, `wp-config.php`,
  `*.pem`, `*.key`, `id_*`, `*secret*`, `*credential*`, lockfiles,
  `*.min.*`, `vendor/`, `node_modules/`, `dist/`, `build/`, files over
  500 KB, binary files. Config can add patterns.
- **Secret scan**: each chunk is checked against a small set of patterns
  (private key headers, AWS/GitHub/OpenAI/Stripe key formats, assignments
  like `password = "…"` with a literal). A match drops the chunk and logs
  path and line (never the value).

### 6.4 Keeping the index current

Code and notes use one mechanism: the server pulls from GitHub. Repos often
have other committers and PRs merged on GitHub; a push-from-laptop design
would miss those.

- Each source (repo or vault) is a clone under `<data_dir>/repos/`, with
  one configured branch checked out. Access uses one fine-grained GitHub
  token with read-only contents permission on the chosen repos; the vault
  repo also needs write, for `save_note`. Org repos may need the org to
  approve the token.
- **Polling, no webhooks**: every 5 minutes (configurable) Belay runs
  `git ls-remote` per source, which is cheap. Only for sources whose branch
  head changed does it `git fetch`, fast-forward, and re-index the files in
  `git diff --name-only old new`. Force pushes: diff against the new tree.
  No public endpoint, no per-repo setup on GitHub; the index can be up to
  one interval behind. Webhooks can be added later.
- **Branch**: one branch per source, set in config (often the active
  development branch, not `main`). Changing it re-indexes that source.
  Indexing several branches would return near-duplicate hits.
- Uncommitted or unpushed laptop changes are not in the index. Every
  search result shows `branch` and `commit`, and Claude Code should read the
  local file at the given lines before editing.
- **Notes**: the vault is a private GitHub repo synced by Obsidian Git. It
  is just another source, picked up by the same polling after Obsidian
  Git's auto-push.
- **Full rebuild**: `belay reindex [--source NAME]` for branch and model
  changes.
- **Bootstrap on a faster machine**: on a small server, embedding ~100k
  chunks takes long and competes with other services. `belay index` can run
  on a laptop with the same config and model; the resulting `belay.db` is
  copied to the server, which then only embeds deltas.

### 6.5 Search

1. FTS5 BM25: top 50 for the query.
2. Vector: embed the query (bge-small query prefix), top 50 by cosine.
3. Merge with Reciprocal Rank Fusion (k = 60), apply filters
   (`collection`, `source`, `path` glob, `lang`), take top `k` (default 5).
4. Return compact text, not JSON, one block per hit:

```
[1] code · api-server · src/webhooks/retry.ts:110-145 · retryWebhook() · dev@a1b2c3d
<lines>
```

Hard cap on the whole response: 1,500 tokens (estimated as chars/4). Longer
hits are trimmed and the trim is marked so Claude can call `read_lines`.

### 6.6 MCP tools

Descriptions are one or two sentences each; they load into every session.

| Tool | Does |
|---|---|
| `search(query, collection?, source?, path?, k=5)` | Hybrid search, as §6.5 |
| `read_lines(source, path, start, end)` | Returns up to 200 lines from the server's copy; denylist applies |
| `save_note(title, body, tags?, links?)` | Writes `Claude/<YYYY-MM-DD>-<slug>.md` in the vault clone with frontmatter (`type`, `date`, `tags`, `author: claude`); never overwrites; indexes it right away; commits and pushes it; Obsidian Git pulls it to the laptop |
| `sources()` | Lists sources, file and chunk counts, last indexed commit/time |

### 6.7 Login

claude.ai and the phone app connect to custom connectors with OAuth. Use
FastMCP's built-in OAuth proxy with GitHub as the identity provider, and
allow only the GitHub accounts listed in config. Each operator registers
their own GitHub OAuth app. No hand-written auth. Claude Code connects to the
same URL with the same login. The builder must verify the current claude.ai
custom-connector requirements (OAuth flow, dynamic client registration)
against the FastMCP version used before building on it.

### 6.8 Client side

- Add the connector in claude.ai (it then appears in the phone app) and in
  Claude Code (`claude mcp add --transport http belay https://…`).
- Suggested `CLAUDE.md` line, documented in the README: use `belay`
  `search` before exploring a repo with grep/cat.
- `belay report`, run on the laptop, reads `~/.claude/projects/*/*.jsonl`
  and prints, for a date range: context before first message, peak context,
  cache-read and output tokens, and exploration calls with their output
  size. Used for before/after comparison. Output stays local.

### 6.9 Config (`belay.toml`)

Sources (name, GitHub URL, branch, collection), poll interval, data dir,
GitHub token path, OAuth client settings, allowed GitHub users, denylist
additions, embedding model, `k`, response cap, listen address. The repo
ships `belay.example.toml` with placeholder values only.

### 6.10 Vault assumptions

Notes are Markdown, English (the default model is English-only), may have
YAML frontmatter; the vault is a private GitHub repo synced by Obsidian Git;
Belay owns a top-level `Claude/` folder and touches nothing else.

## 7. Constraints

- Must run well on a small, shared VPS: **≤ 400 MB resident** including
  the embedding model, embedding at low CPU priority (`nice`), no effect on
  other services' memory.
- Python 3.11+ (Debian 12's system Python), venv or `uv`. systemd unit and
  nginx example config shipped. No Docker requirement.
- Embedding model: `BAAI/bge-small-en-v1.5` (384-dim, English), config
  switchable. Model name is stored per row; changing it means a full
  reindex.
- Single user per instance.

## 8. Public repo

- License: MIT *(builder's call)*.
- Committed: code, tests, README with setup guide, `belay.example.toml`,
  systemd unit and nginx example, the eval runner with a small example
  question set against a public sample repo.
- Gitignored: `belay.toml`, `*.db`, `private/` (instance notes, real eval
  questions, report output), tokens.
- Before the first public push, a check that no committed file contains a
  hostname, IP, domain, token, or email from the author's instance.

## 9. Phases

1. **Local core**: store, chunkers, indexer, search, CLI (`belay index`,
   `belay search`), eval runner. Runs on the laptop against real repos.
2. **Eval gate**: build the private question set, run it, tune
   chunking/RRF until the targets in §10 are met for code. Do not deploy
   before this.
3. **Server**: MCP tools, OAuth, reverse proxy, systemd, polling sync.
4. **Connect + measure**: add the connector everywhere, use it for two
   weeks, run `belay report`.

## 10. Success measures

- Retrieval eval: 25+ questions about the owner's code, each with the
  file(s) that answer it. Target recall@5 ≥ 80%. For the author's instance,
  questions are drafted from real past prompts in `~/.claude/history.jsonl`
  and session transcripts, with the files Claude ended up reading or
  editing as expected answers; the owner reviews the list before it gates
  anything. They live in `private/`. Notes questions are added once the
  vault has real content and don't gate the first deploy.
- Search p95 latency on the target server < 300 ms.
- Resident memory < 400 MB; no measurable increase in swap use of other
  services.
- After two weeks of use: median exploration output per session down ≥ 50%
  against the owner's baseline from `belay report`.

## 11. Left to the builder

Library versions, module layout beyond §6.1, test framework, FTS5
tokenizer tuning, reverse-proxy and certificate details, the local port,
exact secret-scan patterns, systemd details, batch sizes, logging format,
the public sample repo for the example eval.
