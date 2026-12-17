import shutil

LAMA_A = '''@app.get("/transaksi")
@auth_required()
def daftar_transaksi():
    rows = get_db().execute(
        "SELECT ref,kode,jenis,jumlah,status,username,waktu FROM transaksi ORDER BY id DESC LIMIT 50").fetchall()
    return jsonify(cabang_id=NODE_ID, nama=NAMA, items=list(rows))
'''

BARU_A = '''def transaksi_payload(con):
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
'''

LAMA_B = '''@app.get("/internal/stok")
@node_required
def internal_stok():
    return jsonify(stok_payload(get_db()))
'''

BARU_B = LAMA_B + '''

@app.get("/internal/transaksi")
@node_required
def internal_transaksi():
    return jsonify(transaksi_payload(get_db()))
'''

s = open("node.py", encoding="utf-8").read()
if "internal_transaksi" in s:
    raise SystemExit("node.py sudah berisi perubahan ini. Tidak ada yang diubah.")
if s.count(LAMA_A) != 1 or s.count(LAMA_B) != 1:
    raise SystemExit("Bagian yang dicari tidak ditemukan di node.py (file Anda berbeda). Tidak ada yang diubah.")

shutil.copyfile("node.py", "node_cadangan.py")
s = s.replace(LAMA_A, BARU_A).replace(LAMA_B, BARU_B)
open("node.py", "w", encoding="utf-8").write(s)
print("BERHASIL. node.py sudah diperbarui. Cadangan: node_cadangan.py")