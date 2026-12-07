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
class Config:
    data_dir: Path
    model: str = "BAAI/bge-small-en-v1.5"
    k: int = 5
    response_cap_tokens: int = 1500
    deny: list[str] = field(default_factory=list)
    sources: list[SourceConfig] = field(default_factory=list)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "belay.db"


def default_config_path() -> Path:
    env = os.environ.get("BELAY_CONFIG")
    return Path(env) if env else Path("~/.config/belay/belay.toml").expanduser()


def _source(raw: dict) -> SourceConfig:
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
    return SourceConfig(
        name=name,
        collection=collection,
        branch=raw.get("branch", "main"),
        path=Path(path).expanduser() if path else None,
        url=url,
    )


def load_config(path: Path) -> Config:
    try:
        raw = tomllib.loads(Path(path).read_text())
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"{path}: {e}") from e
    sources = [_source(s) for s in raw.get("source", [])]
    seen: set[str] = set()
    for s in sources:
        if s.name in seen:
            raise ConfigError(f"duplicate source name {s.name}")
        seen.add(s.name)
    defaults = Config(data_dir=Path())
    return Config(
        data_dir=Path(raw.get("data_dir", "~/.local/share/belay")).expanduser(),
        model=raw.get("model", defaults.model),
        k=raw.get("k", defaults.k),
        response_cap_tokens=raw.get("response_cap_tokens", defaults.response_cap_tokens),
        deny=list(raw.get("deny", [])),
        sources=sources,
    )
