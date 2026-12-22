import os
import sys
import tempfile

ROOT = tempfile.mkdtemp()
PORT, OF_PORT = 8811, 8812
os.environ.update(SD_OF_SITE=f"http://127.0.0.1:{OF_PORT}",
                  SD_OF_RULES=f"http://127.0.0.1:{OF_PORT}/alt.json http://127.0.0.1:{OF_PORT}/regel.json", SD_DEV="1", SD_ROOT=ROOT, SD_PACE="0", SD_API=f"http://127.0.0.1:{PORT}",
                  SD_WS=f"http://127.0.0.1:{PORT}/ws", SD_SITE=f"http://127.0.0.1:{PORT}")
sys.path[:0] = [os.path.join(os.path.dirname(__file__), "..", "site_downloader", "rootfs", "opt", "sd"),
                os.path.dirname(__file__)]
for d in ("media", "share", "data"):
    os.makedirs(os.path.join(ROOT, d), exist_ok=True)
