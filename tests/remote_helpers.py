"""Helpers for the remote-layer tests: synthetic layers and a plaintext scanner."""

import base64
from pathlib import Path

import numpy as np

PROMPT = "age this character by thirty years, zebra-quartz-7731"  # a marker no cipher contains
W, H = 96, 64


def make_layers(frames=range(10, 16), *, seed=0, shadow=False, empty=()):
    """Full-frame RGBA layers in the `make_layer` convention (RGB zero where alpha is zero)."""
    rng = np.random.default_rng(seed)
    char, shad = {}, {}
    for k, f in enumerate(frames):
        a = np.zeros((H, W, 4), np.uint8)
        if f not in empty:
            y0, x0 = 8 + k, 20 + 2 * k
            m = np.zeros((H, W), bool)
            m[y0 : y0 + 30, x0 : x0 + 18] = True
            m[y0 + 3, x0 + 4 : x0 + 9] = False  # a hole inside the bbox
            a[m, :3] = rng.integers(0, 256, (int(m.sum()), 3), dtype=np.uint8)
            a[m, 3] = 255
        char[f] = a
        s = np.zeros((H, W, 4), np.uint8)
        if shadow and f not in empty:
            s[50:56, 10 + k : 50 + k, :3] = 30
            s[50:56, 10 + k : 50 + k, 3] = 255
        shad[f] = s
    return char, shad


def secret_markers(key_bytes=None, prompt=PROMPT):
    """Byte strings that must never appear on the provider side, in cache metadata or logs."""
    marks = [b"\x89PNG", b"IHDR", b"IDAT", prompt.encode(), prompt.split(",")[-1].strip().encode()]
    if key_bytes is not None:
        marks += [
            key_bytes,
            key_bytes.hex().encode(),
            key_bytes.hex().upper().encode(),
            base64.b64encode(key_bytes),
            base64.urlsafe_b64encode(key_bytes),
        ]
    return marks


def scan(paths, markers):
    """Return [(path, marker)] for every marker found in any file under `paths`."""
    hits = []
    for root in paths:
        root = Path(root)
        files = [root] if root.is_file() else [p for p in root.rglob("*") if p.is_file()]
        for p in files:
            data = p.read_bytes()
            hits += [(str(p), m) for m in markers if m in data]
    return hits
