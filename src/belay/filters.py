import re
from fnmatch import fnmatch

DENY_NAMES = [
    ".env*", "wp-config.php", "*.pem", "*.key", "id_*", "*secret*", "*credential*",
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "composer.lock", "poetry.lock",
    "Cargo.lock", "uv.lock", "*.min.*",
]
DENY_DIRS = {"vendor", "node_modules", "dist", "build"}
MAX_BYTES = 500 * 1024
MAX_LINE = 1000
BINARY_SNIFF = 8000

SECRET_PATTERNS = [re.compile(p) for p in [
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"AKIA[0-9A-Z]{16}",
    r"gh[pousr]_[A-Za-z0-9]{36,}",
    r"github_pat_[A-Za-z0-9_]{50,}",
    r"sk-[A-Za-z0-9_-]{20,}",
    r"sk_live_[A-Za-z0-9]{20,}",
    r"(?i)(password|passwd|secret|api_?key|token)\s*[:=]\s*['\"][^'\"\s]{8,}['\"]",
]]


def is_denied(path: str, extra: list[str] = []) -> bool:
    parts = path.split("/")
    name = parts[-1]
    if any(d in DENY_DIRS for d in parts[:-1]):
        return True
    if any(fnmatch(name, p) for p in DENY_NAMES):
        return True
    return any(fnmatch(name, p) or fnmatch(path, p) for p in extra)


def is_indexable(path: str, data: bytes, extra: list[str] = []) -> bool:
    if is_denied(path, extra) or len(data) > MAX_BYTES:
        return False
    if b"\x00" in data[:BINARY_SNIFF]:
        return False
    return all(len(line) <= MAX_LINE for line in data.split(b"\n"))


def find_secret(text: str) -> int | None:
    for n, line in enumerate(text.splitlines(), 1):
        if any(p.search(line) for p in SECRET_PATTERNS):
            return n
    return None
