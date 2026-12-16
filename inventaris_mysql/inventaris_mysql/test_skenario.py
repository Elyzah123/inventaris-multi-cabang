"""Pengujian otomatis semua skenario (versi MySQL/MariaDB).

Prasyarat: MySQL di XAMPP sudah Start. Jalankan:  python test_skenario.py

Memakai database sementara (uji_cabang1, uji_cabang2) dan node di port 5101/5102,
jadi TIDAK mengganggu data asli (cabang1, cabang2). Semua dihapus setelah selesai.
Hasilnya ditulis ke hasil_pengujian.md untuk BAB IV laporan.
"""
import os
import sys
import threading
import time

os.environ["DB_PREFIX"] = "uji_cabang"   # harus sebelum import config/db; diwariskan ke proses node
import pymysql  # noqa: E402
import requests  # noqa: E402
import subprocess  # noqa: E402

import config  # noqa: E402
import db  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
P1, P2 = 5101, 5102
URL = {1: f"http://127.0.0.1:{P1}", 2: f"http://127.0.0.1:{P2}"}
hasil = []
procs = {}


def check(kelompok, nama, kondisi, detail=""):
    hasil.append((kelompok, nama, "PASS" if kondisi else "FAIL", detail))
    print(f"  [{'PASS' if kondisi else 'FAIL'}] {nama}" + (f"  ({detail})" if detail else ""))


def start(n):
    env = dict(os.environ, NODE1_PORT=str(P1), NODE2_PORT=str(P2), RETRY_INTERVAL="1", PEER_TIMEOUT="2")
    procs[n] = subprocess.Popen([sys.executable, os.path.join(HERE, "node.py"), str(n)],
                                cwd=HERE, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(80):
        try:
            if requests.get(URL[n] + "/status", timeout=1).status_code == 200:
                return
        except requests.RequestException:
            time.sleep(0.25)
    raise RuntimeError(f"node {n} tidak mau start")


def stop(n):
    procs[n].terminate()
    procs[n].wait(timeout=5)


def req(n, method, path, token=None, **kw):
    h = {"Authorization": "Bearer " + token} if token else {}
    return requests.request(method, URL[n] + path, headers=h, timeout=10, **kw)


def login(n, u, p):
    r = req(n, "POST", "/login", json={"username": u, "password": p})
    return r.json().get("token") if r.status_code == 200 else None


def stok(n, token, kode):
    items = req(n, "GET", "/stok", token).json()["items"]
    return next(i["jumlah"] for i in items if i["kode"] == kode)


def tunggu(kondisi, detik=12):
    t0 = time.time()
    while time.time() - t0 < detik:
        if kondisi():
            return True
        time.sleep(0.4)
    return False


def koneksi_app(n, database=None):
    """Koneksi memakai akun terbatas aplikasi (bukan root)."""
    return pymysql.connect(host=config.DB_HOST, port=config.DB_PORT, user=config.db_user(n),
                           password=config.DB_APP_PASSWORD, database=database or config.db_name(n),
                           autocommit=True, connect_timeout=5)


def ditolak_db(n, sql, database=None):
    """True kalau database menolak perintah sql untuk akun aplikasi node n."""
    con = koneksi_app(n, database)
    try:
        con.cursor().execute(sql)
        return False
    except pymysql.MySQLError:
        return True
    finally:
        con.close()


def main():
    print("Menyiapkan database sementara dan menyalakan node...")
    for n in (1, 2):
        db.setup(n, reset=True)
    start(1)
    start(2)

    print("\nA. Komunikasi client-server dan antar node")
    for n in (1, 2):
        s = req(n, "GET", "/status").json()
        check("Komunikasi", f"Node {n} aktif dan bisa menghubungi node lain", s["peer"]["online"] is True)
    r = requests.get(URL[1] + "/internal/stok", timeout=5)
    check("Komunikasi", "Endpoint internal menolak panggilan tanpa kunci node", r.status_code == 403)

    print("\nB. Autentikasi")
    adm1 = login(1, "admin", "admin123")
    k1 = login(1, "kasir1", "kasir123")
    k2 = login(2, "kasir2", "kasir123")
    check("Autentikasi", "Login dengan password benar berhasil", bool(adm1 and k1 and k2))
    check("Autentikasi", "Login dengan password salah ditolak (401)", login(1, "admin", "salah") is None)
    check("Autentikasi", "Akses tanpa token ditolak (401)", req(1, "GET", "/stok").status_code == 401)
    check("Autentikasi", "Token palsu ditolak (401)", req(1, "GET", "/stok", "token-palsu").status_code == 401)
    check("Autentikasi", "Token dari Cabang 1 diterima Cabang 2", req(2, "GET", "/stok", k1).status_code == 200)
    adm2 = login(2, "admin", "admin123")
    r = req(1, "POST", "/login", json={"username": "admin' OR '1'='1", "password": "x"})
    check("Autentikasi", "Percobaan SQL injection pada login ditolak (401)", r.status_code == 401)

    print("\nC. Fragmentasi (stok & transaksi per cabang)")
    a, b = stok(1, adm1, "BRG001"), stok(2, adm2, "BRG001")
    check("Fragmentasi", "Stok BRG001 berbeda per cabang", (a, b) == (120, 80), f"Cabang1={a}, Cabang2={b}")
    items1 = req(1, "GET", "/stok", adm1).json()
    check("Fragmentasi", "Node 1 hanya menyimpan stok cabang 1", items1["cabang_id"] == 1 and len(items1["items"]) == 8)
    check("Fragmentasi", "Database Cabang 1 menolak data milik Cabang 2 (CHECK constraint)",
          ditolak_db(1, "INSERT INTO stok_cabang(cabang_id,kode,jumlah) VALUES (2,'BRG001',5)"))
    check("Fragmentasi", "Database Cabang 1 menolak stok negatif (CHECK constraint)",
          ditolak_db(1, "UPDATE stok_cabang SET jumlah = -1 WHERE kode='BRG001'"))

    print("\nD. Otorisasi")
    check("Otorisasi", "Kasir tidak boleh tambah/ubah barang (403)",
          req(1, "POST", "/barang", k1, json={"kode": "X", "nama": "x", "satuan": "x", "harga": 1}).status_code == 403)
    check("Otorisasi", "Kasir tidak boleh tambah user (403)",
          req(1, "POST", "/users", k1, json={"username": "z", "password": "123456", "role": "admin"}).status_code == 403)
    check("Otorisasi", "Kasir tidak boleh transfer stok (403)",
          req(1, "POST", "/transfer", k1, json={"kode": "BRG001", "jumlah": 1}).status_code == 403)
    check("Otorisasi", "Kasir Cabang 2 tidak boleh jual di Cabang 1 (403)",
          req(1, "POST", "/jual", k2, json={"kode": "BRG005", "jumlah": 1}).status_code == 403)
    check("Otorisasi", "Kasir Cabang 1 boleh jual di Cabang 1 (200)",
          req(1, "POST", "/jual", k1, json={"kode": "BRG005", "jumlah": 1}).status_code == 200)
    check("Otorisasi", "Admin boleh tambah barang (201)",
          req(1, "POST", "/barang", adm1, json={"kode": "brg099", "nama": "Kawat Bendrat", "satuan": "roll", "harga": 30000}).status_code == 201)

    print("\nE. Replikasi (barang & users)")
    check("Replikasi", "Barang baru dari Cabang 1 langsung muncul di Cabang 2",
          any(i["kode"] == "BRG099" for i in req(2, "GET", "/barang", adm2).json()["items"]))
    check("Replikasi", "Baris stok awal (0) otomatis dibuat di Cabang 2", stok(2, adm2, "BRG099") == 0)
    r = req(2, "POST", "/users", adm2, json={"username": "kasirbaru", "password": "rahasia1", "role": "kasir", "cabang_id": 1})
    check("Replikasi", "User baru dari Cabang 2 bisa login di Cabang 1",
          r.status_code == 201 and login(1, "kasirbaru", "rahasia1") is not None)
    req(2, "POST", "/barang", adm2, json={"kode": "BRG001", "nama": "Semen Tiga Roda 50kg", "satuan": "sak", "harga": 70000})
    h1 = next(i["harga"] for i in req(1, "GET", "/barang", adm1).json()["items"] if i["kode"] == "BRG001")
    check("Replikasi", "Perubahan harga di Cabang 2 tersalin ke Cabang 1", h1 == 70000, f"harga={h1}")
    check("Replikasi", "Tabel barang identik di kedua cabang",
          req(1, "GET", "/barang", adm1).json() == req(2, "GET", "/barang", adm2).json())

    print("\nF. Transaksi")
    r = req(1, "POST", "/jual", k1, json={"kode": "BRG001", "jumlah": 5})
    check("Transaksi", "Penjualan 5 sak mengurangi stok Cabang 1 saja",
          r.status_code == 200 and stok(1, adm1, "BRG001") == 115 and stok(2, adm2, "BRG001") == 80,
          f"total={r.json().get('total')}")
    r = req(1, "POST", "/jual", k1, json={"kode": "BRG001", "jumlah": 9999})
    check("Transaksi", "Penjualan melebihi stok ditolak (400), stok tetap", r.status_code == 400 and stok(1, adm1, "BRG001") == 115)
    check("Transaksi", "Penjualan barang tak dikenal ditolak (404)",
          req(1, "POST", "/jual", k1, json={"kode": "NOPE", "jumlah": 1}).status_code == 404)
    r = req(1, "POST", "/transfer", adm1, json={"kode": "BRG001", "jumlah": 10})
    check("Transaksi", "Transfer 10 sak Cabang 1 -> Cabang 2 mengubah stok kedua cabang",
          r.status_code == 200 and stok(1, adm1, "BRG001") == 105 and stok(2, adm2, "BRG001") == 90,
          f"Cabang1={stok(1, adm1, 'BRG001')}, Cabang2={stok(2, adm2, 'BRG001')}")
    sem = req(1, "GET", "/stok/semua", adm1).json()
    check("Transaksi", "Cek stok lintas cabang mengambil data Cabang 2 lewat jaringan",
          sem["peer"]["status"] == "online" and next(i["jumlah"] for i in sem["peer"]["items"] if i["kode"] == "BRG001") == 90)

    print("\nG. Konkurensi (thread)")
    kode_hasil = []

    def beli():
        kode_hasil.append(req(1, "POST", "/jual", k1, json={"kode": "BRG002", "jumlah": 1}).status_code)

    ths = [threading.Thread(target=beli) for _ in range(20)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    check("Konkurensi", "20 pembelian serentak atas stok 15: tepat 15 sukses, 5 ditolak, stok akhir 0",
          kode_hasil.count(200) == 15 and kode_hasil.count(400) == 5 and stok(1, adm1, "BRG002") == 0,
          f"sukses={kode_hasil.count(200)}, ditolak={kode_hasil.count(400)}")

    print("\nH. Keamanan di level database (GRANT)")
    check("Keamanan DB", "Akun aplikasi tidak boleh DROP TABLE", ditolak_db(1, "DROP TABLE users"))
    check("Keamanan DB", "Akun aplikasi tidak boleh membuat tabel (CREATE)", ditolak_db(1, "CREATE TABLE sisipan (x INT)"))
    check("Keamanan DB", "Akun aplikasi tidak boleh mengubah struktur tabel (ALTER)",
          ditolak_db(1, "ALTER TABLE users ADD COLUMN x INT"))
    check("Keamanan DB", "Akun Cabang 1 tidak boleh membaca database Cabang 2",
          ditolak_db(1, "SELECT * FROM users", database=config.db_name(2)) or
          ditolak_db(1, f"SELECT * FROM {config.db_name(2)}.users"))
    check("Keamanan DB", "Akun aplikasi tetap bisa membaca/menulis data di database cabangnya",
          not ditolak_db(1, "SELECT COUNT(*) FROM users"))

    print("\nI. Toleransi kegagalan node")
    stop(2)
    sem = req(1, "GET", "/stok/semua", adm1)
    check("Toleransi", "Cabang 1 tetap melayani saat Cabang 2 mati; Cabang 2 ditandai offline",
          sem.status_code == 200 and sem.json()["peer"]["status"] == "offline" and len(sem.json()["lokal"]["items"]) > 0)
    check("Toleransi", "Penjualan lokal tetap berhasil saat Cabang 2 mati",
          req(1, "POST", "/jual", k1, json={"kode": "BRG003", "jumlah": 1}).status_code == 200)
    sebelum = stok(1, adm1, "BRG001")
    r = req(1, "POST", "/transfer", adm1, json={"kode": "BRG001", "jumlah": 3})
    trx = req(1, "GET", "/transaksi", adm1).json()["items"][0]
    check("Toleransi", "Transfer saat Cabang 2 mati dibatalkan (503), stok dikembalikan, status BATAL",
          r.status_code == 503 and stok(1, adm1, "BRG001") == sebelum and trx["status"] == "BATAL",
          f"stok={stok(1, adm1, 'BRG001')}, status={trx['status']}")
    r = req(1, "POST", "/barang", adm1, json={"kode": "BRG098", "nama": "Engsel Pintu", "satuan": "pcs", "harga": 15000})
    pend = req(1, "GET", "/status").json()["outbox_pending"]
    check("Toleransi", "Perubahan barang saat Cabang 2 mati masuk antrean replikasi",
          r.status_code == 201 and pend >= 1, f"replikasi={r.json()['replikasi']}, antrean={pend}")
    start(2)
    adm2 = login(2, "admin", "admin123")
    ok = tunggu(lambda: any(i["kode"] == "BRG098" for i in req(2, "GET", "/barang", adm2).json()["items"]))
    check("Toleransi", "Setelah Cabang 2 hidup lagi, data tertunda tereplikasi otomatis", ok)
    check("Toleransi", "Antrean replikasi kosong kembali", tunggu(lambda: req(1, "GET", "/status").json()["outbox_pending"] == 0))
    check("Toleransi", "Data Cabang 2 tetap utuh setelah restart (stok BRG001 = 90)", stok(2, adm2, "BRG001") == 90)


def tulis_laporan():
    total = len(hasil)
    lulus = sum(1 for h in hasil if h[2] == "PASS")
    with open(os.path.join(HERE, "hasil_pengujian.md"), "w", encoding="utf-8") as f:
        f.write(f"# Hasil Pengujian Otomatis (MySQL/MariaDB)\n\nDijalankan: {time.strftime('%Y-%m-%d %H:%M:%S')}  \n")
        f.write(f"Ringkasan: **{lulus} dari {total} skenario berhasil**\n\n")
        f.write("| No | Kelompok | Skenario | Hasil | Keterangan |\n|---|---|---|---|---|\n")
        for i, (k, n, s, d) in enumerate(hasil, 1):
            f.write(f"| {i} | {k} | {n} | {s} | {d} |\n")
    print(f"\n{lulus}/{total} skenario PASS  -> hasil_pengujian.md")
    return lulus == total


if __name__ == "__main__":
    selesai = False
    try:
        try:
            db._admin().close()
        except pymysql.MySQLError as e:
            sys.exit(f"Tidak bisa terhubung ke MySQL ({config.DB_HOST}:{config.DB_PORT}): {e}\n"
                     "Start MySQL di XAMPP dulu. Kalau root punya password: set DB_ADMIN_PASSWORD.")
        main()
        selesai = tulis_laporan()
    finally:
        for n in list(procs):
            try:
                procs[n].terminate()
            except Exception:
                pass
        for n in (1, 2):
            try:
                db.hapus(n)
            except Exception:
                pass
    sys.exit(0 if selesai else 1)
