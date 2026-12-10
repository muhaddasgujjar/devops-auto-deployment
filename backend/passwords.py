"""Password hashing with scrypt from the standard library. Stored as scrypt$<log2 n>$<r>$<p>$<salt>$<hash> (base64url)."""
import base64
import hashlib
import hmac
import secrets

LOG2_N, R, P, LENGTH = 15, 8, 1, 32
MIN_LENGTH, MAX_LENGTH = 10, 128


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode()


def _unb64(text):
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def _derive(password, salt, log2_n, r, p):
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** log2_n, r=r, p=p, maxmem=256 * 1024 * 1024, dklen=LENGTH)


def hash_password(password):
    salt = secrets.token_bytes(16)
    return f'scrypt${LOG2_N}${R}${P}${_b64(salt)}${_b64(_derive(password, salt, LOG2_N, R, P))}'


# Checked when an account does not exist, so a wrong username takes as long as a wrong password.
_DUMMY = hash_password(secrets.token_urlsafe(16))


def verify_password(password, stored):
    """True when password matches stored. A missing hash still costs one derivation."""
    try:
        scheme, log2_n, r, p, salt, expected = (stored or _DUMMY).split('$')
        if scheme != 'scrypt' or not (10 <= int(log2_n) <= 20):
            return False
        actual = _derive(password, _unb64(salt), int(log2_n), int(r), int(p))
        return stored is not None and hmac.compare_digest(actual, _unb64(expected))
    except (ValueError, TypeError):
        return False


def password_problem(password, username=None, email=None):
    """A plain-language reason the password is not acceptable, or None."""
    if not isinstance(password, str) or len(password) < MIN_LENGTH:
        return f'Use at least {MIN_LENGTH} characters.'
    if len(password) > MAX_LENGTH:
        return f'Use at most {MAX_LENGTH} characters.'
    if not password.strip():
        return 'The password cannot be only spaces.'
    lowered = password.lower()
    names = [n.lower() for n in (username, (email or '').split('@')[0]) if n and len(n) >= 3]
    if any(n in lowered for n in names):
        return 'The password must not contain your username or email name.'
    if len(set(password)) < 4:
        return 'Use a password with more variety than a repeated character.'
    return None
