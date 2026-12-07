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
