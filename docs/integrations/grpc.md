# gRPC acceptance work — checklist entry 089

**Document class: MANUAL_DOCUMENTATION.** This page records the source,
licence, and version review plus the executed probe for checklist item
089 (gRPC, pillar 9: Interoperability, Standards & Tool Bridges).
It is the `source_license_evidence` named in
`docs/integrations/completed.json`; the executed numbers live in the
evidence bundle under `docs/progress/evidence/2026-12-12-113614/`.

## Pinned source and scope

- Upstream: <https://github.com/grpc/grpc> (the catalog
  `source_hint` `grpc/grpc` is correct). The Python distribution is
  `grpcio`.
- Licence: Apache-2.0 (GitHub API `license.spdx_id`, and the PyPI
  `License-Expression` of the pinned release). Copyright holder:
  The gRPC Authors (PyPI author metadata).
- Pinned version: **1.86.0**, the latest release at review time
  (GitHub release `v1.86.0`, published 2026-11-30; the tag points
  directly at commit `a7de7690dfd1a3d94cf77d36399b18f35cf94052`).
  There is no pin-vs-latest gap.
- Install artifact: PyPI wheel for this platform
  `grpcio-1.86.0-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.whl`
  (7,390,409 bytes, sha256
  `89c611fed8c28cc7963d92ce5364f4f380c8928186db90b636046aa52944cd5c`),
  verified against PyPI metadata and the downloaded file. The sdist
  `grpcio-1.86.0.tar.gz` (14,358,146 bytes, sha256
  `2abff0d9fc4ddf18b9cc5ad9c6464065eadd8166dbf752ca8321f69932173975`)
  is recorded for completeness; no C++ core was compiled.
- Isolated install: pip into `$HOME/.cache/textlayout-grpc/venv`
  (TMPDIR under the same prefix; `/tmp` is a 512M tmpfs), resolving
  typing_extensions 4.16.0. The freeze is in
  `docs/progress/evidence/2026-12-12-113614/grpc-install.json`.
  No system paths were modified and no gRPC code is vendored.
- Attribution: `external_tools/registry.toml` (id `grpc`) and the
  generated `THIRD_PARTY_NOTICES.md`.
- Probe registration: `src/textlayout/integrations/inventory.py`
  `_spec(89, modules=("grpc",))` — a python-only probe; doctor
  reports `MISSING` before install and `FOUND` after. The plugin
  manifest is `docs/integrations/plugins/089-grpc.json`.

Scope is one deterministic RPC surface: a generic-handler server
(no protoc codegen) for service `textlayout.probe.Probe` with
unary-unary methods `Notch` (21 float64 frequencies 5.9–6.1 GHz in,
21 float64 Lorentzian-notch S21 dB values out; f0 = 6.0 GHz,
Q = 10000, depth −20 dB) and `Echo` (100 sequential int64 round
trips of i², exact sum 328350), trailing-metadata propagation on
the Notch call, and an unknown-method call that must fail with
`UNIMPLEMENTED` — all over a unix-domain socket, with the retained
payload binary re-parsed by a stdlib struct reader.

## Facts found during this item

1. **Loopback TCP does not work on this machine for gRPC**: the
   egress proxy intercepts it and the HTTP/2 handshake fails
   (`Failed parsing HTTP/2 (Expected SETTINGS frame as the first
   frame, got frame type 101)`), even with `NO_PROXY` set and
   `grpc.enable_http_proxy=0`. The probe therefore uses a
   unix-domain socket in a short temporary directory (socket paths
   are length-limited), which works; TCP transport is in
   `remaining_scope`, not claimed.
2. The float64 frequency grid `5.9 + 0.01*i` is not exactly
   symmetric about 6.0 GHz, and `10*log10(0.01)` is
   −19.999999999999996, not −20.0. The minimum/symmetry gates are
   within 1e-12 dB (observed deviations 4e-15 / 9.6e-16 dB); the
   reply-vs-analytic error itself is exactly 0.0.
3. Generic handlers (`method_handlers_generic_handler` +
   `unary_unary_rpc_method_handler`) need no `.proto` file or
   codegen, and unknown methods return `StatusCode.UNIMPLEMENTED`
   from the core — both verified by the probe.
4. The shared evidence contract requires a positive tolerance, so
   the exact-integer echo-sum evidence states tolerance 1e-9 %
   with error exactly 0.

## Adapter

`src/textlayout/solvers/grpc_adapter.py` implements the
`SolverAdapter` protocol with lazy import: importing the adapter
never imports `grpc`, and the core works with the plugin absent
(`SKIPPED_SOLVER_ABSENT`). Discovery order is explicit path,
`TEXTLAYOUT_GRPC`, then the importable `grpc` package; the selected
installation is the one that executes.

`execute` starts the generic-handler server on a unix socket,
opens a channel with the HTTP proxy disabled, runs the Notch call
(with trailing-metadata check), the 100 Echo round trips, and the
unknown-method call, and judges 12 gates. The run record
(`grpc_run.json`) carries every frequency, S21 value, and echo
value, so `assess_grpc_run` recomputes all gates and rejects a
tampered flag, value, sum, or status. `verify` additionally
re-parses the retained payload binary and checks its sha256, so a
deleted or replaced artifact cannot mint `PHYSICS_VERIFIED`. The
socket directory is always cleaned up.

## Executed evidence (2026-12-12, Linux x86_64, Python 3.12.3)

Evidence bundle: `docs/progress/evidence/2026-12-12-113614/`
(canonical + repeat run records, retained payload binary, smoke
input, install record, reference comparison, platform record,
negative controls, and the independent `grpc-verify.py` re-reader).

- Notch reply max abs error vs analytic: **exactly 0.0 dB**;
  minimum −19.999999999999996 dB at index 10; trailing metadata
  `x-textlayout-probe: grpc` received.
- 100/100 Echo round trips exact; sum **328350**; echo payload
  sha256 `d6f9fed31f14ca4c8015422f6f93c431b66710dee165a4aebb712507977e2048`.
- Unknown method: `StatusCode.UNIMPLEMENTED`, as required.
- Retained payload 1,136 bytes, sha256
  `346cc015a7cdc0b1a4b6d31ad611f50293fd905525892cfca7e268a90df165e4`;
  all 12 gates pass; repeat run reproduces every number and the
  payload bytes exactly.
- Runtime 0.308 s canonical (adapter execute, including server
  start/stop), peak RSS 47.45 MB for the harness process.
- Six negative controls rejected: truncated payload, tampered gate
  flag, tampered S21 value, tampered echo value, tampered echo sum,
  tampered unknown-method status.
- Independent re-read (`grpc-verify.py`, stdlib only): all checks
  pass.

Platforms actually run: Linux (Ubuntu 24.04.5 LTS, x86_64) only.
macOS and Windows adapter execution is in `remaining_scope`, not
claimed (the live test also requires POSIX for the unix socket).

## Remaining scope

- TCP transport (blocked on this machine by the egress proxy; needs
  a host where loopback HTTP/2 is not intercepted) and TLS /
  channel credentials.
- Protobuf codegen services (.proto definitions, generated stubs,
  reflection, health checking).
- Streaming RPCs (client/server/bidirectional), interceptors,
  retries, deadlines beyond the fixed call timeout, and load
  balancing / name resolution.
- Payloads beyond the fixed notch sweep and echo sequence.
- macOS and Windows adapter execution.
- A CI job that installs grpcio from the manifest.
