# thunkin.remote: remote GPU execution layer

Runs the heavy step of a stage on a cloud GPU while everything else stays local. It moves
data and runs jobs; it does not choose or tune a generative model (WP-11 does).

## Architecture

```
stage (e.g. transform backend remote_identity, WP-11 regenerate)
   │  builds RemoteJob{task, model_ref, inputs, params, seed}       job.py
   ▼
run_remote(job, provider, max_usd=, poll_s=, timeout_s=, on_progress=)   runner.py
   ├─ content hash ──► cache hit? ──► return $THUNKIN_CACHE/remote/<hash>/   cache.py
   ├─ provider.estimate(job) ──► refuse (UserInputError) above max_usd
   ├─ pack_job ──► seal (fresh per-job key, AES-256-GCM) ──► SealedJob      crypto.py
   ├─ provider.submit / status (poll with backoff) / fetch / cancel          provider.py
   │     transient failure → resubmit (bounded); timeout or Ctrl-C → cancel
   ├─ open the sealed result in memory ──► outputs into a staging dir ──► atomic move
   └─ logs/remote.json entry keyed by the job hash
                         │
provider side            ▼
handler.handle_sealed: open in memory → tasks.run_task → seal the result          handler.py
   fake:  subprocess  python -m thunkin.remote.fake_worker  (key on stdin)        fake.py
   modal: Modal Server python -m thunkin.remote.server (key in the TLS body)      server.py
```

Stages never call a provider directly: they build a `RemoteJob` and call `run_remote`. That is
what keeps providers swappable.

| File | What |
|---|---|
| `job.py` | `RemoteJob`, the content hash, job and result envelopes, job spec files |
| `crypto.py` | `JobKey`, `seal`, `open_sealed` (AES-256-GCM from the `cryptography` package) |
| `archive.py` | deterministic, size-bounded zip used by every envelope |
| `payload.py` | pack a shot's cropped layers (+ optional masks, skeleton); unpack to full-frame layers |
| `tasks.py` | the task table shared by every provider: `identity_layer`, `upscale2x`, `echo_bytes` |
| `handler.py` | the provider-side handler and the request wire format |
| `provider.py` | the `Provider` protocol, `Estimate`, `JobStatus`, errors |
| `runner.py` | `run_remote` |
| `cache.py` | result cache and in-flight records |
| `config.py` | defaults, config file, environment overrides |
| `fake.py`, `fake_worker.py` | the `fake` provider (CI) |
| `server.py` | the stdlib HTTP handler that runs in the GPU container |
| `modal_settings.py` | regions, GPU, prices, limits shared by deployment and client |
| `modal_provider.py` | the `modal` provider (no `modal` import unless the URL must be looked up) |
| `modal_app.py` | the Modal deployment (imports `modal`; only for `modal deploy`) |
| `transform.py` | `RemoteShotTransform` base and the `remote_identity` transform backend |

### Job model and content hash

`RemoteJob(task, model_ref, inputs={name: Path | bytes | JSON}, params, seed, units)`.
`content_hash()` is SHA-256 over a canonical description of the task **and its implementation
version** (`TaskSpec.version`), `model_ref`, every param, the seed and the SHA-256 of every
input's bytes. Same inputs → same hash; any changed byte, param, seed, model reference or task
version → new hash. `units` (frames) only feeds the estimate and is not hashed. Bump a task's
`version` whenever its output for the same input changes.

### Provider protocol

```python
class Provider(Protocol):
    name: str
    def estimate(self, job: RemoteJob) -> Estimate: ...        # local, no network
    def submit(self, sealed: SealedJob) -> JobHandle: ...
    def status(self, handle: JobHandle) -> JobStatus: ...      # queued|running|done|failed
    def fetch(self, handle: JobHandle, dest_dir: Path) -> Path: ...   # dest_dir/result.sealed
    def cancel(self, handle: JobHandle) -> None: ...
```

A provider only ever handles ciphertext, a random request id and the per-job key it must pass
to its handler. It never sees the task name, params, inputs or the content hash. `JobStatus`
reports queue time, cold start (part of the queue time) and run time separately, plus a cost
with its source.

### Cache

`$THUNKIN_CACHE/remote/<hash>/outputs/<name>` plus `job.json` (provider, task, model
reference, seed, the *names* of params and inputs, timings, sizes, estimate, cost, device). A
cached job is never resubmitted (re-running costs nothing). Entries are built in a temp sibling
and renamed into place. In-flight jobs: `$THUNKIN_CACHE/remote/inflight/<hash>.json`. Cached
outputs are plaintext on your own disk, like the rest of a project; the sealed result is not
kept.

## Privacy design (DECISIONS D24)

**What leaves the machine.** Only what a task needs: the character crops (each frame cut to the
bounding box of its alpha, so never the full frame, the plate or the background), the shadow
crops when the shot has a shadow, and, when a task asks for them, mask crops, the WP-09
skeleton for those frames, a reference image and the prompt text. `identity_layer` sends the
character and shadow crops only. Measured on F04 (72 frames, 640x360): 0.93 MB sealed upload
against 21 MB of source frames.

**How it is encrypted.** Every job gets a fresh 256-bit key (`JobKey.generate`, from the
`cryptography` package's AES-GCM). The job envelope is sealed with AES-256-GCM, a random
96-bit nonce and associated data binding it to its direction ("job"/"result") and a random
request id, so a payload cannot be replayed as a result or a result accepted for another
request. The handler opens it in memory, runs the task and seals the result (including any
error text) with the same key before it leaves the container. A wrong key, a changed byte, a
truncated blob, another request id or the wrong direction raises `SealError`: nothing is
returned and nothing is cached (fail closed). Tests flip bytes in every part of the blob.

**Where the key goes.** Only into the request body sent over TLS (`handler.encode_request`:
magic | key | request id | ciphertext); for the fake provider, into the worker's stdin. Never
into argv, environment variables, files, headers, logs, the cache or `repr` (`JobKey` prints
`<redacted>` and refuses to be pickled). Python cannot guarantee that freed memory is wiped;
the key lives only as long as the job.

**Where it runs (Modal).** As a Modal **Server**, not a Function. Modal keeps Function inputs
and outputs for up to 7 days and stores payloads over 2 MiB and spawned payloads in the US;
Server request and response bodies are proxied to the container and never written to disk
("zero data retention" in Modal's security docs, 2026-12-14). Containers are pinned to
compute region `eu` (EEA, 1.15x price) and requests routed through `eu-west` (Dublin). Proxy
token authentication stays on.

**What Modal retains.** Request and response bodies: not stored. Container logs (1 day on the
Starter plan, in the US): the handler writes only "listening", status codes and durations;
no bodies, request ids, params or keys. Model weights for future tasks live in the image or a
volume (public weights; US storage acceptable per D24). Usage metrics and billing records:
yes, as for any account. Modal is a US company: pinning limits where data sits, not which law
can reach the company; the encryption is what protects anything stored. Plaintext exists only
in the container's memory during a job.

**What is not protected.** Modal could in principle read a job in the container's memory while
it runs (the key is there by necessity); sizes and timings of jobs are visible to Modal.

Tests that hold this: `tests/unit/test_remote_crypto.py` (fail closed),
`tests/unit/test_remote_runner.py::test_nothing_on_the_provider_side_in_cache_metadata_or_logs_is_plaintext`
(scans the provider's storage, `job.json`, `logs/` and captured log records for PNG
signatures, the prompt and the key in raw, hex and base64 form),
`tests/unit/test_remote_modal.py` (only ciphertext and the proxy token on the wire; the key is
not in any header; the deployment is a Server in `eu`/`eu-west`).

## Providers

| Provider | Where | Needs | CI |
|---|---|---|---|
| `fake` | local subprocess, fake cost (`usd_per_s`), artificial queue and run delay; modes `ok`, `error`, `transient`, `hang`, `tamper`, `crash` | nothing | yes |
| `modal` | Modal Server, GPU `L4`, compute `eu`, routing `eu-west` | `pip install -e ".[remote-modal]"` (only to deploy or to look up the URL), a deployed server, `MODAL_PROXY_TOKEN_ID` / `MODAL_PROXY_TOKEN_SECRET`, optionally `THUNKIN_MODAL_URL` | mocked only |

`thunkin remote providers` shows which are usable here (no network).

### Deploying the Modal server

Needs a Modal account token (`modal token new`, or `MODAL_TOKEN_ID`/`MODAL_TOKEN_SECRET` from the
environment's credential store) and a proxy token for requests:

```
pip install -e ".[remote-modal]"
modal deploy -m thunkin.remote.modal_app           # app thunkin-remote, server ThunkinJobServer
modal workspace proxy-tokens create                # gives wk-... / ws-...; store them as
                                                   # MODAL_PROXY_TOKEN_ID / MODAL_PROXY_TOKEN_SECRET
export THUNKIN_MODAL_URL=$(python -c "import modal; print(modal.Server.from_name('thunkin-remote', 'ThunkinJobServer').get_url())")
thunkin remote providers                           # modal: configured
```

Redeploy after changing anything in `thunkin/remote/` that the handler uses (task versions are
checked: a client newer than the handler gets "version mismatch; redeploy").

## Cost controls

- **Estimate and cap.** Every job is estimated locally first; above `max_usd` it is refused
  before anything is sent. Default $2 per job; `--max-usd` on `thunkin run` and `thunkin
  remote run/estimate`, `THUNKIN_MAX_USD`, or `remote.max_usd` in the config file
  (`$THUNKIN_CONFIG` or `~/.config/thunkin/config.json`).
- Modal estimate = (assumed cold start 60 s + task estimate + 30 s idle scale-down) x (GPU +
  2 cores + 8 GiB at Modal's published per-second prices) x 1.15 region multiplier. The cold
  start figure is an assumption until measured live.
- **Reported cost** for Modal is computed from measured timings (cold start + request + idle
  window) and the same rates: it is an estimate, not Modal's bill. Check the Modal dashboard
  for the real charge. A reported cost above the cap is logged as a warning.
- **Caching.** Identical jobs are never paid for twice.
- **Deployment limits.** At most 2 containers, one job per container, scale to zero after 30 s
  idle, and the handler process exits if one job runs longer than 30 minutes (Servers have no
  request timeout of their own).

## Adding a provider

1. Implement the `Provider` protocol in `thunkin/remote/<name>_provider.py`. Hand the
   `SealedJob`'s key to your handler only inside an encrypted transport (TLS body or stdin),
   never in a URL, header, file or log. Run `handler.handle_sealed` on the provider side (or the
   `server.py` HTTP process in a container).
2. Register it in `thunkin/remote/__init__.py` `PROVIDERS`; heavy client libraries go in an
   optional extra and are imported lazily.
3. Report `queue_s`, `cold_start_s`, `run_s` and `cost_usd` (with `cost_source`) in
   `JobStatus`; map failures to `transient` or not.
4. Test with the client mocked: only ciphertext on the wire, wrong key and tampering fail
   closed, region/retention settings applied. Never call the real service from CI.

## Adding a task

Add a `TaskSpec` to `tasks.TASKS` (pure function of the opened job; stdlib, numpy, Pillow or
torch only; no logging of content), give it a version, estimates and `needs_gpu`, and add its
packages to `modal_settings.IMAGE_PACKAGES` if new. Redeploy.

## Using it from a stage

```python
from thunkin.remote import get_provider
from thunkin.remote.job import RemoteJob
from thunkin.remote.payload import pack_layers, unpack_layers
from thunkin.remote.runner import run_remote

job = RemoteJob("identity_layer", "none", {"layers": pack_layers(char, shadow)}, units=n)
res = run_remote(job, get_provider("fake"), max_usd=2.0, logs_dir=project.logs_dir)
layers = unpack_layers(res.output("layers").read_bytes(), width=w, height=h, frames=frames)
```

Or as a transform: `thunkin run clip.mp4 proj --click ... --scale 1.0 --backends
transform=remote_identity --remote-provider fake`. A transform backend that has
`apply_shot(layers, shadows, context, *, logs_dir)` gets the whole shot in one call (one job per
shot); `RemoteShotTransform` does the packing, job and unpacking.

## Known limitations

- **Not run against Modal.** No Modal account here; the adapter and deployment are tested with
  `modal` and HTTP mocked and against the real handler on loopback only. Queue time, cold start,
  run time and cost on Modal are unmeasured.
- Unconfirmed against Modal's docs: the largest request body a Server accepts, whether idle
  timeouts in Modal's proxy cut very long synchronous requests, whether `L4` is offered in
  `eu`, the minimum `scaledown_window`, and the exact Server URL format. Payloads are kept small
  (crops) and the handler caps bodies at 256 MiB.
- `cancel` on Modal stops waiting and drops the result but cannot stop a job the container has
  started; it runs to the end (at most 30 minutes) and is billed.
- Status on Modal is coarse: `queued` while containers start (503) or are busy (429),
  `running` while the request is in flight; no per-frame progress.
- The whole shot is one job held in memory on both sides; long 1080p shots should be chunked
  (WP-11: chunk per N frames, each chunk its own hash).
- `remote_identity` takes only `--scale 1.0`; it exists to prove the round trip.
- Python cannot wipe key bytes from memory; keys live only for the job.
