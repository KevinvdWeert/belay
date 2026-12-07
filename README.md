# Belay

Belay is a small search index over your git repos and your Markdown notes,
built for Claude. It is a map, not a workplace: Claude asks Belay where
something lives and gets back the exact file and line range, then reads or
edits the code where you normally work. Belay never edits code.

## Why it saves tokens

When Claude explores a repo with `grep`, `cat` and `find`, every line of that
output stays in the conversation and is read again on every later turn. A
Belay search returns at most five short snippets (capped at 1,500 tokens),
each with its path, line range, symbol and commit, so Claude can open only
the lines it needs.

## How it works

- Sources are read from git objects at a fixed branch, not from the working
  tree, so uncommitted changes are never indexed.
- Files are filtered (a denylist for secrets, lockfiles, vendored and built
  files; files over 500 KB; binaries; minified lines) and scanned for
  secrets. A chunk with a secret is dropped, and only its path and line are
  logged.
- Markdown is split by heading. Code is split by top-level definitions with
  tree-sitter (PHP, Python, JavaScript, TypeScript, CSS, SCSS); other files
  use 60-line windows.
- Chunks are embedded locally with FastEmbed (`BAAI/bge-small-en-v1.5`) and
  stored in one SQLite file with FTS5 and sqlite-vec. Search merges keyword
  and vector results with reciprocal rank fusion.
- Indexing is incremental: only files changed since the last indexed commit
  are read, and only chunks whose text changed are embedded again.

## Install

Belay needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/you/belay.git
cd belay
uv sync
```

The first index downloads the embedding model (about 70 MB) and the
tree-sitter grammars it needs.

## Configure

Copy `belay.example.toml` to `~/.config/belay/belay.toml` (or set
`BELAY_CONFIG` to another path) and list your sources. Each source is a
local git clone with a `collection` of `code` or `notes` and the branch to
index. Your real config is never committed: `belay.toml` and `*.db` are in
`.gitignore`.

## Use

```sh
uv run belay index                      # index every source (incremental)
uv run belay index --source api-server  # one source
uv run belay reindex                    # rebuild from scratch
uv run belay sources                    # what is indexed, at which commit
uv run belay search "where do we retry failed webhooks"
uv run belay search "handle_refund" --collection code --path "src/*.py" -k 3
```

A result looks like this:

```
[1] code · api-server · src/webhooks/retry.ts:110-145 · retryWebhook() · dev@a1b2c3d
export async function retryWebhook(...) {
```

### Check that search is good enough

Write questions you would really ask, with the files that answer them:

```yaml
- q: where do we retry failed webhooks?
  expect: [src/webhooks/retry.ts]
```

Then run `uv run belay eval questions.yaml`. It prints `recall@5` and every
miss, and exits non-zero below `--min` (default 0.8). `uv run belay
eval-draft --out draft.yaml` drafts questions from your Claude Code history:
the first prompt of each session, paired with the first files Claude edited. Skim the
draft by hand before you trust it. Keep the question file out of the indexed
sources (add it to `deny`, or keep it uncommitted), or every question finds
itself. `evals/example.yaml` holds eight questions about Belay's own code;
index this repo with `deny = ["*.md", "evals/*", "tests/*"]` to try them.

### Measure token use

`uv run belay report --since 2026-12-01` reads your Claude Code transcripts
in `~/.claude/projects` and prints context size, cache-read and output
tokens, and how many exploration calls (`grep`, `cat`, `Read`, …) were made.
Run it before and after you start using Belay. Nothing leaves your machine.

## Tell Claude to use it

Add a line like this to your `CLAUDE.md`:

```
Before exploring a repo with grep, cat or find, use belay search to find the file and lines.
```

## Run the server

`belay serve` is an MCP endpoint behind GitHub login. It polls git for new
commits and exposes `search`, `read_lines`, `save_note` and `sources`, so the
same index works in claude.ai, the Claude phone app and Claude Code. Only
logins in `allowed_users` get in; everyone else gets HTTP 401.

1. Create a GitHub OAuth App with the callback
   `https://<host>/auth/callback`. Save the client secret to a file.
2. Create a fine-grained token with Contents read on the code repos and
   Contents read/write on the vault. Org repos may need approval from an
   owner. Save it to a file.
3. Make a JWT key file. It must be long and random:

   ```sh
   python -c "import secrets; print(secrets.token_urlsafe(48))" > jwt-key
   chmod 600 jwt-key
   ```

4. On the server, install and fetch the model:

   ```sh
   uv sync
   uv run belay --config /etc/belay/belay.toml prefetch
   ```

5. Fill in the `[server]` block of the config (see `belay.example.toml`).
   Sources on the server use `url` (HTTPS) instead of `path`. They are
   cloned under `data_dir/repos/`.
6. Optional: build the index on your laptop and copy `belay.db` into
   `data_dir` so the server does not embed everything itself.
7. Run a first sync:

   ```sh
   uv run belay --config /etc/belay/belay.toml sync
   ```

8. Install the service, then nginx and TLS:

   ```sh
   sudo cp deploy/belay.service /etc/systemd/system/
   sudo systemctl enable --now belay
   sudo cp deploy/nginx-belay.conf.example /etc/nginx/sites-available/belay
   sudo ln -s /etc/nginx/sites-available/belay /etc/nginx/sites-enabled/
   sudo certbot --nginx -d belay.example.com
   ```

   Edit the host name in the nginx file first. The unit runs with
   `Nice=10` and `MemoryMax=450M`.

Add the connector in claude.ai under Settings → Connectors → Add custom
connector, with the URL `https://<host>/mcp`. It then also appears in the
phone app.

For Claude Code:

```sh
claude mcp add --transport http belay --scope user https://<host>/mcp
```

Then run `/mcp` in Claude Code and log in.

## License

MIT. See `LICENSE`.
