"""Konfigurasi bersama untuk semua node (cabang).

Semua nilai bisa diganti lewat environment variable, jadi kode yang sama
dipakai di satu laptop (beda port) maupun di dua laptop (beda IP).
"""
import os

# Daftar node. Ubah "nama" sesuai nama cabang sebenarnya.
NODES = {
    1: {"nama": "Cabang 1", "port": int(os.environ.get("NODE1_PORT", 5001))},
    2: {"nama": "Cabang 2", "port": int(os.environ.get("NODE2_PORT", 5002))},
}

# HOST  : alamat yang dipakai node untuk memanggil node lain.
# BIND  : alamat yang di-listen server (pakai 0.0.0.0 kalau beda laptop).
HOST = os.environ.get("NODE_HOST", "127.0.0.1")
BIND = os.environ.get("BIND_HOST", "127.0.0.1")


def node_url(n):
    """URL dasar node n. Untuk dua laptop: set NODE1_URL / NODE2_URL."""
    return os.environ.get(f"NODE{n}_URL", f"http://{HOST}:{NODES[n]['port']}")


def peer_of(n):
    return 2 if n == 1 else 1


# ---------------------------------------------------------------- database (MySQL / MariaDB di XAMPP)
DB_HOST = os.environ.get("DB_HOST", "127.0.0.1")
DB_PORT = int(os.environ.get("DB_PORT", 3306))
DB_PREFIX = os.environ.get("DB_PREFIX", "cabang")             # database: cabang1, cabang2
DB_APP_PASSWORD = os.environ.get("DB_APP_PASSWORD", "cabang_pass")   # password akun aplikasi (GANTI)
DB_ADMIN_USER = os.environ.get("DB_ADMIN_USER", "root")       # dipakai HANYA oleh setup_db.py
DB_ADMIN_PASSWORD = os.environ.get("DB_ADMIN_PASSWORD", "")   # bawaan XAMPP: kosong


def db_name(n):
    return f"{DB_PREFIX}{n}"


def db_user(n):
    """Akun database khusus aplikasi tiap node (hak akses dibatasi lewat GRANT).
    Panjang nama dijaga <= 16 karakter supaya aman di MariaDB versi lama."""
    return f"app_{DB_PREFIX}{n}"


# Kunci rahasia. GANTI untuk penggunaan sungguhan.
SECRET_KEY = os.environ.get("SECRET_KEY", "ganti-rahasia-token-user")   # menandatangani token login
NODE_KEY = os.environ.get("NODE_KEY", "ganti-rahasia-antar-node")       # autentikasi antar node

PEER_TIMEOUT = float(os.environ.get("PEER_TIMEOUT", 3))        # detik, batas tunggu panggilan ke node lain
RETRY_INTERVAL = float(os.environ.get("RETRY_INTERVAL", 5))    # detik, jeda kirim ulang replikasi tertunda
TOKEN_MAX_AGE = 8 * 3600                                       # token login berlaku 8 jam
