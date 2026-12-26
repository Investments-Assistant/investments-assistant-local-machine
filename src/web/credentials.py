"""Shared password and cookie primitives. Setup runs before app dependencies exist."""

import hmac
import base64
import hashlib
import secrets

_SALT_BYTES = 16
_KEY_BYTES = 32


def encode_base64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def decode_base64url(value: str) -> bytes:
    decoded = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    # Revocation fingerprints the exact cookie. Reject alternate spellings
    # that decode to the same signed bytes but have a different fingerprint.
    if encode_base64url(decoded) != value:
        raise ValueError("Noncanonical base64url")
    return decoded


def hash_password(password: str) -> str:
    """Create a portable scrypt password hash for ``.env``."""
    if not isinstance(password, str) or not password:
        raise ValueError("Password is required")
    salt = secrets.token_bytes(_SALT_BYTES)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=_KEY_BYTES,
        maxmem=64 * 1024 * 1024,
    )
    return f"scrypt$v1$16384$8$1${encode_base64url(salt)}${encode_base64url(derived)}"


def verify_password(password: str, encoded: str) -> bool:
    """Verify a password hash without leaking timing information."""
    try:
        algorithm, version, n, r, p, salt_b64, digest_b64 = encoded.split("$")
        if algorithm != "scrypt" or version != "v1":
            return False
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=decode_base64url(salt_b64),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(decode_base64url(digest_b64)),
            maxmem=64 * 1024 * 1024,
        )
        return hmac.compare_digest(digest, decode_base64url(digest_b64))
    except (TypeError, ValueError, UnicodeError):
        return False
