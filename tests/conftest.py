import base64
import json
import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from passiveranker_mcp import licence

_PRIV = Ed25519PrivateKey.generate()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def make_key(plan="all-access", exp="never", priv=None) -> str:
    payload = {"v": 1, "plan": plan, "sub": "test", "iat": int(time.time()),
               "exp": None if exp == "never" else exp}
    body = "CYS1." + _b64(json.dumps(payload).encode())
    return body + "." + _b64((priv or _PRIV).sign(body.encode("ascii")))


@pytest.fixture(autouse=True)
def licence_key(monkeypatch, tmp_path):
    """Throwaway keypair; every test runs with a valid All-Access key unless it calls no_key()."""
    monkeypatch.setattr(licence, "PUBLIC_KEY", _b64(_PRIV.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)))
    monkeypatch.setattr(licence, "key_file", lambda: tmp_path / "cfg" / "licence")
    monkeypatch.setenv(licence.ENV, make_key())


@pytest.fixture
def no_key(monkeypatch):
    monkeypatch.delenv(licence.ENV, raising=False)

