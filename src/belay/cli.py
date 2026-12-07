import sys


def main(argv: list[str] | None = None) -> int:
    print("usage: belay {index,reindex,search,sources,eval,eval-draft,report} ...", file=sys.stderr)
    return 2
