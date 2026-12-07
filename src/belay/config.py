import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

COLLECTIONS = ("code", "notes")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class SourceConfig:
    name: str
    collection: Literal["code", "notes"]
    branch: str
    path: Path | None
    url: str | None


@dataclass(frozen=True)
class ServerConfig:
    base_url: str
    host: str = "127.0.0.1"
    port: int = 8765
    poll_interval: int = 300
    github_token_file: Path | None = None
    oauth_client_id: str = ""
    oauth_client_secret_file: Path | None = None
    jwt_key_file: Path | None = None
    allowed_users: list[str] = field(default_factory=list)
    notes_source: str | None = None
    git_author: str = "Belay <belay@localhost>"


@dataclass(frozen=True)
class Config:
    data_dir: Path
    model: str = "BAAI/bge-small-en-v1.5"
    k: int = 5
    response_cap_tokens: int = 1500
    deny: list[str] = field(default_factory=list)
    sources: list[SourceConfig] = field(default_factory=list)
    server: ServerConfig | None = None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "belay.db"


def default_config_path() -> Path:
    env = os.environ.get("BELAY_CONFIG")
    return Path(env) if env else Path("~/.config/belay/belay.toml").expanduser()


def _source(raw: dict, data_dir: Path) -> SourceConfig:
    name = raw.get("name")
    if not name:
        raise ConfigError("every [[source]] needs a name")
    collection = raw.get("collection")
    if collection not in COLLECTIONS:
        raise ConfigError(f"source {name}: unknown collection {collection!r}, use code or notes")
    path = raw.get("path")
    url = raw.get("url")
    if not path and not url:
        raise ConfigError(f"source {name}: set path or url")
    if path:
        resolved = Path(path).expanduser()
    else:
        resolved = data_dir / "repos" / f"{name}.git"
    return SourceConfig(
        name=name,
        collection=collection,
        branch=raw.get("branch", "main"),
        path=resolved,
        url=url,
    )


SERVER_PATH_KEYS = ("github_token_file", "oauth_client_secret_file", "jwt_key_file")


def _server(raw: dict) -> ServerConfig:
    for key in ("base_url", "allowed_users"):
        if not raw.get(key):
            raise ConfigError(f"[server] needs {key}")
    users = raw["allowed_users"]
    if not isinstance(users, list) or not all(isinstance(u, str) for u in users):
        raise ConfigError("[server] allowed_users must be a list of strings")
    for key in ("port", "poll_interval"):
        if key in raw and (not isinstance(raw[key], int) or isinstance(raw[key], bool)):
            raise ConfigError(f"[server] {key} must be an integer")
    values = dict(raw)
    for key in SERVER_PATH_KEYS:
        if values.get(key):
            values[key] = Path(values[key]).expanduser()
    try:
        return ServerConfig(**values)
    except TypeError as e:
        raise ConfigError(f"[server]: {e}") from e


def notes_source_of(cfg: Config) -> SourceConfig:
    notes = [s for s in cfg.sources if s.collection == "notes"]
    chosen = cfg.server.notes_source if cfg.server else None
    if chosen:
        for s in notes:
            if s.name == chosen:
                return s
        raise ConfigError(f"notes_source {chosen!r} is not a notes source")
    if not notes:
        raise ConfigError("no notes source configured")
    if len(notes) > 1:
        raise ConfigError("several notes sources: set notes_source under [server]")
    return notes[0]


def load_config(path: Path) -> Config:
    try:
        raw = tomllib.loads(Path(path).read_text())
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"{path}: {e}") from e
    data_dir = Path(raw.get("data_dir", "~/.local/share/belay")).expanduser()
    sources = [_source(s, data_dir) for s in raw.get("source", [])]
    seen: set[str] = set()
    for s in sources:
        if s.name in seen:
            raise ConfigError(f"duplicate source name {s.name}")
        seen.add(s.name)
    defaults = Config(data_dir=Path())
    return Config(
        data_dir=data_dir,
        model=raw.get("model", defaults.model),
        k=raw.get("k", defaults.k),
        response_cap_tokens=raw.get("response_cap_tokens", defaults.response_cap_tokens),
        deny=list(raw.get("deny", [])),
        sources=sources,
        server=_server(raw["server"]) if "server" in raw else None,
    )
