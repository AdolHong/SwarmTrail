"""Dedicated outbound device requests over server-authenticated HTTPS."""
import hmac
import secrets
import time


def mac(key, issuer, stamp, nonce, body):
    prefix = f"POST {issuer}/research-device\n{stamp}\n{nonce}\n".encode()
    return hmac.digest(key, prefix+body, "sha256").hex()


def sign(key, issuer, body):
    stamp, nonce = str(int(time.time())), secrets.token_hex(16)
    return f"Research {stamp}.{nonce}.{mac(key, issuer, stamp, nonce, body)}"
