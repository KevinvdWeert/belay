import logging
import threading

import httpx
import pytest
from fastmcp import Client
from fastmcp.server.auth.providers.github import GitHubProvider
from fastmcp.server.auth.auth import AccessToken

from belay.config import Config, ConfigError, ServerConfig
from belay.gitsync import GitAuth
from belay.index import Indexer
from belay.server import AllowlistGitHubProvider, build_server, make_auth
from belay.store import Store
from belay.tools import Tools
from conftest import FakeEmbedder
from test_tools import code_repo, code_source

SECRET = "client-secret-value"
JWT_KEY = "jwt-signing-key-value"


@pytest.fixture
def tools(make_repo, tmp_path):
    repo = code_repo(make_repo, {"src/retry.ts": "export function retryWebhook(url: string) {\n  return fetch(url);\n}\n"})
    cfg = Config(data_dir=tmp_path / "data", sources=[code_source(repo)])
    emb = FakeEmbedder()
    store = Store(cfg.db_path, dim=emb.dim, threads=True)
    indexer = Indexer(store, emb, cfg)
    indexer.index_all()
    yield Tools(cfg, store, emb, indexer, threading.Lock(), GitAuth(None, tmp_path / "auth"))
    store.close()


def server_config(tmp_path, **overrides) -> Config:
    secret = tmp_path / "secret"
    secret.write_text(f"  {SECRET}\n")
    key = tmp_path / "jwt"
    key.write_text(f"{JWT_KEY}\n")
    values = dict(base_url="https://belay.example.com", oauth_client_id="client-id",
                  oauth_client_secret_file=secret, jwt_key_file=key, allowed_users=["owner"])
    values.update(overrides)
    return Config(data_dir=tmp_path / "data", server=ServerConfig(**values))


@pytest.mark.anyio
async def test_tools_listed_with_short_descriptions(tools):
    async with Client(build_server(tools)) as client:
        listed = {t.name: t.description for t in await client.list_tools()}
    assert set(listed) == {"search", "read_lines", "save_note", "sources"}
    assert sum(len(d) for d in listed.values()) < 1000
    assert listed["sources"] == "List the indexed repositories and the vault with their branch, commit and size."


@pytest.mark.anyio
async def test_search_tool_end_to_end(tools):
    async with Client(build_server(tools)) as client:
        result = await client.call_tool("search", {"query": "retryWebhook"})
    assert "src/retry.ts" in result.content[0].text


@pytest.mark.anyio
async def test_read_lines_and_sources_tools(tools):
    async with Client(build_server(tools)) as client:
        read = await client.call_tool("read_lines", {"source": "api", "path": "src/retry.ts", "start": 1, "end": 2})
        listed = await client.call_tool("sources", {})
    assert "export function retryWebhook" in read.content[0].text
    assert "api" in listed.content[0].text


@pytest.mark.anyio
async def test_allowlist_rejects_other_users(monkeypatch):
    async def parent(self, token):
        return AccessToken(token=token, client_id="c", scopes=[], claims={"login": token})

    monkeypatch.setattr(GitHubProvider, "load_access_token", parent)
    auth = AllowlistGitHubProvider(["owner"], client_id="id", client_secret="s", base_url="https://belay.example.com")
    assert await auth.load_access_token("intruder") is None
    assert (await auth.load_access_token("Owner")).claims["login"] == "Owner"


@pytest.mark.anyio
async def test_allowlist_passes_through_parent_rejection(monkeypatch):
    async def parent(self, token):
        return None

    monkeypatch.setattr(GitHubProvider, "load_access_token", parent)
    auth = AllowlistGitHubProvider(["owner"], client_id="id", client_secret="s", base_url="https://belay.example.com")
    assert await auth.load_access_token("owner") is None


def test_make_auth_reads_secret_files(tmp_path, caplog):
    cfg = server_config(tmp_path)
    with caplog.at_level(logging.DEBUG):
        auth = make_auth(cfg)
    assert isinstance(auth, AllowlistGitHubProvider)
    assert SECRET not in repr(auth) and JWT_KEY not in repr(auth)
    assert SECRET not in caplog.text and JWT_KEY not in caplog.text
    assert (tmp_path / "data" / "oauth").is_dir()


def test_make_auth_errors(tmp_path):
    with pytest.raises(ConfigError, match="server"):
        make_auth(Config(data_dir=tmp_path))
    with pytest.raises(ConfigError, match="oauth_client_secret_file"):
        make_auth(server_config(tmp_path, oauth_client_secret_file=None))
    with pytest.raises(ConfigError, match="jwt_key_file") as e:
        make_auth(server_config(tmp_path, jwt_key_file=tmp_path / "missing"))
    assert SECRET not in str(e.value)


@pytest.mark.anyio
async def test_unauthenticated_request_gets_401_with_resource_metadata(tools, tmp_path):
    app = build_server(tools, make_auth(server_config(tmp_path))).http_app(path="/mcp")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://belay.example.com") as http:
        resp = await http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert resp.status_code == 401
        header = resp.headers["www-authenticate"]
        assert header.startswith("Bearer") and 'resource_metadata="' in header
        url = header.split('resource_metadata="')[1].split('"')[0]
        meta = await http.get(url.removeprefix("https://belay.example.com"))
    assert meta.status_code == 200
    assert meta.json()["resource"] == "https://belay.example.com/mcp"
