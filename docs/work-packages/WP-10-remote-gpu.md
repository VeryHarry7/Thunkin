# WP-10 — Remote GPU execution layer

Phase 3 · Effort M · Risk Medium · GPU remote only · Depends on: WP-00, WP-06 · Unblocks: WP-11 · May start before M1 (DECISIONS D11, D22)

## Goal
Let a pipeline stage run its heavy step on a cloud GPU while everything else stays local. Build a provider-agnostic job layer with caching and cost control, a fake provider so CI never needs a GPU or credentials, and one real-provider adapter for Modal (DECISIONS D24). This package moves data and runs jobs; it does not choose or tune a generative model (that is WP-11).

## Read first
`DECISIONS.md` D2, D13, D14, D21, D22, D24; `ARCHITECTURE.md` §1–§2, §5, §8; `CONVENTIONS.md`; `docs/handoffs/WP-06.md`, `WP-07.md` (how stages are orchestrated and how `stage_state.json` decides what reruns); `thunkin/registry.py`.

## Deliverables
1. **Job model** `thunkin/remote/`:
   - `RemoteJob` spec: `{task, model_ref, inputs: {name: path_or_json}, params, seed}` plus a **content hash** over task, model_ref, params, seed and the bytes of every input. The hash is the cache key and the job's idempotency key.
   - `Provider` protocol: `estimate(job) -> {seconds, usd}`, `submit(job) -> handle`, `status(handle) -> queued|running|done|failed (+ progress, message)`, `fetch(handle, dest_dir)`, `cancel(handle)`.
   - Result cache under `$THUNKIN_CACHE/remote/<hash>/` (outputs plus a `job.json` with provider, timings, cost). A job whose hash is cached is never resubmitted.
2. **Runner** `run_remote(job, provider, *, max_usd, poll_s, timeout_s, on_progress)`: estimate, refuse with `UserInputError` if over `max_usd`, submit, poll with backoff, fetch into a temp dir and move into the cache atomically, retry transient failures (bounded), cancel on Ctrl-C or timeout. Writes a stage log entry (`StageLog`) with provider, job hash, wall time, queue time, reported cost.
3. **Payload packing**: helpers that pack a shot's cropped character frames, masks and optional skeleton (WP-09 `control_points.json`) into a compact archive (PNG frames, JSON), and unpack returned RGBA frames into `Project` contract paths (`edits/<id>/transformed/character/` as full-frame layers via `Project.write_full_layers`). Keep payloads small: send crops, not full frames.
4. **Fake provider** `fake`: runs a registered local Python function in a subprocess with an artificial delay, reports a fake cost, and can be told to fail or time out. All CI tests use it. Include one fake task, `identity_layer`, that returns the input crops unchanged, so the round trip is testable end to end (pack → submit → fetch → unpack → composite → render) and must reproduce the WP-06 composite exactly.
5. **Real-provider adapter: Modal (D24)**, after the lead adds the Modal token through the environment's credential store. Follow D24 exactly: EU-pinned container and routing regions; the handler is a Modal Server/Endpoint (zero retention), not a Function carrying frame payloads; per-job client-side authenticated encryption of every payload and result, key only in the TLS request and never logged; no frame data, prompts or keys in logs. Add tests (with the fake provider) that the payload on the wire and anything written remotely is ciphertext, and that a wrong key fails closed. Otherwise: a container image or endpoint definition for running a Python handler on the provider's GPU, and an adapter implementing `Provider`. Verify with the `identity_layer` task and one trivial GPU task (e.g. an image upscale) on a 2-second clip; report real queue time, run time and cost. Never commit credentials; read them from the environment.
6. CLI: `thunkin remote providers`, `thunkin remote estimate <job.json>`, `thunkin remote status <hash>`, `thunkin remote cache list|clear`. Global `--max-usd` default (e.g. $2 per job) in config; overridable per run.
7. Tests: content-hash stability (same inputs → same hash; any byte change → new hash); cache hit skips submit; cost cap refuses; retry and timeout paths; cancel; the identity round trip through `thunkin run` with a remote-identity transform reproduces the local composite bit-for-bit.
8. README: architecture, the privacy design (D24: what leaves the machine, encrypted how, where it runs, what Modal retains), how to add a provider, cost controls, what is sent off the machine (character crops, masks, skeleton, prompt text — never the full clip unless a task needs it).

## Acceptance
- CI green with the fake provider only; no network access needed.
- With a real provider (once chosen): identity round trip on a 2 s clip reproduces the local result; trivial GPU task succeeds; measured queue/run time and cost recorded in the handoff.

## Notes and traps
- Do not let any stage call a provider directly. Stages build a `RemoteJob` and call `run_remote`; this is what keeps providers swappable.
- Content hashing must include the model reference and every parameter, or the cache will return stale results after a model change.
- Upload size dominates latency for short jobs. Measure it and report it.
- Cold starts on serverless GPUs can take minutes. Report them separately from run time; don't hide them in averages.
