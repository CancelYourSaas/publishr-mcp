"""All-Access licence keys: CYS1.<payload>.<sig>, Ed25519-signed, verified offline.

Shared with the other cancelyoursaas MCPs: key from env CANCELYOURSAAS_KEY, else the first line of
~/.config/cancelyoursaas/licence.
"""
import base64
import json
import os
import time
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

PUBLIC_KEY = "X468pJEdPjbS2uTC-z5-3oJYI4BP12x0RQ3lsAp5rJo"  # raw Ed25519, base64url; tests override
PLANS = ("all-access", "founding")
ENV = "CANCELYOURSAAS_KEY"
PRICING = "https://cancelyoursaas.com/#pricing"


def key_file() -> Path:
    return Path.home() / ".config" / "cancelyoursaas" / "licence"


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def verify(key: str | None) -> dict:
    """Return the payload of a valid key, or raise ValueError saying why not."""
    parts = (key or "").strip().split(".")
    if len(parts) != 3 or parts[0] != "CYS1":
        raise ValueError("not a CYS1 licence key")
    try:
        Ed25519PublicKey.from_public_bytes(_b64d(PUBLIC_KEY)).verify(_b64d(parts[2]), f"CYS1.{parts[1]}".encode("ascii"))
        p = json.loads(_b64d(parts[1]))
    except (InvalidSignature, ValueError, UnicodeError):
        raise ValueError("invalid licence key (bad signature)") from None
    if not isinstance(p, dict) or p.get("plan") not in PLANS:
        raise ValueError("licence key has an unknown plan")
    exp = p.get("exp")
    if exp is not None and (isinstance(exp, bool) or not isinstance(exp, (int, float)) or exp <= time.time()):
        raise ValueError("licence key has expired")
    return p


def stored_key() -> str | None:
    k = os.environ.get(ENV, "").strip()
    if k:
        return k
    try:
        lines = key_file().read_text().splitlines()
    except OSError:
        return None
    return lines[0].strip() if lines else None


def current() -> dict | None:
    try:
        return verify(stored_key())
    except ValueError:
        return None


def require(feature: str) -> None:
    """Raise ValueError unless a valid All-Access key is present."""
    if current() is None:
        raise ValueError(f"{feature} is part of All-Access. Get a key at {PRICING}, then run: "
                         "passiveranker-mcp login <key> (or set CANCELYOURSAAS_KEY).")


def login(key: str) -> dict:
    p = verify(key)
    f = key_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(key.strip() + "\n")
    f.chmod(0o600)
    return p


def status() -> str:
    k = stored_key()
    if not k:
        return f"Free plan (no licence key). All-Access: {PRICING}, then: passiveranker-mcp login <key> (or set CANCELYOURSAAS_KEY)"
    try:
        p = verify(k)
    except ValueError as e:
        return f"Licence key not active: {e}. Run: passiveranker-mcp login <key> (or set CANCELYOURSAAS_KEY)"
    exp = p.get("exp")
    when = "never expires" if exp is None else "expires " + time.strftime("%Y-%m-%d", time.gmtime(exp))
    return f"All-Access active (plan {p['plan']}, {when})."
