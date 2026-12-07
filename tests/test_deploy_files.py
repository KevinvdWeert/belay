import re
from pathlib import Path

DEPLOY = Path(__file__).parent.parent / "deploy"
HOST = re.compile(r"(?<![\w/.-])[a-z0-9-]+(?:\.[a-z0-9-]+)+\.[a-z]{2,}\b(?!/)")


def hosts(text):
    return HOST.findall(text)


def test_unit_has_limits_and_no_hostname():
    unit = (DEPLOY / "belay.service").read_text()
    assert "MemoryMax=" in unit
    assert "Nice=" in unit
    assert "Environment=HOME=/srv/belay" in unit
    assert "Environment=FASTEMBED_CACHE_PATH=/srv/belay/models" in unit
    assert "ProtectHome=read-only" in unit
    assert hosts(unit) == []


def test_nginx_example_is_public_safe():
    conf = (DEPLOY / "nginx-belay.conf.example").read_text()
    assert "proxy_buffering off" in conf
    assert "X-Forwarded-For" in conf and "X-Real-IP" in conf
    found = hosts(conf)
    assert found
    assert all(h.endswith("example.com") for h in found)
