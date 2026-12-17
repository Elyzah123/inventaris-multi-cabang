"""Siapkan database MySQL/MariaDB (XAMPP) untuk sistem inventaris.

Jalankan SATU KALI sebelum menjalankan node (MySQL di XAMPP harus sudah Start):

    python setup_db.py              # buat cabang1 dan cabang2
    python setup_db.py --node 2     # hanya cabang2 (misal di laptop kedua)
    python setup_db.py --reset      # hapus lalu buat ulang (kembali ke data awal)

Yang dibuat: database, akun terbatas (hak akses lewat GRANT), tabel, dan data awal.
Password root XAMPP bawaan kosong; kalau sudah diganti: set DB_ADMIN_PASSWORD.
"""
import argparse
import sys

import pymysql

import config
import db


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--node", type=int, choices=sorted(config.NODES), help="hanya node ini (default: semua)")
    ap.add_argument("--reset", action="store_true", help="hapus database lalu buat ulang")
    a = ap.parse_args()

    for n in ([a.node] if a.node else sorted(config.NODES)):
        try:
            db.setup(n, reset=a.reset)
        except pymysql.err.OperationalError as e:
            sys.exit(f"Gagal terhubung/login ke MySQL di {config.DB_HOST}:{config.DB_PORT} sebagai "
                     f"'{config.DB_ADMIN_USER}': {e}\n"
                     "Cek: (1) MySQL di XAMPP Control Panel sudah Start, "
                     "(2) password root benar (set DB_ADMIN_PASSWORD kalau ada), "
                     "(3) port MySQL (set DB_PORT kalau bukan 3306).")
        except pymysql.MySQLError as e:
            sys.exit(f"Setup node {n} gagal: {e}")
        print(f"OK  {config.NODES[n]['nama']}: database '{config.db_name(n)}', "
              f"akun '{config.db_user(n)}' (hak: SELECT/INSERT/UPDATE/DELETE)")
    print("\nSelesai. Lanjut: python run_all.py")


if __name__ == "__main__":
    main()
