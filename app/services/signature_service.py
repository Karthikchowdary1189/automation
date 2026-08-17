"""
signature_service.py — HMAC-SHA256 webhook signature verification (Part B).

The PseudoGram mock API signs each webhook payload with:
    HMAC-SHA256(secret=API_KEY, message=raw_body)

and sends the hex digest in header:
    X-PseudoGram-Signature: sha256=<hex>

We use hmac.compare_digest() for constant-time comparison to prevent
timing attacks that could let an attacker guess the signature byte by byte.
"""
import hashlib
import hmac

from app.config import settings


def verify_signature(raw_body: bytes, signature_header: str) -> bool:
    """
    Return True if the signature header is valid, False otherwise.

    Args:
        raw_body: The raw request body bytes (must be original bytes, not
                  re-serialised, because JSON field order could change).
        signature_header: Value of X-PseudoGram-Signature header,
                          expected format "sha256=<hexdigest>".
    """
    if not signature_header or not signature_header.startswith("sha256="):
        return False

    expected_hex = signature_header[len("sha256="):]

    # Compute our own HMAC using the API key as the secret
    secret = settings.pseudogram_api_key.encode()
    computed = hmac.new(secret, raw_body, hashlib.sha256).hexdigest()

    # Constant-time comparison — prevents timing oracle
    return hmac.compare_digest(computed, expected_hex)
