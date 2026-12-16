# Sistem Informasi Inventaris Terdistribusi: Toko Bangunan PD Putra Abadi 2 (versi MySQL / XAMPP)

Proyek mata kuliah Sistem Terdistribusi. Dua cabang toko masing-masing punya server (node) dan database sendiri.
Kedua node saling berkomunikasi lewat jaringan (HTTP di atas TCP) untuk cek stok antar cabang, transfer barang, dan replikasi data.

> **Status pengujian:** versi SQLite (folder `inventaris_terdistribusi`) sudah dites 35/35 skenario.
> Versi MySQL ini ditulis dari versi tersebut, tetapi **belum bisa dijalankan di lingkungan penulis** (tidak ada server MySQL).
> Jalankan `python test_skenario.py` di laptop kalian; kalau ada yang gagal, kirim pesan error-nya untuk diperbaiki.

## Cara menjalankan

Kebutuhan: Python 3.9+ dan XAMPP (MySQL/MariaDB).

1. Buka **XAMPP Control Panel**, klik **Start** pada **MySQL** (Apache tidak wajib, hanya untuk phpMyAdmin).
2. Di folder proyek:

```bash
pip install -r requirements.txt
python setup_db.py        # sekali saja: buat database cabang1 & cabang2, akun, tabel, data awal
python run_all.py         # nyalakan kedua node
```

3. Buka dua tab browser (dua client):
   - Cabang 1: http://127.0.0.1:5001
   - Cabang 2: http://127.0.0.1:5002
4. Lihat isi database (untuk screenshot laporan): http://localhost/phpmyadmin, buka database `cabang1` dan `cabang2`.

Atau jalankan tiap node di terminal terpisah (log tiap node terlihat jelas saat demo):

```bash
python node.py 1
python node.py 2
```

Kembali ke data awal: `python setup_db.py --reset`.

### Kalau error

| Pesan | Penyebab dan solusi |
|---|---|
| `Gagal terhubung/login ke MySQL ...` | MySQL di XAMPP belum Start, atau password root bukan kosong (set `DB_ADMIN_PASSWORD`), atau port bukan 3306 (set `DB_PORT`) |
| `Tidak bisa membuka database 'cabang1'` | Belum menjalankan `python setup_db.py` |
| `Access denied for user 'app_cabang1'` | Jalankan `python setup_db.py --reset` lagi |
| Port 3306 bentrok | Ganti port MySQL di XAMPP dan set `DB_PORT` |

Cara set variabel di Windows (CMD): `set DB_ADMIN_PASSWORD=passwordmu`, di PowerShell: `$env:DB_ADMIN_PASSWORD="passwordmu"`.

### Akun contoh (aplikasi)

| Username | Password | Role | Cabang |
|---|---|---|---|
| admin | admin123 | admin | semua |
| kasir1 | kasir123 | kasir | Cabang 1 |
| kasir2 | kasir123 | kasir | Cabang 2 |

Ganti password dan kunci rahasia (`SECRET_KEY`, `NODE_KEY`, `DB_APP_PASSWORD`) jika dipakai sungguhan.

### Menjalankan di dua laptop (opsional, lebih meyakinkan)

Tiap laptop punya XAMPP sendiri. Laptop A menjalankan Cabang 1, laptop B Cabang 2, di jaringan WiFi yang sama:

```bash
# Laptop A
python setup_db.py --node 1
set BIND_HOST=0.0.0.0
set NODE1_URL=http://IP_LAPTOP_A:5001
set NODE2_URL=http://IP_LAPTOP_B:5002
python node.py 1

# Laptop B
python setup_db.py --node 2
(set variabel yang sama)
python node.py 2
```

(Di Linux/Mac pakai `export` menggantikan `set`. Izinkan port 5001/5002 di firewall.)

## Pengujian otomatis

```bash
python test_skenario.py
```

Menjalankan sekitar 40 skenario (komunikasi, autentikasi, otorisasi, fragmentasi, replikasi, transaksi, konkurensi,
keamanan database, node mati) memakai database sementara `uji_cabang1/2` (data asli tidak tersentuh), lalu menulis
`hasil_pengujian.md` yang bisa dipakai di BAB IV.

## Arsitektur

```
 Client (browser kasir/admin)          Client (browser kasir/admin)
            |  HTTP                                |  HTTP
            v                                      v
   +------------------+   HTTP antar node   +------------------+
   |  Node 1 :5001    | <-----------------> |  Node 2 :5002    |
   |  Flask (thread)  |  replikasi, cek     |  Flask (thread)  |
   +--------+---------+  stok, transfer     +--------+---------+
            | SQL (akun app_cabang1)                 | SQL (akun app_cabang2)
            v                                        v
   +------------------+                     +------------------+
   | MySQL: cabang1   |                     | MySQL: cabang2   |
   +------------------+                     +------------------+
        (satu XAMPP, dua database, atau dua XAMPP di dua laptop)
```

| File | Fungsi |
|---|---|
| `node.py` | Server satu node: API, otorisasi, komunikasi antar node, replikasi, transfer |
| `db.py` | Skema tabel, data awal, akun database + GRANT, koneksi |
| `setup_db.py` | Skrip satu kali untuk menyiapkan database di MySQL |
| `security.py` | Hash password (PBKDF2) dan token login bertanda tangan |
| `config.py` | Port, alamat node, pengaturan database, kunci rahasia |
| `static/index.html` | Antarmuka web sederhana |
| `run_all.py` | Menyalakan kedua node sekaligus |
| `test_skenario.py` | Pengujian otomatis |

## Rancangan database

| Tabel | Strategi | Isi |
|---|---|---|
| `users` | **Replikasi penuh** | username, password_hash, role, cabang_id, updated_at |
| `barang` | **Replikasi penuh** | kode, nama, satuan, harga, updated_at |
| `stok_cabang` | **Fragmentasi horizontal** (per cabang) | cabang_id, kode, jumlah |
| `transaksi` | **Fragmentasi horizontal** (per cabang) | id, ref, cabang_id, kode, jenis, jumlah, status, username, waktu |
| `outbox` | Lokal | antrean replikasi yang belum terkirim |

Relasi: `stok_cabang.kode` -> `barang.kode` (foreign key). `transaksi` mencatat pelaku lewat `username` dari `users`.

Contoh record:

```
barang       : BRG001 | Semen Tiga Roda 50kg | sak | 68000
stok_cabang  : 1 | BRG001 | 120        (di database cabang1)
stok_cabang  : 2 | BRG001 | 80         (di database cabang2)
users        : kasir1 | <hash> | kasir | 1
transaksi    : a1b2c3d4e5f6 | 1 | BRG001 | JUAL | 5 | SELESAI | kasir1 | 2026-12-03 14:05:11
```

**Alasan fragmentasi:** stok dan transaksi hanya relevan di cabangnya, jadi disimpan lokal (akses cepat, tidak
perlu lintas jaringan untuk operasi harian). Syarat fragmen ditulis di database: `CHECK (cabang_id = <id node>)`,
sehingga database `cabang1` menolak data milik Cabang 2.

**Alasan replikasi:** daftar barang/harga dan akun pengguna harus sama di semua cabang, dan tetap tersedia
walau satu node mati. Perubahan dikirim ke node lain segera; jika node lain mati, perubahan masuk tabel `outbox`
dan dikirim ulang otomatis (kebijakan konflik: data dengan `updated_at` terbaru menang).

## Keamanan

Dua lapis: di program (aplikasi) dan di database (MySQL).

**Lapis aplikasi**
- **Autentikasi:** login username + password. Password disimpan sebagai hash PBKDF2-SHA256 + salt. Hasil login berupa token bertanda tangan (berlaku 8 jam) yang diterima semua node.
- **Otorisasi (role):**

| Aksi | admin | kasir |
|---|---|---|
| Lihat stok, transaksi | ya | ya |
| Jual barang | ya | hanya di cabangnya |
| Tambah/ubah barang, tambah user, tambah stok, transfer | ya | tidak (403) |

- **Antar node:** endpoint `/internal/*` hanya menerima panggilan dengan header `X-Node-Key` yang cocok.
- **Anti SQL injection:** semua query memakai parameter (`%s`), bukan menyambung teks dari input pengguna.

**Lapis database (MySQL)**
- Aplikasi **tidak memakai root**. Tiap node memakai akun khusus (`app_cabang1`, `app_cabang2`) yang dibuat `setup_db.py`.
- Hak akses lewat `GRANT SELECT, INSERT, UPDATE, DELETE ON cabangN.*`: akun ini **tidak bisa** `DROP`, `ALTER`, `CREATE`, dan **tidak bisa membaca database cabang lain**.
- Aturan integritas di database: `CHECK` untuk role, harga > 0, stok >= 0, dan syarat fragmen (`cabang_id`).

## Pemetaan ke materi RPS (bahan laporan)

| Materi | Di proyek ini |
|---|---|
| Client-server | Browser = client, `node.py` = server; antar node juga client-server; node juga client bagi MySQL |
| TCP vs UDP | HTTP berjalan di atas **TCP** (andal, berurutan), cocok untuk transaksi stok. UDP tidak dipakai karena data bisa hilang. Koneksi ke MySQL juga TCP (port 3306) |
| Socket & port | Tiap node listen di socket port 5001 / 5002; MySQL di port 3306 |
| Proses & thread | Tiap node = satu proses, melayani request dengan multithread (lihat nama thread di log), ditambah thread `outbox-worker` untuk replikasi tertunda |
| Middleware | Lapisan API Flask + modul replikasi menyembunyikan lokasi data dari client (client cukup memanggil satu node) |
| DDBMS | Fragmentasi horizontal + replikasi penuh (tabel di atas) |
| Transaksi terdistribusi | Transfer stok memakai pola saga: kurangi stok lokal (PENDING), minta node tujuan menambah, lalu SELESAI atau dibatalkan dengan kompensasi |
| Konkurensi | Transaksi InnoDB + `UPDATE ... WHERE jumlah >= n` (kunci baris) mencegah stok minus saat banyak pembelian serentak |
| Toleransi kegagalan | Node mati: node lain tetap melayani, cek stok menandai "offline", replikasi menunggu di outbox |
| Cloud computing | Konsep: node dan database bisa dipasang di server cloud (VPS) dengan MySQL terkelola; pada proyek ini dijalankan lokal |

## Skenario demo (untuk video 5-10 menit)

1. Start MySQL di XAMPP, jalankan dua node di dua terminal, buka dua tab (Cabang 1 dan Cabang 2). Tunjukkan indikator status node lain.
2. Buka phpMyAdmin: tunjukkan database `cabang1` dan `cabang2`, isi tabel (stok beda per cabang, barang sama).
3. Login `kasir1` di Cabang 1: lihat stok kedua cabang, lakukan penjualan, stok Cabang 1 turun, Cabang 2 tetap.
4. Login `admin`: tambah barang baru di Cabang 1, lalu cek Cabang 2 dan phpMyAdmin (replikasi).
5. Transfer barang Cabang 1 ke Cabang 2, tunjukkan stok dan tabel `transaksi` di kedua sisi.
6. Coba `kasir1` memakai fitur admin / transaksi di Cabang 2 (otorisasi ditolak).
7. Matikan Node 2 (Ctrl+C): Cabang 1 tetap jalan, status berubah offline, transfer dibatalkan.
8. Tambah barang saat Node 2 mati, nyalakan lagi, data tereplikasi otomatis.
9. Jalankan `python test_skenario.py` dan tunjukkan hasilnya.

## Keterbatasan (boleh ditulis di BAB V)

- Hanya dua node dan replikasi dua arah sederhana (last-write-wins), belum ada konsensus seperti Paxos/Raft.
- Jika node tujuan transfer sempat memproses tetapi balasannya hilang (timeout), stok bisa tidak sinkron; produksi butuh pengecekan status transfer.
- Kalau memakai satu XAMPP untuk dua database, kedua cabang berbagi satu server MySQL (titik kegagalan tunggal di sisi database). Dua laptop dengan XAMPP masing-masing menghilangkan keterbatasan ini.
- Lalu lintas memakai HTTP biasa, bukan HTTPS; untuk produksi wajib HTTPS dan server WSGI (gunicorn/waitress).
- Data stok tidak direplikasi, sehingga stok cabang yang mati tidak bisa dilihat dari cabang lain.
