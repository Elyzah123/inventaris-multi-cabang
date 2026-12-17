import shutil

LAMA_FLUSH = '''def flush_outbox():
    con = connect(NODE_ID)
    try:
        for r in con.execute("SELECT * FROM outbox ORDER BY id").fetchall():
            resp = call_peer("POST", "/internal/replicate",
                             json={"tabel": r["tabel"], "row": json.loads(r["payload"])})
            if resp is None or resp.status_code != 200:
                break  # node lain masih mati, urutan dijaga, coba lagi nanti
            con.execute("DELETE FROM outbox WHERE id=%s", (r["id"],))
            print(f"[{NAMA}] replikasi tertunda terkirim: {r['tabel']}", flush=True)
    finally:
        con.close()
'''

BARU_FLUSH = '''def flush_outbox():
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
'''

LAMA_TF = '''    if resp is None:
        alasan = f"{PEER_NAMA} tidak dapat dihubungi"
    else:
        try:
            alasan = resp.json().get("error", f"ditolak ({resp.status_code})")
        except ValueError:
            alasan = f"ditolak ({resp.status_code})"
'''

BARU_TF = '''    if resp is None:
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
'''

s = open("node.py", encoding="utf-8").read()
if "TERTUNDA" in s:
    raise SystemExit("node.py sudah berisi perubahan ini. Tidak ada yang diubah.")
if s.count(LAMA_FLUSH) != 1 or s.count(LAMA_TF) != 1:
    raise SystemExit("Bagian yang dicari tidak ditemukan di node.py (file Anda berbeda). Tidak ada yang diubah.")

shutil.copyfile("node.py", "node_cadangan2.py")
s = s.replace(LAMA_FLUSH, BARU_FLUSH).replace(LAMA_TF, BARU_TF)
open("node.py", "w", encoding="utf-8").write(s)
print("BERHASIL. Transfer ke cabang offline kini masuk antrean. Cadangan: node_cadangan2.py")