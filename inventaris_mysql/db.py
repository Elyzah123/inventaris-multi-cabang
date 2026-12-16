"""Database tiap node (MySQL/MariaDB, satu database per cabang) + data awal.

Pembagian data:
  - REPLIKASI  : tabel `users` dan `barang` (isi sama di semua node)
  - FRAGMENTASI: tabel `stok_cabang` dan `transaksi` (horizontal, per cabang)
                 Syarat fragmen ditulis sebagai CHECK(cabang_id = <id node>),
                 jadi database sendiri menolak data milik cabang lain.

Keamanan database:
  - setup() dijalankan sebagai admin (root) SATU KALI lewat setup_db.py.
  - Aplikasi (node.py) memakai akun terbatas `app_cabangN` yang hanya punya
    SELECT, INSERT, UPDATE, DELETE pada database cabangnya sendiri
    (tidak bisa DROP/ALTER/CREATE dan tidak bisa membaca database cabang lain).
"""
from datetime import datetime

import pymysql
import pymysql.cursors

import config
from security import hash_password

_TAIL = "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"

TABEL = [
    f"""CREATE TABLE IF NOT EXISTS users (
        username      VARCHAR(50)  NOT NULL PRIMARY KEY,
        password_hash VARCHAR(255) NOT NULL,
        role          VARCHAR(10)  NOT NULL,
        cabang_id     INT NULL,
        updated_at    DOUBLE NOT NULL,
        CONSTRAINT chk_users_role CHECK (role IN ('admin', 'kasir'))
    ) {_TAIL}""",
    f"""CREATE TABLE IF NOT EXISTS barang (
        kode       VARCHAR(20)  NOT NULL PRIMARY KEY,
        nama       VARCHAR(100) NOT NULL,
        satuan     VARCHAR(20)  NOT NULL,
        harga      INT NOT NULL,
        updated_at DOUBLE NOT NULL,
        CONSTRAINT chk_barang_harga CHECK (harga > 0)
    ) {_TAIL}""",
    f"""CREATE TABLE IF NOT EXISTS stok_cabang (
        cabang_id INT NOT NULL,
        kode      VARCHAR(20) NOT NULL,
        jumlah    INT NOT NULL,
        PRIMARY KEY (cabang_id, kode),
        CONSTRAINT fk_stok_barang FOREIGN KEY (kode) REFERENCES barang(kode),
        CONSTRAINT chk_stok_cabang CHECK (cabang_id = __NODE__),
        CONSTRAINT chk_stok_jumlah CHECK (jumlah >= 0)
    ) {_TAIL}""",
    f"""CREATE TABLE IF NOT EXISTS transaksi (
        id        INT AUTO_INCREMENT PRIMARY KEY,
        ref       VARCHAR(40) NOT NULL UNIQUE,
        cabang_id INT NOT NULL,
        kode      VARCHAR(20) NOT NULL,
        jenis     VARCHAR(30) NOT NULL,
        jumlah    INT NOT NULL,
        status    VARCHAR(20) NOT NULL,
        username  VARCHAR(50),
        waktu     VARCHAR(19) NOT NULL,
        CONSTRAINT chk_trx_cabang CHECK (cabang_id = __NODE__)
    ) {_TAIL}""",
    # Antrean replikasi: perubahan yang belum sempat terkirim ke node lain
    f"""CREATE TABLE IF NOT EXISTS outbox (
        id      INT AUTO_INCREMENT PRIMARY KEY,
        tabel   VARCHAR(20) NOT NULL,
        payload TEXT NOT NULL,
        dibuat  DOUBLE NOT NULL
    ) {_TAIL}""",
]

SEED_BARANG = [
    ("BRG001", "Semen Tiga Roda 50kg", "sak", 68000),
    ("BRG002", "Pasir Cor", "kubik", 250000),
    ("BRG003", "Batu Split", "kubik", 320000),
    ("BRG004", "Cat Tembok Putih 5kg", "kaleng", 115000),
    ("BRG005", "Paku 5cm", "kg", 22000),
    ("BRG006", "Keramik Lantai 40x40", "dus", 85000),
    ("BRG007", "Pipa PVC 3 inci", "batang", 72000),
    ("BRG008", "Besi Beton 10mm", "batang", 78000),
]

SEED_STOK = {
    1: {"BRG001": 120, "BRG002": 15, "BRG003": 10, "BRG004": 40,
        "BRG005": 60, "BRG006": 50, "BRG007": 35, "BRG008": 80},
    2: {"BRG001": 80, "BRG002": 8, "BRG003": 12, "BRG004": 25,
        "BRG005": 90, "BRG006": 30, "BRG007": 50, "BRG008": 45},
}

# (username, password, role, cabang_id). GANTI password ini kalau dipakai sungguhan.
SEED_USERS = [
    ("admin", "admin123", "admin", None),
    ("kasir1", "kasir123", "kasir", 1),
    ("kasir2", "kasir123", "kasir", 2),
]

_HOSTS_AKUN = ("localhost", "127.0.0.1")


def sekarang():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- koneksi aplikasi (akun terbatas)
class Koneksi:
    """Pembungkus tipis supaya kode memakai gaya con.execute(sql, params)."""

    def __init__(self, con):
        self.con = con

    def execute(self, sql, params=None):
        cur = self.con.cursor()
        cur.execute(sql, params)
        return cur

    def close(self):
        self.con.close()


def connect(node_id):
    con = pymysql.connect(
        host=config.DB_HOST, port=config.DB_PORT,
        user=config.db_user(node_id), password=config.DB_APP_PASSWORD,
        database=config.db_name(node_id), charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=True,        # transaksi dikontrol manual (START TRANSACTION ... COMMIT)
        connect_timeout=5)
    return Koneksi(con)


# ---------------------------------------------------------------- setup & penghapusan (admin)
def _admin():
    return pymysql.connect(host=config.DB_HOST, port=config.DB_PORT,
                           user=config.DB_ADMIN_USER, password=config.DB_ADMIN_PASSWORD,
                           charset="utf8mb4", autocommit=True, connect_timeout=5)


def setup(node_id, reset=False):
    """Buat database, akun terbatas + GRANT, tabel, dan data awal untuk satu node."""
    nama, akun = config.db_name(node_id), config.db_user(node_id)
    adm = _admin()
    try:
        cur = adm.cursor()
        if reset:
            cur.execute(f"DROP DATABASE IF EXISTS `{nama}`")
        cur.execute(f"CREATE DATABASE IF NOT EXISTS `{nama}` CHARACTER SET utf8mb4")

        for host in _HOSTS_AKUN:
            cur.execute("CREATE USER IF NOT EXISTS %s@%s IDENTIFIED BY %s", (akun, host, config.DB_APP_PASSWORD))
            cur.execute("ALTER USER %s@%s IDENTIFIED BY %s", (akun, host, config.DB_APP_PASSWORD))
            # Hanya hak pakai data. Tidak ada CREATE/DROP/ALTER dan tidak ada akses ke database lain.
            cur.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON `{nama}`.* TO %s@%s", (akun, host))

        adm.select_db(nama)
        for ddl in TABEL:
            cur.execute(ddl.replace("__NODE__", str(node_id)))

        cur.execute("SELECT COUNT(*) FROM users")
        if cur.fetchone()[0] == 0:
            # updated_at = 0 dan salt tetap -> data awal identik di semua node
            for u, pw, role, cab in SEED_USERS:
                cur.execute("INSERT INTO users(username,password_hash,role,cabang_id,updated_at) VALUES (%s,%s,%s,%s,0)",
                            (u, hash_password(pw, salt=f"seed-{u}"), role, cab))
            for kode, nm, satuan, harga in SEED_BARANG:
                cur.execute("INSERT INTO barang(kode,nama,satuan,harga,updated_at) VALUES (%s,%s,%s,%s,0)",
                            (kode, nm, satuan, harga))
            for kode, jumlah in SEED_STOK[node_id].items():
                cur.execute("INSERT INTO stok_cabang(cabang_id,kode,jumlah) VALUES (%s,%s,%s)", (node_id, kode, jumlah))
                cur.execute("INSERT INTO transaksi(ref,cabang_id,kode,jenis,jumlah,status,username,waktu) "
                            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                            (f"AWAL-{node_id}-{kode}", node_id, kode, "STOK_AWAL", jumlah, "SELESAI", "sistem", sekarang()))
    finally:
        adm.close()


def hapus(node_id):
    """Hapus database dan akun satu node (dipakai oleh pengujian otomatis)."""
    adm = _admin()
    try:
        cur = adm.cursor()
        cur.execute(f"DROP DATABASE IF EXISTS `{config.db_name(node_id)}`")
        for host in _HOSTS_AKUN:
            cur.execute("DROP USER IF EXISTS %s@%s", (config.db_user(node_id), host))
    finally:
        adm.close()
