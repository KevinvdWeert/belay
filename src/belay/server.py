import threading
from urllib.parse import urlparse

from fastmcp import FastMCP
from fastmcp.server.auth.auth import AccessToken
from fastmcp.server.auth.providers.github import GitHubProvider
from key_value.aio.stores.filetree import FileTreeStore
from key_value.aio.wrappers.encryption import FernetEncryptionWrapper

from belay.config import Config, ConfigError
from belay.embed import make_embedder
from belay.gitsync import GitAuth, Syncer
from belay.index import Indexer
from belay.store import Store
from belay.tools import Tools

REDIRECT_URIS = [
    "https://claude.ai/api/mcp/auth_callback",
    "http://localhost:*/callback",
    "http://127.0.0.1:*/callback",
]


class AllowlistGitHubProvider(GitHubProvider):
    def __init__(self, allowed_users: list[str], **kwargs):
        super().__init__(**kwargs)
        self._allowed_users = {u.lower() for u in allowed_users}

    async def load_access_token(self, token: str) -> AccessToken | None:
        access = await super().load_access_token(token)
        if access is None:
            return None
        login = str(access.claims.get("login", "")).lower()
        return access if login in self._allowed_users else None


def _read_secret(path, key: str) -> str:
    if not path:
        raise ConfigError(f"[server] needs {key}")
    try:
        value = path.read_text().strip()
    except OSError as e:
        raise ConfigError(f"cannot read {key} {path}: {e.strerror}") from None
    if not value:
        raise ConfigError(f"{key} {path} is empty")
    return value


def make_auth(cfg: Config) -> AllowlistGitHubProvider:
    server = cfg.server
    if server is None:
        raise ConfigError("belay serve needs a [server] section")
    if not server.oauth_client_id:
        raise ConfigError("[server] needs oauth_client_id")
    secret = _read_secret(server.oauth_client_secret_file, "oauth_client_secret_file")
    jwt_key = _read_secret(server.jwt_key_file, "jwt_key_file")
    storage = FernetEncryptionWrapper(FileTreeStore(data_directory=cfg.data_dir / "oauth"),
                                      source_material=jwt_key, salt="belay")
    return AllowlistGitHubProvider(
        server.allowed_users,
        client_id=server.oauth_client_id,
        client_secret=secret,
        base_url=server.base_url,
        allowed_client_redirect_uris=REDIRECT_URIS,
        client_storage=storage,
        jwt_signing_key=jwt_key,
    )


def build_server(tools: Tools, auth=None) -> FastMCP:
    mcp = FastMCP("belay", auth=auth)

    def search(query: str, collection: str | None = None, source: str | None = None,
               path: str | None = None, k: int = 5) -> str:
        return tools.search(query, collection, source, path, k)

    def read_lines(source: str, path: str, start: int, end: int) -> str:
        return tools.read_lines(source, path, start, end)

    def save_note(title: str, body: str, tags: list[str] | None = None, links: list[str] | None = None) -> str:
        return tools.save_note(title, body, tags, links)

    def sources() -> str:
        return tools.sources()

    mcp.tool(search, description="Find code or notes by meaning or identifier. Returns a few snippets with "
             "source, path, line range and commit; call this before grep or opening files.")
    mcp.tool(read_lines, description="Read up to 200 lines of an indexed file, e.g. to see past a trimmed "
             "search hit.")
    mcp.tool(save_note, description="Save a new note (a decision, postmortem or summary) to the vault's "
             "Claude/ folder. Never edits existing notes.")
    mcp.tool(sources, description="List the indexed repositories and the vault with their branch, commit and size.")
    return mcp


def serve(cfg: Config) -> None:
    server = cfg.server
    if server is None:
        raise ConfigError("belay serve needs a [server] section")
    auth = make_auth(cfg)
    embedder = make_embedder(cfg)
    writer = Store(cfg.db_path, dim=embedder.dim, threads=True)
    reader = Store(cfg.db_path, threads=True)
    lock = threading.Lock()
    git_auth = GitAuth(server.github_token_file, cfg.data_dir)
    indexer = Indexer(writer, embedder, cfg)
    stop = threading.Event()
    threading.Thread(target=Syncer(cfg, indexer, lock, git_auth).run_forever, args=(stop,), daemon=True).start()
    tools = Tools(cfg, reader, embedder, indexer, lock, git_auth)
    hosts = [urlparse(server.base_url).hostname or "", "127.0.0.1"]
    try:
        build_server(tools, auth).run(transport="http", host=server.host, port=server.port, path="/mcp",
                                      allowed_hosts=[h for h in hosts if h])
    finally:
        stop.set()
        writer.close()
        reader.close()
