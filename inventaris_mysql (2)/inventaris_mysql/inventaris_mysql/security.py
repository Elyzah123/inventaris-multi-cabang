"""Keamanan: hash password (autentikasi) dan token login yang berlaku di semua node."""
import hashlib
import hmac
import secrets

from itsdangerous import BadSignature, URLSafeTimedSerializer

from config import SECRET_KEY, TOKEN_MAX_AGE

_serializer = URLSafeTimedSerializer(SECRET_KEY, salt="token-user")
_ITERASI = 200_000


def hash_password(password, salt=None):
    """PBKDF2-SHA256 dengan salt. Format simpan: salt$hash."""
    salt = salt or secrets.token_hex(8)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), _ITERASI).hex()
    return f"{salt}${h}"


def verify_password(password, tersimpan):
    try:
        salt, _ = tersimpan.split("$", 1)
    except ValueError:
        return False
    return hmac.compare_digest(hash_password(password, salt), tersimpan)


def make_token(user):
    """Token bertanda tangan. Karena SECRET_KEY sama di semua node,
    token dari Cabang 1 juga diterima Cabang 2 (single sign-on antar node)."""
    return _serializer.dumps(user)


def read_token(token):
    try:
        return _serializer.loads(token, max_age=TOKEN_MAX_AGE)
    except BadSignature:  # termasuk token kedaluwarsa
        return None
