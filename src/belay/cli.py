import argparse
import sys
import threading
from datetime import date
from pathlib import Path

from tree_sitter_language_pack import get_language

from belay.chunking.code import LANGUAGES
from belay.config import Config, ConfigError, default_config_path, load_config
from belay.embed import make_embedder
from belay.evals import draft_eval, load_eval, run_eval, save_eval
from belay.gitsync import GitAuth, Syncer
from belay.index import Indexer
from belay.report import build_report
from belay.search import format_hits, search
from belay.store import SourceStats, Store, StoreError
from belay.transcripts import iter_sessions


def _open(cfg: Config):
    embedder = make_embedder(cfg)
    return Store(cfg.db_path, dim=embedder.dim), embedder


def cmd_index(cfg: Config, args: argparse.Namespace, full: bool) -> int:
    store, embedder = _open(cfg)
    try:
        results = Indexer(store, embedder, cfg).index_all(args.source, full=full)
    finally:
        store.close()
    print_results(results)
    return 1 if any(r.error for r in results) else 0


def print_results(results) -> None:
    for r in results:
        if r.error:
            print(f"{r.source}: ERROR {r.error}")
        else:
            print(f"{r.source}: {r.files} files, +{r.added} −{r.removed} chunks, {r.secrets_skipped} secrets skipped")


def cmd_sync(cfg: Config, args: argparse.Namespace) -> int:
    store, embedder = _open(cfg)
    try:
        auth = GitAuth(cfg.server.github_token_file if cfg.server else None, cfg.data_dir)
        syncer = Syncer(cfg, Indexer(store, embedder, cfg), threading.Lock(), auth)
        results = syncer.poll_once()
    finally:
        store.close()
    print_results(results)
    return 1 if any(r.error for r in results) else 0


def cmd_prefetch(cfg: Config, args: argparse.Namespace) -> int:
    make_embedder(cfg).embed_query("belay")
    langs = sorted(set(LANGUAGES.values()))
    for lang in langs:
        get_language(lang)
    print(f"prefetched {cfg.model} and {len(langs)} grammars")
    return 0


def cmd_serve(cfg: Config, args: argparse.Namespace) -> int:
    from belay.server import serve

    serve(cfg)
    return 0


def cmd_search(cfg: Config, args: argparse.Namespace) -> int:
    store, embedder = _open(cfg)
    try:
        hits = search(store, embedder, args.query, k=args.k or cfg.k, collection=args.collection,
                      source=args.source, path=args.path, lang=args.lang)
    finally:
        store.close()
    print(format_hits(hits, cfg.response_cap_tokens))
    return 0


def format_sources(stats: list[SourceStats]) -> str:
    rows = [("source", "collection", "files", "chunks", "branch", "commit", "indexed")]
    rows += [(s.name, s.collection, str(s.files), str(s.chunks), s.branch, s.commit[:7], s.indexed_at) for s in stats]
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(v.ljust(w) for v, w in zip(r, widths)).rstrip() for r in rows)


def cmd_sources(cfg: Config, args: argparse.Namespace) -> int:
    if not cfg.db_path.exists():
        print("No index yet: run belay index")
        return 0
    store = Store(cfg.db_path)
    try:
        stats = store.stats()
    finally:
        store.close()
    print(format_sources(stats))
    return 0


def cmd_eval(cfg: Config, args: argparse.Namespace) -> int:
    items = load_eval(args.file)
    store, embedder = _open(cfg)
    try:
        res = run_eval(store, embedder, items, k=args.k)
    finally:
        store.close()
    print(f"recall@{args.k}: {res.recall:.2f} ({res.total - len(res.misses)}/{res.total})")
    for item, got in res.misses:
        print(f"miss: {item.q}\n  expected: {', '.join(item.expect)}\n  got: {', '.join(got) or '-'}")
    return 0 if res.recall >= args.min else 1


def cmd_eval_draft(cfg: Config, args: argparse.Namespace) -> int:
    items = draft_eval(iter_sessions(), cfg, limit=args.limit)
    save_eval(args.out, items)
    print(f"wrote {len(items)} questions to {args.out}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    rows = build_report(iter_sessions(since=args.since, until=args.until))
    width = max(len(r.label) for r in rows)
    for r in rows:
        print(f"{r.label.ljust(width)}  {r.value}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="belay")
    p.add_argument("--config", type=Path, default=None, help="path to belay.toml")
    sub = p.add_subparsers(dest="command")
    for name in ("index", "reindex"):
        s = sub.add_parser(name)
        s.add_argument("--source", action="append", help="only this source (repeatable)")
        if name == "index":
            s.add_argument("--full", action="store_true", help="rebuild from scratch")
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("--collection", choices=["code", "notes"])
    s.add_argument("--source")
    s.add_argument("--path", help="glob on the file path")
    s.add_argument("--lang")
    s.add_argument("-k", type=int)
    sub.add_parser("sources")
    sub.add_parser("serve")
    sub.add_parser("sync")
    sub.add_parser("prefetch")
    s = sub.add_parser("eval")
    s.add_argument("file", type=Path)
    s.add_argument("--min", type=float, default=0.8)
    s.add_argument("-k", type=int, default=5)
    s = sub.add_parser("eval-draft")
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("--limit", type=int, default=40)
    s = sub.add_parser("report")
    s.add_argument("--since", type=date.fromisoformat)
    s.add_argument("--until", type=date.fromisoformat)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_usage(sys.stderr)
        return 2
    if args.command == "report":
        return cmd_report(args)
    path = args.config or default_config_path()
    try:
        cfg = load_config(path)
    except ConfigError as e:
        print(f"belay: cannot load config {path}: {e}", file=sys.stderr)
        return 2
    try:
        return run(cfg, args)
    except (StoreError, ConfigError) as e:
        print(f"belay: {e}", file=sys.stderr)
        return 2


def run(cfg: Config, args: argparse.Namespace) -> int:
    if args.command == "index":
        return cmd_index(cfg, args, args.full)
    if args.command == "reindex":
        return cmd_index(cfg, args, True)
    if args.command == "search":
        return cmd_search(cfg, args)
    if args.command == "serve":
        return cmd_serve(cfg, args)
    if args.command == "sync":
        return cmd_sync(cfg, args)
    if args.command == "prefetch":
        return cmd_prefetch(cfg, args)
    if args.command == "eval":
        return cmd_eval(cfg, args)
    if args.command == "eval-draft":
        return cmd_eval_draft(cfg, args)
    return cmd_sources(cfg, args)
