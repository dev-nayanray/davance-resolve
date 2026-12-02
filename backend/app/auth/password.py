"""Password hashing using argon2-cffi (no passlib dependency).

argon2id is the recommended PHC format winner. We use the default
parameters from argon2-cffi's PasswordHasher, which are tuned for a
server-class machine. Tests can use a weaker/unchecked hasher if speed
is needed, but the default is fine for the test suite size.
"""
from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, InvalidHashError

_hasher = PasswordHasher()


def hash_password(plain: str) -> str:
    """Return an argon2id hash of the password (PHC string)."""
    return _hasher.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    """Return True if `plain` matches the argon2id `hashed`."""
    try:
        _hasher.verify(hashed, plain)
        return True
    except (VerifyMismatchError, InvalidHashError):
        return False
