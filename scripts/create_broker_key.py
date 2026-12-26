#!/usr/bin/env python3
"""Generate the Fernet key used for encrypted per-user broker credentials."""

import base64
import secrets

if __name__ == "__main__":
    print("BROKER_CREDENTIALS_KEY=" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii"))
