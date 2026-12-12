# ZeroMQ (PyZMQ) acceptance work — checklist entry 090

**Document class: MANUAL_DOCUMENTATION.** This page records the source,
licence, and version review plus the executed probe for checklist item
090 (ZeroMQ, pillar 9: Interoperability, Standards & Tool Bridges).
It is the `source_license_evidence` named in
`docs/integrations/completed.json`; the executed numbers live in the
evidence bundle under `docs/progress/evidence/2026-12-12-113414/`.

## Pinned source and scope

- Upstream: <https://github.com/zeromq/pyzmq> (the catalog
  `source_hint` `zeromq/pyzmq` is correct).
- Licence: BSD-3-Clause for PyZMQ (GitHub API `license.spdx_id`, and
  the PyPI `License-Expression` of the pinned release); the bundled
  libzmq is MPL-2.0. Copyright holders: Brian E. Granger and
  Min Ragan-Kelley (PyPI author metadata; PyZMQ Contributors).
- Pinned version: **27.3.0**, the latest release at review time
  (GitHub release `v27.3.0`, published 2026-11-03; the tag points
  directly at commit `1043d5b115521f8a5e4078b9ecf3a9e194c8dab1`).
  There is no pin-vs-latest gap. The bundled libzmq reports
  `zmq.zmq_version() == "4.3.5"`.
- Install artifact: PyPI wheel for this platform
  `pyzmq-27.3.0-cp312-abi3-manylinux_2_26_x86_64.manylinux_2_28_x86_64.whl`
  (855,178 bytes, sha256
  `858fe25231e0fd8612da142efde019faa5ef63fa150a821a27870e791b38c798`),
  verified against PyPI metadata and the downloaded file. The sdist
  `pyzmq-27.3.0.tar.gz` (293,249 bytes, sha256
  `bbedb3d1d99babc625f1dd9d7438acefd442b36b75073fd6bc1ef7c0a4b96d56`)
  is recorded for completeness.
- Isolated install: pip into `$HOME/.cache/textlayout-pyzmq/venv`
  (TMPDIR under the same prefix; `/tmp` is a 512M tmpfs); PyZMQ has
  no Python dependencies. The freeze is in
  `docs/progress/evidence/2026-12-12-113414/pyzmq-install.json`.
  No system paths were modified and no PyZMQ/libzmq code is vendored.
- Attribution: `external_tools/registry.toml` (id `pyzmq`) and the
  generated `THIRD_PARTY_NOTICES.md`.
- Probe registration: `src/textlayout/integrations/inventory.py`
  `_spec(90, modules=("zmq",))` — a python-only probe; doctor
  reports `MISSING` before install and `FOUND` after. The plugin
  manifest is `docs/integrations/plugins/090-pyzmq.json`.

Scope is one deterministic messaging surface: a `zmq.REP` server
(thread of the same process) and a `zmq.REQ` client over
`inproc://textlayout-pyzmq-probe` exchange multipart messages —
(1) one 21-point Lorentzian notch sweep (5.9–6.1 GHz, f0 = 6.0 GHz,
Q = 10000, depth −20 dB) whose S21 reply is checked against the
analytic formula recomputed on the client side, and (2) 100
sequential echo round trips of the integers i² (i = 0..99) whose
exact sum (328350) and payload sha256 are predeclared. Multipart
framing and byte exactness are gated; the retained payload binary
is re-parsed with a stdlib struct reader.

## Facts found during this item

1. The float64 frequency grid `5.9 + 0.01*i` is not exactly
   symmetric about 6.0 GHz, and `10*log10(0.01)` is
   −19.999999999999996, not −20.0. The notch minimum gate is
   therefore "within 1e-12 dB of the −20 dB depth" (observed
   deviation 4e-15 dB) and the symmetry gate is within 1e-12 dB
   (observed 9.6e-16 dB); the reply-vs-analytic error itself is
   exactly 0.0 because both sides evaluate the same float64 formula.
2. With Q = 10000 the notch is far narrower than the 0.01 GHz grid
   step: adjacent points sit at −0.0039 dB. The sweep therefore
   tests framing and byte exactness more than curve shape; the
   analytic comparison is still exact at every point.
3. PyZMQ is already in `uv.lock` as a transitive dependency at
   27.1.0, so the exact-version gate makes the live test skip in CI
   (doctor still reports the module `FOUND` there) and run wherever
   the pinned 27.3.0 install is present.
4. The shared evidence contract requires a positive tolerance, so
   the exact-integer echo-sum evidence states tolerance 1e-9 %
   with error exactly 0.

## Adapter

`src/textlayout/solvers/pyzmq_adapter.py` implements the
`SolverAdapter` protocol with lazy import: importing the adapter
never imports `zmq`, and the core works with the plugin absent
(`SKIPPED_SOLVER_ABSENT`). Discovery order is explicit path,
`TEXTLAYOUT_PYZMQ`, then the importable `zmq` package; the selected
installation is the one that executes.

`execute` binds the REP server, connects the REQ client (10 s
receive timeout, zero linger), runs the notch request and the 100
echo round trips, and judges 12 gates (versions, exact frequencies,
S21 within 1e-12 dB, minimum/symmetry, echo count/values/sum/sha256,
multipart frame counts). The run record (`pyzmq_run.json`) carries
every frequency, S21 value, and echo value, so
`assess_pyzmq_run` recomputes all gates and rejects a tampered
flag, value, or sum. `verify` additionally re-parses the retained
payload binary and checks its sha256, so a deleted or replaced
artifact cannot mint `PHYSICS_VERIFIED`.

## Executed evidence (2026-12-12, Linux x86_64, Python 3.12.3)

Evidence bundle: `docs/progress/evidence/2026-12-12-113414/`
(canonical + repeat run records, retained payload binary, smoke
input, install record, reference comparison, platform record,
negative controls, and the independent `pyzmq-verify.py` re-reader).

- Notch reply max abs error vs analytic: **exactly 0.0 dB**;
  minimum −19.999999999999996 dB at index 10.
- 100/100 echo round trips exact; sum **328350**; echo payload
  sha256 `d6f9fed31f14ca4c8015422f6f93c431b66710dee165a4aebb712507977e2048`.
- Retained payload 1,136 bytes, sha256
  `346cc015a7cdc0b1a4b6d31ad611f50293fd905525892cfca7e268a90df165e4`;
  all 12 gates pass; repeat run reproduces every number and the
  payload bytes exactly.
- Runtime 0.093 s canonical (adapter execute), peak RSS 34.15 MB
  for the harness process.
- Six negative controls rejected: truncated payload, tampered gate
  flag, tampered S21 value, tampered echo value, tampered echo sum,
  tampered libzmq version.
- Independent re-read (`pyzmq-verify.py`, stdlib only): all checks
  pass.

Platforms actually run: Linux (Ubuntu 24.04.5 LTS, x86_64) only.
macOS and Windows adapter execution is in `remaining_scope`, not
claimed.

## Remaining scope

- Transports beyond `inproc://` (TCP, IPC, UDP, WebSocket) and
  cross-process / cross-machine messaging.
- Socket patterns beyond REQ/REP (PUB/SUB, PUSH/PULL,
  ROUTER/DEALER, PAIR, STREAM) and broker/device patterns.
- CURVE/ZAP security, heartbeats, and socket-option tuning beyond
  the receive timeout and linger used here.
- Payloads beyond the fixed notch sweep and echo sequence
  (streaming, large messages, backpressure behaviour).
- macOS and Windows adapter execution.
- A CI job that installs PyZMQ 27.3.0 from the manifest (CI's
  lockfile carries 27.1.0 transitively, so the live test skips).
