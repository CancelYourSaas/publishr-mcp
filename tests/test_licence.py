import time

import pytest
from conftest import make_key
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from passiveranker_mcp import licence, server

MSG = "is part of All-Access. Get a key at https://cancelyoursaas.com/#pricing, then run: passiveranker-mcp login <key> (or set CANCELYOURSAAS_KEY)."


def test_valid_plans_and_no_expiry():
    assert licence.verify(make_key())["plan"] == "all-access"
    assert licence.verify(make_key("founding"))["plan"] == "founding"
    assert licence.verify(make_key(exp=int(time.time()) + 100))["exp"]


def test_expired_forged_wrongplan_garbage_refused():
    for k in (make_key(exp=int(time.time()) - 5), make_key(priv=Ed25519PrivateKey.generate()),
              make_key("pro"), "nope", "CYS1.a.b", "", None):
        with pytest.raises(ValueError):
            licence.verify(k)


def test_require_refuses_without_key(no_key):
    assert licence.current() is None
    with pytest.raises(ValueError, match="x " + MSG.replace("(", r"\(").replace(")", r"\)").replace(".", r"\.")):
        licence.require("x")
    assert licence.status().startswith("Free plan")


@pytest.mark.parametrize("bad", [lambda: make_key(exp=int(time.time()) - 5),
                                 lambda: make_key(priv=Ed25519PrivateKey.generate())])
def test_require_refuses_bad_env_key(monkeypatch, bad):
    monkeypatch.setenv(licence.ENV, bad())
    with pytest.raises(ValueError, match="All-Access"):
        licence.require("x")


def test_valid_key_passes():
    licence.require("x")


def test_file_source_and_login(no_key):
    k = make_key()
    licence.login(k)
    assert oct(licence.key_file().stat().st_mode & 0o777) == "0o600" and licence.current()
    assert k not in licence.status()
    with pytest.raises(ValueError):
        licence.login("CYS1.bad.bad")


def test_main_login_and_licence(no_key, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["passiveranker-mcp", "licence"])
    server.main()
    assert "Free plan" in capsys.readouterr().out
    k = make_key()
    monkeypatch.setattr("sys.argv", ["passiveranker-mcp", "login", k])
    server.main()
    out = capsys.readouterr().out
    assert "All-Access active" in out and k not in out
    monkeypatch.setattr("sys.argv", ["passiveranker-mcp", "login", "junk"])
    with pytest.raises(SystemExit):
        server.main()


def test_every_tool_is_gated(no_key):
    import asyncio
    for t in asyncio.run(server.mcp.list_tools()):
        args = {k: "x" for k in t.inputSchema.get("required", [])}
        with pytest.raises(Exception, match=t.name + " is part of All-Access"):
            asyncio.run(server.mcp.call_tool(t.name, args))
