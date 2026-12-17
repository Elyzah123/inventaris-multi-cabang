"""Satu node (server cabang) sistem inventaris terdistribusi (versi MySQL/MariaDB).

Jalankan:  python node.py 1     (Cabang 1, port 5001, database cabang1)
           python node.py 2     (Cabang 2, port 5002, database cabang2)

Komunikasi client -> node dan node -> node memakai HTTP (di atas TCP).
Server berjalan multithread: tiap request dilayani thread sendiri.
"""
import hmac
import json
import logging
import os
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from functools import wraps

import pymysql
import requests
from flask import Flask, g, jsonify, request

import config
from db import connect, sekarang
from security import hash_password, make_token, read_token, verify_password

NODE_ID = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("NODE_ID", 0))
if NODE_ID not in config.NODES:
    sys.exit("Pemakaian: python node.py <1|2>")

NAMA = config.NODES[NODE_ID]["nama"]
PEER_ID = config.peer_of(NODE_ID)
PEER_NAMA = config.NODES[PEER_ID]["nama"]
PEER_URL = config.node_url(PEER_ID)

app = Flask(__name__, static_folder="static", static_url_path="/static")


# ---------------------------------------------------------------- utilitas
class Gagal(Exception):
    """Dilempar untuk menghentikan request dengan pesan error (transaksi otomatis di-rollback)."""

    def __init__(self, pesan, kode=400):
        super().__init__(pesan)
        self.pesan, self.kode = pesan, kode


@app.errorhandler(Gagal)
def _gagal(e):
    return jsonify(error=e.pesan), e.kode


@app.errorhandler(pymysql.MySQLError)
def _db_error(e):
    print(f"[{NAMA}] ERROR DATABASE: {e}", flush=True)
    return jsonify(error="Kesalahan database. Cek MySQL di XAMPP dan log node."), 500


def get_db():
    if "db" not in g:
        g.db = connect(NODE_ID)
    return g.db


@app.teardown_appcontext
def _tutup_db(_):
    con = g.pop("db", None)
    if con is not None:
        con.close()


@contextmanager
def tx(con):
    """Transaksi tulis (ACID). Kunci baris InnoDB pada UPDATE mencegah stok minus saat
    banyak request bersamaan; kalau ada error, semua perubahan di-rollback."""
    con.execute("START TRANSACTION")
    try:
        yield con
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def angka_positif(v):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


@app.after_request
def _log(resp):
    # Log tiap request beserta nama thread yang melayaninya (bahan penjelasan proses & thread)
    if request.path not in ("/status", "/internal/ping") and not request.path.startswith("/static"):
        print(f"[{NAMA}] {threading.current_thread().name[:22]:<22} "
              f"{request.method:<4} {request.path} -> {resp.status_code}", flush=True)
    return resp


# ---------------------------------------------------------------- keamanan
def auth_required(*roles):
    """Autentikasi (token valid?) + otorisasi (role diizinkan?)."""
    def deko(f):
        @wraps(f)
        def bungkus(*a, **k):
            h = request.headers.get("Authorization", "")
            user = read_token(h[7:]) if h.startswith("Bearer ") else None
            if not user:
                return jsonify(error="Belum login atau token tidak valid"), 401
            if roles and user["role"] not in roles:
                return jsonify(error=f"Akses ditolak: role '{user['role']}' tidak diizinkan"), 403
            g.user = user
            return f(*a, **k)
        return bungkus
    return deko


def node_required(f):
    """Endpoint internal: hanya boleh dipanggil node lain (punya NODE_KEY)."""
    @wraps(f)
    def bungkus(*a, **k):
        if not hmac.compare_digest(request.headers.get("X-Node-Key", ""), config.NODE_KEY):
            return jsonify(error="Hanya untuk komunikasi antar node"), 403
        return f(*a, **k)
    return bungkus


# ---------------------------------------------------------------- komunikasi & replikasi
def call_peer(method, path, timeout=None, **kw):
    """Panggil node lain. Return None kalau node tidak bisa dihubungi."""
    try:
        return requests.request(method, PEER_URL + path,
                                headers={"X-Node-Key": config.NODE_KEY},
                                timeout=timeout or config.PEER_TIMEOUT, **kw)
    except requests.RequestException:
        return None


def apply_replica(con, tabel, row):
    """Terapkan data replika ke database lokal. Konflik: yang updated_at-nya terbaru menang.
    (Kolom updated_at WAJIB ditulis paling akhir: MySQL mengevaluasi assignment dari kiri ke kanan.)"""
    baru = "VALUES(updated_at) >= updated_at"
    if tabel == "barang":
        con.execute(
            "INSERT INTO barang(kode,nama,satuan,harga,updated_at) "
            "VALUES (%(kode)s,%(nama)s,%(satuan)s,%(harga)s,%(updated_at)s) "
            "ON DUPLICATE KEY UPDATE "
            f"nama=IF({baru}, VALUES(nama), nama), "
            f"satuan=IF({baru}, VALUES(satuan), satuan), "
            f"harga=IF({baru}, VALUES(harga), harga), "
            f"updated_at=IF({baru}, VALUES(updated_at), updated_at)", row)
        # barang baru -> siapkan baris stok 0 untuk cabang ini
        con.execute("INSERT IGNORE INTO stok_cabang(cabang_id,kode,jumlah) VALUES (%s,%s,0)",
                    (NODE_ID, row["kode"]))
    elif tabel == "users":
        con.execute(
            "INSERT INTO users(username,password_hash,role,cabang_id,updated_at) "
            "VALUES (%(username)s,%(password_hash)s,%(role)s,%(cabang_id)s,%(updated_at)s) "
            "ON DUPLICATE KEY UPDATE "
            f"password_hash=IF({baru}, VALUES(password_hash), password_hash), "
            f"role=IF({baru}, VALUES(role), role), "
            f"cabang_id=IF({baru}, VALUES(cabang_id), cabang_id), "
            f"updated_at=IF({baru}, VALUES(updated_at), updated_at)", row)
    else:
        raise Gagal("Tabel tidak dikenal", 400)


def replicate(con, tabel, row):
    """Kirim perubahan ke node lain. Kalau gagal, simpan di outbox untuk dikirim ulang nanti."""
    resp = call_peer("POST", "/internal/replicate", json={"tabel": tabel, "row": row})
    if resp is not None and resp.status_code == 200:
        return "tersinkron"
    con.execute("INSERT INTO outbox(tabel,payload,dibuat) VALUES (%s,%s,%s)",
                (tabel, json.dumps(row), time.time()))
    return f"ditunda (menunggu {PEER_NAMA} aktif)"


def flush_outbox():
    con = connect(NODE_ID)
    try:
        for r in con.execute("SELECT * FROM outbox ORDER BY id").fetchall():
            row = json.loads(r["payload"])
            if r["tabel"] == "transfer":
                # transfer stok yang tertunda: kirim ke node tujuan
                resp = call_peer("POST", "/internal/terima", json=row)
                if resp is None or resp.status_code >= 500:
                    break  # node tujuan masih mati, coba lagi nanti
                if resp.status_code == 200:
                    con.execute("UPDATE transaksi SET status='SELESAI' WHERE ref=%s", (row["ref"],))
                    print(f"[{NAMA}] transfer tertunda terkirim: {row['jumlah']} {row['kode']}", flush=True)
                else:  # ditolak node tujuan -> kompensasi: stok dikembalikan
                    con.execute("UPDATE stok_cabang SET jumlah = jumlah + %s WHERE cabang_id=%s AND kode=%s",
                                (row["jumlah"], NODE_ID, row["kode"]))
                    con.execute("UPDATE transaksi SET status='BATAL' WHERE ref=%s", (row["ref"],))
                    print(f"[{NAMA}] transfer tertunda ditolak, stok dikembalikan: {row['kode']}", flush=True)
                con.execute("DELETE FROM outbox WHERE id=%s", (r["id"],))
                continue
            resp = call_peer("POST", "/internal/replicate", json={"tabel": r["tabel"], "row": row})
            if resp is None or resp.status_code != 200:
                break  # node lain masih mati, urutan dijaga, coba lagi nanti
            con.execute("DELETE FROM outbox WHERE id=%s", (r["id"],))
            print(f"[{NAMA}] replikasi tertunda terkirim: {r['tabel']}", flush=True)
    finally:
        con.close()


def outbox_worker():
    while True:
        time.sleep(config.RETRY_INTERVAL)
        try:
            flush_outbox()
        except Exception as e:  # jangan sampai thread mati
            print(f"[{NAMA}] outbox error: {e}", flush=True)


# ---------------------------------------------------------------- umum
@app.get("/")
def beranda():
    return app.send_static_file("index.html")


@app.get("/status")
def status():
    ping = call_peer("GET", "/internal/ping", timeout=1.5)
    n = get_db().execute("SELECT COUNT(*) AS n FROM outbox").fetchone()["n"]
    return jsonify(node_id=NODE_ID, nama=NAMA, outbox_pending=n, waktu=sekarang(),
                   peer={"id": PEER_ID, "nama": PEER_NAMA, "url": PEER_URL,
                         "online": ping is not None and ping.status_code == 200})


@app.post("/login")
def login():
    d = request.get_json(silent=True) or {}
    u = get_db().execute("SELECT * FROM users WHERE username=%s", (str(d.get("username", "")),)).fetchone()
    if not u or not verify_password(str(d.get("password", "")), u["password_hash"]):
        raise Gagal("Username atau password salah", 401)
    user = {"u": u["username"], "role": u["role"], "cabang": u["cabang_id"]}
    return jsonify(token=make_token(user), user=user, node=NAMA)


# ---------------------------------------------------------------- data replikasi: barang & users
@app.get("/barang")
@auth_required()
def daftar_barang():
    rows = get_db().execute("SELECT kode,nama,satuan,harga FROM barang ORDER BY kode").fetchall()
    return jsonify(items=list(rows))


@app.post("/barang")
@auth_required("admin")
def simpan_barang():
    d = request.get_json(silent=True) or {}
    row = {"kode": str(d.get("kode", "")).strip().upper(), "nama": str(d.get("nama", "")).strip(),
           "satuan": str(d.get("satuan", "")).strip(), "harga": angka_positif(d.get("harga")),
           "updated_at": time.time()}
    if not (row["kode"] and row["nama"] and row["satuan"] and row["harga"]):
        raise Gagal("kode, nama, satuan, dan harga (angka > 0) wajib diisi")
    con = get_db()
    with tx(con):
        apply_replica(con, "barang", row)
    return jsonify(ok=True, barang=row, replikasi=replicate(con, "barang", row)), 201


@app.post("/users")
@auth_required("admin")
def tambah_user():
    d = request.get_json(silent=True) or {}
    username = str(d.get("username", "")).strip()
    role = d.get("role")
    cabang = d.get("cabang_id")
    if not username or role not in ("admin", "kasir") or len(str(d.get("password", ""))) < 6:
        raise Gagal("username wajib, role admin/kasir, password minimal 6 karakter")
    if role == "kasir":
        if cabang not in config.NODES:
            raise Gagal("kasir wajib punya cabang_id yang valid")
    else:
        cabang = None
    row = {"username": username, "password_hash": hash_password(str(d["password"])),
           "role": role, "cabang_id": cabang, "updated_at": time.time()}
    con = get_db()
    with tx(con):
        apply_replica(con, "users", row)
    return jsonify(ok=True, username=username, role=role, cabang_id=cabang,
                   replikasi=replicate(con, "users", row)), 201


# ---------------------------------------------------------------- data fragmentasi: stok & transaksi
def stok_payload(con):
    rows = con.execute(
        "SELECT s.kode, b.nama, b.satuan, b.harga, s.jumlah FROM stok_cabang s "
        "JOIN barang b ON b.kode = s.kode WHERE s.cabang_id=%s ORDER BY s.kode", (NODE_ID,)).fetchall()
    return {"cabang_id": NODE_ID, "nama": NAMA, "items": list(rows)}


@app.get("/stok")
@auth_required()
def stok_cabang_ini():
    return jsonify(stok_payload(get_db()))


@app.get("/stok/semua")
@auth_required()
def stok_semua():
    """Stok cabang ini + stok cabang lain (diambil lewat komunikasi antar node)."""
    resp = call_peer("GET", "/internal/stok")
    if resp is not None and resp.status_code == 200:
        peer = dict(resp.json(), status="online")
    else:
        peer = {"cabang_id": PEER_ID, "nama": PEER_NAMA, "status": "offline", "items": []}
    return jsonify(lokal=stok_payload(get_db()), peer=peer)


def transaksi_payload(con):
    rows = con.execute(
        "SELECT ref,kode,jenis,jumlah,status,username,waktu FROM transaksi ORDER BY id DESC LIMIT 50").fetchall()
    return {"cabang_id": NODE_ID, "nama": NAMA, "items": list(rows)}


@app.get("/transaksi")
@auth_required()
def daftar_transaksi():
    return jsonify(transaksi_payload(get_db()))


@app.get("/transaksi/semua")
@auth_required("admin")
def transaksi_semua():
    """Admin: transaksi cabang ini + cabang lain (diambil lewat komunikasi antar node)."""
    resp = call_peer("GET", "/internal/transaksi")
    if resp is not None and resp.status_code == 200:
        peer = dict(resp.json(), status="online")
    else:
        peer = {"cabang_id": PEER_ID, "nama": PEER_NAMA, "status": "offline", "items": []}
    return jsonify(lokal=transaksi_payload(get_db()), peer=peer)


def catat(con, ref, kode, jenis, jumlah, status, username):
    con.execute("INSERT INTO transaksi(ref,cabang_id,kode,jenis,jumlah,status,username,waktu) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", (ref, NODE_ID, kode, jenis, jumlah, status, username, sekarang()))


def tambah_ke_stok(con, kode, n):
    con.execute("INSERT INTO stok_cabang(cabang_id,kode,jumlah) VALUES (%s,%s,%s) "
                "ON DUPLICATE KEY UPDATE jumlah = jumlah + VALUES(jumlah)", (NODE_ID, kode, n))


def kurangi_stok(con, kode, n):
    """Atomik: kurangi stok HANYA jika cukup. Return True kalau berhasil."""
    cur = con.execute("UPDATE stok_cabang SET jumlah = jumlah - %s "
                      "WHERE cabang_id=%s AND kode=%s AND jumlah >= %s", (n, NODE_ID, kode, n))
    return cur.rowcount == 1


def baca_barang_stok(con, d):
    kode = str(d.get("kode", "")).strip().upper()
    n = angka_positif(d.get("jumlah"))
    if not kode or not n:
        raise Gagal("kode dan jumlah (angka > 0) wajib diisi")
    b = con.execute("SELECT * FROM barang WHERE kode=%s", (kode,)).fetchone()
    if not b:
        raise Gagal(f"Barang {kode} tidak ditemukan", 404)
    return kode, n, b


@app.post("/stok/tambah")
@auth_required("admin")
def tambah_stok():
    """Barang masuk ke gudang cabang ini (data stok tidak direplikasi)."""
    con = get_db()
    d = request.get_json(silent=True) or {}
    with tx(con):
        kode, n, _ = baca_barang_stok(con, d)
        tambah_ke_stok(con, kode, n)
        catat(con, uuid.uuid4().hex[:12], kode, "STOK_MASUK", n, "SELESAI", g.user["u"])
    return jsonify(ok=True, stok=stok_payload(con)["items"]), 201


@app.post("/jual")
@auth_required("kasir", "admin")
def jual():
    u = g.user
    if u["role"] == "kasir" and u["cabang"] != NODE_ID:
        raise Gagal(f"Kasir Cabang {u['cabang']} tidak boleh bertransaksi di {NAMA}", 403)
    con = get_db()
    d = request.get_json(silent=True) or {}
    with tx(con):
        kode, n, b = baca_barang_stok(con, d)
        if not kurangi_stok(con, kode, n):
            raise Gagal("Stok tidak cukup", 400)
        ref = uuid.uuid4().hex[:12]
        catat(con, ref, kode, "JUAL", n, "SELESAI", u["u"])
    sisa = con.execute("SELECT jumlah FROM stok_cabang WHERE cabang_id=%s AND kode=%s",
                       (NODE_ID, kode)).fetchone()["jumlah"]
    return jsonify(ok=True, ref=ref, kode=kode, jumlah=n, total=n * b["harga"], sisa_stok=sisa)


@app.post("/transfer")
@auth_required("admin")
def transfer():
    """Pindah stok ke cabang lain. Pola saga:
    1) kurangi stok lokal (status PENDING)  2) minta node tujuan menambah stok
    3) sukses -> SELESAI;  gagal -> kompensasi: stok dikembalikan, status BATAL."""
    con = get_db()
    d = request.get_json(silent=True) or {}
    ref = uuid.uuid4().hex[:12]
    with tx(con):
        kode, n, _ = baca_barang_stok(con, d)
        if not kurangi_stok(con, kode, n):
            raise Gagal("Stok tidak cukup untuk transfer", 400)
        catat(con, ref, kode, "TRANSFER_KELUAR", n, "PENDING", g.user["u"])

    resp = call_peer("POST", "/internal/terima",
                     json={"ref": ref, "kode": kode, "jumlah": n, "dari": NODE_ID, "oleh": g.user["u"]})
    if resp is not None and resp.status_code == 200:
        con.execute("UPDATE transaksi SET status='SELESAI' WHERE ref=%s", (ref,))
        return jsonify(ok=True, ref=ref, pesan=f"{n} {kode} berhasil dikirim ke {PEER_NAMA}")

    if resp is None:
        # Node tujuan mati: stok tetap berkurang, transfer masuk antrean dan dikirim otomatis nanti
        con.execute("UPDATE transaksi SET status='TERTUNDA' WHERE ref=%s", (ref,))
        con.execute("INSERT INTO outbox(tabel,payload,dibuat) VALUES (%s,%s,%s)",
                    ("transfer", json.dumps({"ref": ref, "kode": kode, "jumlah": n,
                                             "dari": NODE_ID, "oleh": g.user["u"]}), time.time()))
        return jsonify(ok=True, ref=ref, tertunda=True,
                       pesan=f"{PEER_NAMA} sedang offline. Transfer {n} {kode} ditunda dan akan dikirim "
                             f"otomatis saat {PEER_NAMA} aktif."), 202
    try:
        alasan = resp.json().get("error", f"ditolak ({resp.status_code})")
    except ValueError:
        alasan = f"ditolak ({resp.status_code})"
    with tx(con):  # kompensasi
        con.execute("UPDATE stok_cabang SET jumlah = jumlah + %s WHERE cabang_id=%s AND kode=%s", (n, NODE_ID, kode))
        con.execute("UPDATE transaksi SET status='BATAL' WHERE ref=%s", (ref,))
    raise Gagal(f"Transfer dibatalkan: {alasan}. Stok dikembalikan.", 503)


# ---------------------------------------------------------------- endpoint internal (antar node)
@app.get("/internal/ping")
@node_required
def ping():
    return jsonify(ok=True, node=NODE_ID)


@app.get("/internal/stok")
@node_required
def internal_stok():
    return jsonify(stok_payload(get_db()))


@app.get("/internal/transaksi")
@node_required
def internal_transaksi():
    return jsonify(transaksi_payload(get_db()))


@app.post("/internal/replicate")
@node_required
def internal_replicate():
    d = request.get_json(silent=True) or {}
    con = get_db()
    with tx(con):
        apply_replica(con, d.get("tabel"), d.get("row") or {})
    return jsonify(ok=True)


@app.post("/internal/terima")
@node_required
def internal_terima():
    """Menerima kiriman barang dari cabang lain. Idempotent: ref yang sama tidak diproses dua kali."""
    d = request.get_json(silent=True) or {}
    con = get_db()
    with tx(con):
        if con.execute("SELECT 1 FROM transaksi WHERE ref=%s", (str(d.get("ref")),)).fetchone():
            return jsonify(ok=True, duplikat=True)
        kode, n, _ = baca_barang_stok(con, d)
        tambah_ke_stok(con, kode, n)
        catat(con, str(d["ref"]), kode, "TRANSFER_MASUK", n, "SELESAI", d.get("oleh", "sistem"))
    return jsonify(ok=True)


# ---------------------------------------------------------------- main
def cek_database():
    try:
        connect(NODE_ID).close()
    except pymysql.MySQLError as e:
        sys.exit(f"[{NAMA}] Tidak bisa membuka database '{config.db_name(NODE_ID)}' "
                 f"di {config.DB_HOST}:{config.DB_PORT}: {e}\n"
                 "Pastikan MySQL di XAMPP sudah Start dan 'python setup_db.py' sudah dijalankan.")


if __name__ == "__main__":
    cek_database()
    threading.Thread(target=outbox_worker, daemon=True, name="outbox-worker").start()
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    port = config.NODES[NODE_ID]["port"]
    print(f"[{NAMA}] aktif di http://{config.BIND}:{port}  | database: {config.db_name(NODE_ID)} "
          f"| node lain: {PEER_NAMA} @ {PEER_URL}", flush=True)
    app.run(host=config.BIND, port=port, threaded=True, debug=False)
