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

1. Create the user and directories. The `belay` user writes `/srv/belay`
   and reads `/etc/belay`:

   ```sh
   sudo useradd --system --home-dir /srv/belay --shell /usr/sbin/nologin belay
   sudo mkdir -p /opt/belay /srv/belay /etc/belay
   sudo git clone https://github.com/you/belay.git /opt/belay
   sudo chown -R belay: /opt/belay /srv/belay
   sudo chown root:belay /etc/belay
   sudo chmod 750 /etc/belay
   ```

2. Create a GitHub OAuth App with the callback
   `https://<host>/auth/callback`. Save the client secret to
   `/etc/belay/oauth-secret`.
3. Create a fine-grained token with Contents read on the code repos and
   Contents read/write on the vault. Org repos may need approval from an
   owner. Save it to `/etc/belay/github-token`.
4. Make a JWT key file. It must be long and random:

   ```sh
   sudo sh -c 'umask 037; python3 -c "import secrets; print(secrets.token_urlsafe(48))" > /etc/belay/jwt-key'
   ```

   Then lock the secrets down:

   ```sh
   sudo chown root:belay /etc/belay/oauth-secret /etc/belay/github-token /etc/belay/jwt-key
   sudo chmod 640 /etc/belay/oauth-secret /etc/belay/github-token /etc/belay/jwt-key
   ```

5. Write `/etc/belay/belay.toml` from `belay.example.toml`. Set
   `data_dir = "/srv/belay"`, fill in the `[server]` block and point the
   file settings at `/etc/belay/`. Sources on the server use `url` (HTTPS)
   instead of `path`. They are cloned under `data_dir/repos/`.
6. Install and fetch the model and grammars, as the `belay` user with the
   same environment the service uses:

   ```sh
   cd /opt/belay && sudo -u belay uv sync
   sudo -u belay env HOME=/srv/belay FASTEMBED_CACHE_PATH=/srv/belay/models \
     /opt/belay/.venv/bin/belay --config /etc/belay/belay.toml prefetch
   ```

7. Optional: build the index on your laptop and copy `belay.db` into
   `/srv/belay` (owned by `belay`) so the server does not embed everything
   itself.
8. Run a first sync:

   ```sh
   sudo -u belay env HOME=/srv/belay FASTEMBED_CACHE_PATH=/srv/belay/models \
     /opt/belay/.venv/bin/belay --config /etc/belay/belay.toml sync
   ```

9. Install the service, then nginx and TLS:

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
