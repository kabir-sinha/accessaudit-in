"""Tracked PNG files carry only the chunks needed to display them: no text, provenance or other metadata."""
import struct
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = {"IHDR", "PLTE", "tRNS", "IDAT", "IEND", "gAMA", "sRGB", "iCCP", "pHYs"}


def chunk_types(data: bytes) -> list[str]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG file"
    types, i = [], 8
    while i < len(data):
        (length,) = struct.unpack(">I", data[i:i + 4])
        types.append(data[i + 4:i + 8].decode("latin-1"))
        i += 12 + length
    return types


def test_chunk_reader_finds_a_text_chunk():
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + b"\0\0\0\0"
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", b"\0" * 13) + chunk(b"tEXt", b"k\0v") + chunk(b"IEND", b"")
    assert chunk_types(png) == ["IHDR", "tEXt", "IEND"]


def test_every_tracked_png_has_only_display_chunks():
    files = subprocess.run(["git", "ls-files", "*.png"], cwd=ROOT, capture_output=True, text=True,
                           check=True).stdout.split()
    assert files, "no tracked PNG files found"
    extra = {f: sorted(set(chunk_types((ROOT / f).read_bytes())) - ALLOWED) for f in files}
    assert not {f: t for f, t in extra.items() if t}, "PNG files with metadata chunks"
