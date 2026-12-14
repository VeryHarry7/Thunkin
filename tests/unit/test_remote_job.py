"""WP-10: content hash, envelopes, payload packing."""

import json

import numpy as np
import pytest
from remote_helpers import H, W, make_layers

from thunkin.errors import UserInputError
from thunkin.remote.archive import ArchiveError, read_archive, write_archive
from thunkin.remote.job import RemoteJob, pack_job, pack_result, unpack_job, unpack_result
from thunkin.remote.payload import (
    PayloadError,
    pack_layers,
    read_layers_archive,
    unpack_layers,
)


def job(**kw):
    base = {
        "task": "identity_layer",
        "model_ref": "none",
        "inputs": {"layers": b"abc" * 100, "prompt": "older"},
        "params": {"strength": 0.6, "steps": 20},
        "seed": 0,
    }
    base.update(kw)
    return RemoteJob(**base)


def test_hash_is_stable_and_independent_of_key_order_and_input_form(tmp_path):
    a = job()
    b = job(params={"steps": 20, "strength": 0.6})
    p = tmp_path / "layers.bin"
    p.write_bytes(b"abc" * 100)
    c = job(inputs={"prompt": "older", "layers": p})
    assert a.content_hash() == a.content_hash() == b.content_hash() == c.content_hash()
    assert len(a.content_hash()) == 64
    assert job(units=99).content_hash() == a.content_hash()  # units is an estimate hint only


@pytest.mark.parametrize(
    "change",
    [
        {"task": "echo_bytes"},
        {"model_ref": "other@2"},
        {"seed": 1},
        {"params": {"strength": 0.61, "steps": 20}},
        {"params": {"strength": 0.6, "steps": 20, "extra": None}},
        {"inputs": {"layers": b"abc" * 100, "prompt": "older "}},
        {"inputs": {"layers": b"abc" * 100}},
        {"inputs": {"layers": b"abc" * 99 + b"abd", "prompt": "older"}},
    ],
)
def test_any_change_gives_a_new_hash(change):
    assert job(**change).content_hash() != job().content_hash()


def test_every_single_byte_change_of_an_input_changes_the_hash():
    data = bytearray(b"\x00\x01\x02\x03" * 8)
    h0 = job(inputs={"layers": bytes(data)}).content_hash()
    seen = {h0}
    for i in range(len(data)):
        d = bytearray(data)
        d[i] ^= 0x80
        seen.add(job(inputs={"layers": bytes(d)}).content_hash())
    assert len(seen) == len(data) + 1


def test_task_version_is_hashed(monkeypatch):
    from dataclasses import replace

    from thunkin.remote import tasks

    h0 = job().content_hash()
    spec = tasks.TASKS["identity_layer"]
    monkeypatch.setitem(tasks.TASKS, "identity_layer", replace(spec, version="2"))
    assert job().content_hash() != h0


def test_bad_names_and_params_are_refused(tmp_path):
    with pytest.raises(UserInputError):
        RemoteJob("Bad Task", "none")
    with pytest.raises(UserInputError):
        RemoteJob("identity_layer", "none", {"../x": b""})
    with pytest.raises(UserInputError):
        RemoteJob("identity_layer", "none", params={"x": object()})
    with pytest.raises(UserInputError):
        RemoteJob("identity_layer", "none", {"a": tmp_path / "missing"}).content_hash()


def test_envelopes_round_trip_and_are_deterministic():
    j = job()
    a, b = pack_job(j), pack_job(job(params={"steps": 20, "strength": 0.6}))
    assert a == b
    u = unpack_job(a)
    assert u.task == "identity_layer" and u.params == {"strength": 0.6, "steps": 20}
    assert u.inputs == {"layers": b"abc" * 100, "prompt": "older"} and u.task_version == "1"
    r = unpack_result(pack_result({"layers": b"xyz"}, meta={"device": "cpu"}))
    assert r.ok and r.outputs == {"layers": b"xyz"} and r.meta == {"device": "cpu"}


def test_archive_refuses_unsafe_names():
    with pytest.raises(ArchiveError):
        write_archive({"../evil": b""})
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("/abs/path", b"x")
    with pytest.raises(ArchiveError):
        read_archive(buf.getvalue())
    with pytest.raises(ArchiveError):
        read_archive(b"not a zip")


def test_spec_file(tmp_path):
    (tmp_path / "l.zip").write_bytes(b"123")
    spec = {"task": "echo_bytes", "inputs": {"l": {"path": "l.zip"}, "p": {"json": [1, 2]}}}
    (tmp_path / "job.json").write_text(json.dumps(spec))
    j = RemoteJob.from_spec_file(tmp_path / "job.json")
    assert j.input_bytes() == {"l": ("bytes", b"123"), "p": ("json", b"[1,2]")}
    (tmp_path / "bad.json").write_text(json.dumps({"task": "x", "inputs": {"l": "l.zip"}}))
    with pytest.raises(UserInputError):
        RemoteJob.from_spec_file(tmp_path / "bad.json")


# ---- payload packing ----------------------------------------------------------------------------


def test_layers_round_trip_is_exact_and_sends_crops_only():
    char, shad = make_layers(shadow=True, empty=(12,))
    data = pack_layers(char, shad)
    meta, crops, members = read_layers_archive(data)
    assert meta["width"] == W and meta["height"] == H and meta["kinds"] == ["character", "shadow"]
    # crops only: every stored image is the alpha bounding box, never the full frame
    for per in crops.values():
        for crop, box in per.values():
            assert crop.shape[:2] == (box[3], box[2])
            assert crop.shape[0] * crop.shape[1] < W * H / 4
    assert crops["character"][12][1] == [0, 0, 1, 1]  # empty frame -> 1x1 at origin
    out = unpack_layers(data, width=W, height=H)
    for f in char:
        assert np.array_equal(out["character"][f], char[f])
        assert np.array_equal(out["shadow"][f], shad[f])
    assert pack_layers(char, shad) == data  # deterministic bytes, stable hash


def test_shadow_left_out_when_empty_and_masks_skeleton_optional():
    char, shad = make_layers()
    data = pack_layers(char, shad)
    meta, crops, members = read_layers_archive(data)
    assert meta["kinds"] == ["character"] and not any(n.startswith("mask/") for n in members)
    out = unpack_layers(data, width=W, height=H)
    assert all(not a.any() for a in out["shadow"].values())
    masks = {f: (a[..., 3] > 0).astype(np.uint8) * 255 for f, a in char.items()}
    cps = {"names": ["head_top"], "tracked": {"10": {"head_top": [1, 2, 1.0]}, "99": {}}}
    _, _, members = read_layers_archive(pack_layers(char, masks=masks, control_points=cps))
    assert sum(n.startswith("mask/") for n in members) == len(char)
    assert json.loads(members["control_points.json"])["tracked"] == {
        "10": {"head_top": [1, 2, 1.0]}
    }


def test_unpack_clips_boxes_past_the_frame_edge_and_checks_coverage():
    from thunkin.remote.payload import pack_crops

    crop = np.full((10, 10, 4), 200, np.uint8)
    data = pack_crops({"character": {5: (crop, [-4, H - 6, 10, 10])}}, width=W, height=H)
    out = unpack_layers(data, width=W, height=H)["character"][5]
    assert int(out[..., 3].sum()) == 200 * 6 * 6 and out[H - 6 :, :6, 3].all()
    with pytest.raises(PayloadError):
        unpack_layers(data, width=W, height=H, frames=[5, 6])


def test_upscale2x_task_cpu_path_and_gpu_requirement():
    from thunkin.remote.job import UnpackedJob
    from thunkin.remote.tasks import TaskError, run_task

    char, _ = make_layers(frames=[3, 4])
    data = pack_layers(char)

    def uj(params):
        return UnpackedJob("upscale2x", "1", "none", params, 0, {"layers": data})

    try:
        import torch

        has_cuda = torch.cuda.is_available()
    except ImportError:
        has_cuda = False
    if not has_cuda:
        with pytest.raises(TaskError, match="requires a CUDA GPU"):
            run_task(uj({}))
    outs, meta = run_task(uj({"require_gpu": False}))
    out = unpack_layers(outs["layers"], width=2 * W, height=2 * H)["character"]
    for f in char:
        src_alpha = char[f][..., 3] > 0
        up_alpha = out[f][..., 3] > 127
        # same silhouette at twice the size (within a pixel of resampling at the edges)
        assert abs(int(up_alpha.sum()) - 4 * int(src_alpha.sum())) < 0.1 * 4 * src_alpha.sum()
        assert up_alpha[::2, ::2].shape == src_alpha.shape
    assert meta["frames"] == 2
    with pytest.raises(TaskError, match="version mismatch"):
        run_task(UnpackedJob("upscale2x", "0", "none", {}, 0, {"layers": data}))
