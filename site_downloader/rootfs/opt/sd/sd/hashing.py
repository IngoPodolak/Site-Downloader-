"""Prüfsummen und Dateinamen – kompatibel zu Fansly Downloader NG (…_id_123_hash2_abc.jpg)."""
import hashlib
import os
import re
from datetime import datetime

import numpy as np
from PIL import Image

Image.MAX_IMAGE_PIXELS = None
KINDS = {
    "image": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".avif", ".bmp"},
    "video": {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".ts"},
    "audio": {".mp3", ".m4a", ".aac", ".wav", ".ogg"},
}
ID_RE = re.compile(r"_(?:preview_)?id_(\d+)")
HASH_RE = re.compile(r"_hash2_([a-fA-F0-9]+)")


def kind_of(name):
    ext = os.path.splitext(name)[1].lower()
    return next((k for k, exts in KINDS.items() if ext in exts), None)


def media_id_of(name):
    m = ID_RE.search(name)
    return m.group(1) if m else None


def numbers_of(name):
    """Mögliche Kennungen in fremden Dateinamen wie „1234567890_9876543210.jpg“."""
    return re.findall(r"(?<!\d)\d{6,20}(?!\d)", os.path.splitext(os.path.basename(name))[0])


def hash_of_name(name):
    m = HASH_RE.search(name)
    return m.group(1).lower() if m else None


def _dct(n):
    k, x = np.arange(n)[:, None], np.arange(n)[None, :]
    return 2 * np.cos(np.pi * k * (2 * x + 1) / (2 * n))


_DCT64 = _dct(64)


def phash(path):
    """Gleiches Ergebnis wie imagehash.phash(img, hash_size=16)."""
    with Image.open(path) as img:
        px = np.asarray(img.convert("L").resize((64, 64), Image.Resampling.LANCZOS), dtype=float)
    low = (_DCT64 @ px @ _DCT64.T)[:16, :16]
    bits = (low > np.median(low)).flatten()
    return f"{int(''.join('1' if b else '0' for b in bits), 2):064x}"


def mp4_hash(path):
    """MD5 über alle MP4-Blöcke außer „moov“ und „free“; andere Formate vollständig."""
    md5 = hashlib.md5(usedforsecurity=False)
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        head = fh.read(8)
        fh.seek(0)
        if len(head) == 8 and head[4:8] == b"ftyp":
            pos = 0
            while pos + 8 <= size:
                fh.seek(pos)
                raw = fh.read(16)
                length, name = int.from_bytes(raw[:4], "big"), raw[4:8]
                if length == 1:
                    length = int.from_bytes(raw[8:16], "big")
                elif length == 0:
                    length = size - pos
                if length < 8:
                    break
                if name not in (b"moov", b"free"):
                    fh.seek(pos)
                    left = length
                    while left > 0:
                        chunk = fh.read(min(1 << 20, left))
                        if not chunk:
                            break
                        md5.update(chunk)
                        left -= len(chunk)
                pos += length
        else:
            while chunk := fh.read(1 << 20):
                md5.update(chunk)
    return md5.hexdigest()


def is_mp4(path):
    """OnlyFans liefert „GIFs“ als MP4; manche Programme speichern sie trotzdem mit der Endung .gif."""
    with open(path, "rb") as fh:
        return fh.read(8)[4:] == b"ftyp"


def digest(path, kind):
    return phash(path) if kind == "image" and not is_mp4(path) else mp4_hash(path)


def file_name(item, digest_=None):
    stamp = datetime.fromtimestamp(item.created).strftime("%Y-%m-%d_at_%H-%M")
    name = f"{stamp}_{'preview_id' if item.preview else 'id'}_{item.id}"
    if digest_:
        name += f"_hash2_{digest_}"
    return f"{name}.{item.ext}"
