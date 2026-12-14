"""WP-10: per-job authenticated encryption fails closed."""

import pickle

import pytest

from thunkin.remote.crypto import HEADER_BYTES, JobKey, SealError, open_sealed, seal
from thunkin.remote.handler import WireError, decode_request, encode_request, handle_sealed
from thunkin.remote.job import RemoteJob, pack_job, unpack_result

RID = "0123456789abcdef0123456789abcdef"
DATA = b"\x89PNG plaintext frame bytes " * 50


def test_round_trip_and_ciphertext_hides_plaintext():
    k = JobKey.generate()
    s = seal(k, DATA, direction="job", request_id=RID)
    assert b"\x89PNG" not in s and b"plaintext" not in s
    assert open_sealed(k, s, direction="job", request_id=RID) == DATA
    # fresh nonce every time: same plaintext, different ciphertext
    assert seal(k, DATA, direction="job", request_id=RID) != s


def test_wrong_key_fails_closed():
    s = seal(JobKey.generate(), DATA, direction="job", request_id=RID)
    with pytest.raises(SealError):
        open_sealed(JobKey.generate(), s, direction="job", request_id=RID)


@pytest.mark.parametrize("pos", [0, 6, 7, HEADER_BYTES - 1, HEADER_BYTES, HEADER_BYTES + 100, -1])
def test_any_flipped_byte_fails_closed(pos):
    k = JobKey.generate()
    s = bytearray(seal(k, DATA, direction="job", request_id=RID))
    s[pos] ^= 0x01
    with pytest.raises(SealError):
        open_sealed(k, bytes(s), direction="job", request_id=RID)


def test_truncated_wrong_request_or_direction_fails_closed():
    k = JobKey.generate()
    s = seal(k, DATA, direction="job", request_id=RID)
    for bad in (s[:-1], s[:10], b"", s + b"x"):
        with pytest.raises(SealError):
            open_sealed(k, bad, direction="job", request_id=RID)
    with pytest.raises(SealError):
        open_sealed(k, s, direction="job", request_id=RID[::-1])
    with pytest.raises(SealError):  # a payload cannot be replayed as a result
        open_sealed(k, s, direction="result", request_id=RID)


def test_key_is_never_shown_or_pickled():
    k = JobKey.generate()
    assert k.reveal().hex() not in repr(k) and k.reveal().hex() not in str(k)
    assert "redacted" in repr(k)
    with pytest.raises(TypeError):
        pickle.dumps(k)
    with pytest.raises(ValueError):
        JobKey(b"short")


def test_handler_rejects_wrong_key_and_seals_task_errors():
    k = JobKey.generate()
    job = RemoteJob("echo_bytes", "none", {"a": b"abc"}, params={"prompt": "secret words"})
    sealed = seal(k, pack_job(job), direction="job", request_id=RID)
    with pytest.raises(SealError):
        handle_sealed(sealed, JobKey.generate(), RID)
    out, info = handle_sealed(sealed, k, RID)
    assert set(info) == {"run_s", "device"}
    res = unpack_result(open_sealed(k, out, direction="result", request_id=RID))
    assert res.ok and res.outputs == {"a": b"abc"}
    # a task error (its text may quote content) comes back sealed, never in clear
    bad = RemoteJob("identity_layer", "none", {"other": b"secret words"})
    out, _ = handle_sealed(seal(k, pack_job(bad), direction="job", request_id=RID), k, RID)
    assert b"layers" not in out and b"identity_layer" not in out
    res = unpack_result(open_sealed(k, out, direction="result", request_id=RID))
    assert not res.ok and "layers" in res.error


def test_wire_format_round_trip_and_rejects_garbage():
    k = JobKey.generate()
    body = encode_request(k, RID, b"sealed-bytes")
    k2, rid, sealed = decode_request(body)
    assert k2 == k and rid == RID and sealed == b"sealed-bytes"
    for bad in (b"", b"XXXXXX" + body[6:], body[:20]):
        with pytest.raises(WireError):
            decode_request(bad)
