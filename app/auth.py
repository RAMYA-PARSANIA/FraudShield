"""Accounts for the analyst console.

Passwords are hashed with scrypt and a per-user salt. A session is a random
token kept in the store, so every pod recognises it and signing out ends it.
"""

import hashlib
import hmac
import re
import secrets

SESSION_COOKIE = "fs_session"
SESSION_TTL = 8 * 3600
MAX_FAILED_LOGINS = 5
LOCKOUT_SECONDS = 5 * 60
USERNAME_PATTERN = re.compile(r"^[a-z0-9_.-]{3,32}$")
MIN_PASSWORD = 8

_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}


def hash_password(password):
    """Hash a new password as "scrypt$<salt hex>$<digest hex>".

    The salt travels with the digest, so verifying needs nothing but the
    stored string, and two users with the same password get different hashes.
    """
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password, stored):
    try:
        _, salt, expected = stored.split("$")
    except (AttributeError, ValueError):
        return False
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **_SCRYPT)
    # compare_digest takes the same time however many characters match,
    # so response times don't leak how close a guess was
    return hmac.compare_digest(digest.hex(), expected)


# checked against when the username does not exist, so a wrong username
# takes as long to reject as a wrong password
DUMMY_HASH = hash_password(secrets.token_hex(8))


def new_session_token():
    return secrets.token_urlsafe(32)


def password_problem(password):
    if len(password) < MIN_PASSWORD:
        return f"Password must be at least {MIN_PASSWORD} characters."
    if len(password) > 128:
        return "Password is too long."
    return None
