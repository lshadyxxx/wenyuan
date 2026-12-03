"""Salted scrypt; plaintext credentials never become persistent account fields."""
import hashlib
import hmac
import secrets

N, R, P = 2**15, 8, 3


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    value = hashlib.scrypt(password.encode('utf-8'), salt=bytes.fromhex(salt), n=N, r=R, p=P, maxmem=64*1024*1024).hex()
    return f'scrypt${salt}${value}'


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, salt, expected = encoded.split('$')
        if scheme != 'scrypt' or len(salt) != 32 or len(expected) != 128:
            return False
        actual = hashlib.scrypt(password.encode('utf-8'), salt=bytes.fromhex(salt), n=N, r=R, p=P, maxmem=64*1024*1024).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False
