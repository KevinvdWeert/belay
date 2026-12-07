import pytest

from belay.filters import find_secret, is_denied, is_indexable


@pytest.mark.parametrize("p", [".env", ".env.local", "wp-config.php", "certs/site.pem", "id_rsa",
    "config/secrets.yml", "aws_credentials", "package-lock.json", "uv.lock", "app.min.js",
    "vendor/a/b.php", "web/node_modules/x/index.js", "dist/app.js", "build/out.css"])
def test_denied(p):
    assert is_denied(p)


@pytest.mark.parametrize("p", ["src/env.py", "theme/functions.php", "README.md", "src/builder.ts"])
def test_allowed(p):
    assert not is_denied(p)


def test_extra_patterns():
    assert is_denied("fixtures/big.sql", extra=["*.sql"])


def test_rejects_large_files():
    assert not is_indexable("a.py", b"x\n" * 300_000)


def test_rejects_binary():
    assert not is_indexable("a.py", b"abc\x00def")


def test_rejects_generated_long_lines():
    assert not is_indexable("bundle.js", b"var a=1;" * 40_000)


def test_accepts_normal_file():
    assert is_indexable("a.py", b"def f():\n    return 1\n")


def test_rejects_denied_path_even_if_small():
    assert not is_indexable(".env", b"A=1\n")


def test_finds_secret_line():
    assert find_secret("x = 1\nAPI_KEY = 'abcd1234efgh'\n") == 2


def test_ignores_password_without_literal():
    assert find_secret("password = os.environ['DB_PASSWORD']") is None


def test_finds_private_key():
    assert find_secret("-----BEGIN RSA PRIVATE KEY-----") == 1


def test_finds_github_token():
    assert find_secret("a\nb\nt = ghp_" + "A" * 36) == 3


@pytest.mark.parametrize("p", [".ENV", "config/Secrets.yml", "Credentials.json", "server.KEY", "Vendor/a.php",
                               "Build/x.js", "wp-config-staging.php", "secrets/db.txt", ".trash/old note.md"])
def test_denied_case_insensitive_and_segments(p):
    assert is_denied(p)


def test_markdown_long_paragraph_is_indexable():
    assert is_indexable("Areas/idea.md", ("word " * 400 + "\n").encode())


@pytest.mark.parametrize("text", [
    '{"password": "hunter2hunter2"}',
    '"api_key": "abcd1234efgh5678"',
    "'password' => 'hunter2hunter2',",
    "define('DB_PASSWORD', 'hunter2hunter2');",
    "password: hunter2hunter2",
    "DB_PASSWORD=hunter2hunter2",
    "export STRIPE_SECRET_KEY=abcdefgh12345678",
    "key = 'sk_test_" + "a" * 24 + "'",
    "xoxb-1234567890-abcdefghij",
    "AIza" + "B" * 35,
    "npm_" + "c" * 36,
])
def test_finds_more_secret_formats(text):
    assert find_secret(text) == 1


@pytest.mark.parametrize("text", [
    "password = os.environ['DB_PASSWORD']",
    "token: string;",
    "password: process.env.DB_PASSWORD,",
    "const TOKEN_TTL = 3600",
    "define('DB_PASSWORD', getenv('DB_PASSWORD'));",
])
def test_no_secret_false_positives(text):
    assert find_secret(text) is None
