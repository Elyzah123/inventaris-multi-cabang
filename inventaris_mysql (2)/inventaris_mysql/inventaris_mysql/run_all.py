"""Jalankan kedua node sekaligus di satu laptop. Tekan Ctrl+C untuk berhenti."""
import os
import subprocess
import sys
import time

import config

here = os.path.dirname(os.path.abspath(__file__))
procs = [subprocess.Popen([sys.executable, os.path.join(here, "node.py"), str(n)], cwd=here) for n in config.NODES]

time.sleep(1.5)
print("\nBuka di browser (dua tab = dua client):")
for n, info in config.NODES.items():
    print(f"  {info['nama']}: http://127.0.0.1:{info['port']}")
print("Login: admin/admin123, kasir1/kasir123 (Cabang 1), kasir2/kasir123 (Cabang 2)\n")

try:
    while all(p.poll() is None for p in procs):
        time.sleep(1)
except KeyboardInterrupt:
    pass
finally:
    for p in procs:
        p.terminate()
