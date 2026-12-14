"""Per-job authenticated encryption for everything that leaves the machine (DECISIONS D24).

One fresh 256-bit key per job (`JobKey.generate`). The client seals the job payload with it, the
handler on the provider opens it in memory, runs the task and seals the result with the same
key before it leaves the container. Anything a provider stores or logs is therefore ciphertext.

Primitive: AES-256-GCM from the `cryptography` package (no home-made primitives). Sealed format:

    MAGIC (6 bytes, b"THKRS1") | direction (1 byte) | nonce (12 random bytes) | ciphertext + tag

The associated data binds the ciphertext to its direction and request id, so a payload cannot be
replayed as a result, nor a result from one request accepted for another. A wrong key, a changed
byte anywhere, a different request id or direction: `open_sealed` raises `SealError` and returns
nothing (fails closed). Each key seals at most a handful of messages, each with a fresh random
nonce, far inside AES-GCM's limits.

`JobKey` never shows its bytes in `repr`/`str`, refuses to be pickled, and has to be read
explicitly with `reveal()`; keep it in memory only and never log or store it.
"""

from __future__ import annotations

import os
from typing import NoReturn

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"THKRS1"
KEY_BYTES = 32
NONCE_BYTES = 12
TAG_BYTES = 16
DIRECTIONS = {"job": b"J", "result": b"R"}
HEADER_BYTES = len(MAGIC) + 1 + NONCE_BYTES


class SealError(Exception):
    """A sealed blob could not be opened: wrong key, tampered, truncated or misdirected.

    The message never contains key or payload bytes."""


class JobKey:
    """A per-job symmetric key. The bytes are only reachable through `reveal()`."""

    __slots__ = ("_k",)

    def __init__(self, raw: bytes) -> None:
        if not isinstance(raw, bytes | bytearray) or len(raw) != KEY_BYTES:
            raise ValueError(f"a job key is {KEY_BYTES} bytes")
        self._k = bytes(raw)

    @classmethod
    def generate(cls) -> JobKey:
        return cls(AESGCM.generate_key(bit_length=KEY_BYTES * 8))

    def reveal(self) -> bytes:
        """The raw key, for sending inside the TLS request body. Never log or store it."""
        return self._k

    def __repr__(self) -> str:
        return "JobKey(<redacted>)"

    __str__ = __repr__

    def __reduce__(self) -> NoReturn:
        raise TypeError("a JobKey must not be pickled or stored")

    def __eq__(self, other: object) -> bool:
        return isinstance(other, JobKey) and other._k == self._k

    def __hash__(self) -> int:
        return hash(("JobKey", id(self)))


def _aad(direction: str, request_id: str) -> bytes:
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be one of {sorted(DIRECTIONS)}")
    return MAGIC + DIRECTIONS[direction] + request_id.encode("ascii")


def seal(key: JobKey, plaintext: bytes, *, direction: str, request_id: str) -> bytes:
    """Encrypt and authenticate `plaintext` for `direction` ("job" or "result")."""
    nonce = os.urandom(NONCE_BYTES)
    ct = AESGCM(key.reveal()).encrypt(nonce, plaintext, _aad(direction, request_id))
    return MAGIC + DIRECTIONS[direction] + nonce + ct


def open_sealed(key: JobKey, sealed: bytes, *, direction: str, request_id: str) -> bytes:
    """Decrypt a blob made by `seal`. Raises `SealError` on any mismatch; never returns partial
    plaintext."""
    if len(sealed) < HEADER_BYTES + TAG_BYTES or not sealed.startswith(MAGIC):
        raise SealError("not a sealed Thunkin payload (bad header or too short)")
    if sealed[len(MAGIC) : len(MAGIC) + 1] != DIRECTIONS.get(direction):
        raise SealError(f"sealed payload is not a {direction!r} message")
    nonce = sealed[len(MAGIC) + 1 : HEADER_BYTES]
    try:
        return AESGCM(key.reveal()).decrypt(
            nonce, sealed[HEADER_BYTES:], _aad(direction, request_id)
        )
    except InvalidTag:
        raise SealError(
            "sealed payload failed authentication (wrong key, wrong request or tampered)"
        ) from None
