# Docker build baseline

**Status:** baseline defined, successful-build evidence **not yet recorded**.
This page names the baseline build, lists only the solver versions actually
pinned in the repository, and records the QEMU workaround as it exists in
the tree today. See issue #13.

## Baseline build

The baseline is the **root `Dockerfile`** (multi-stage, `builder` +
`runtime`), built from a clean checkout with solvers enabled:

```sh
docker build -t textlayout:full .
```

This is the image the `compose.yaml` `api` / `doctor` / `cli` services
build (`dockerfile: Dockerfile`, `WITH_SOLVERS: "1"`, image
`textlayout:full`), and the image the 2026-11-18 commit `e0aac13`
("build and verify unified full-stack solvers toolchain") refers to.

The `docker-bake.hcl` **default group** (`core`, from
`docker/core.Dockerfile`) is the minimal baseline only — it does not
contain the solver toolchain. The `solver-stack` bake group (`core`,
`palace`, `openems`, `klayout`, `josephson`, `josim`, `paraview`) builds
per-solver identity images from `docker/*.Dockerfile`; those images record
tool identity only and do not execute solvers (their
`tool-identity.json` says `identity_recorded_not_solver_executed`).

Build evidence still missing (issue #13): no CI job builds this image,
and no successful-build record (command + commit SHA + date) is on file.
The first green build of the baseline command above, with its SHA and
date recorded here, is what closes that gap. Do not claim the baseline is
verified until that record exists.

## Pinned solver versions (only what is in the repo)

Root `Dockerfile` (`ARG` defaults at the top of the file):

| Solver | Pin in repo | How it is verified at build time |
| --- | --- | --- |
| Palace | Version `0.17.0`, commit `12d8069afb5aa9e169a17e303d735e120968e9f2` (`PALACE_VERSION`, `PALACE_COMMIT`) | `git fetch --depth 1 origin "$PALACE_COMMIT"` then `test "$(git rev-parse HEAD)" = "$PALACE_COMMIT"`; build aborts otherwise |
| openEMS | Tag `v0.0.36` (`--branch v0.0.36` clone) **and** commit `5f36e7f3a2367123f00999491a069aed50c6f244` (`OPENEMS_COMMIT`) | `test "$(git -C openEMS rev-parse HEAD)" = "$OPENEMS_COMMIT"` after checkout |
| CSXCAD | Version `v0.6.3` — **shim, not a build**: the Dockerfile writes a shell script named `AppCSXCAD` that prints `CSXCAD version v0.6.3` for `--version`/`-v` | None; the real CSXCAD comes from the openEMS build, the shim only answers version probes |
| JoSIM | Release `v2.7` tarball `JoSIM-v2.7-linux-x64-rhel7.tar.gz`, sha256 `3ff325ba8884fa9f58b7a2bb2c993b17c60fa51b37e31d2f635361a6bdbc7de1` | `sha256sum -c -` before extraction |
| Gmsh | Version `4.15.2` tarball `gmsh-4.15.2-Linux64.tgz` | Vendor checksum file `gmsh-4.15.2-Linux64.tgz.sha256` is downloaded from gmsh.info at build time and checked with `sha256sum -c`. **No literal sha256 value is recorded in the repository** — the value is fetched, not pinned. |
| FastHenry2 | **Not pinned.** Cloned from default branch; `FASTHENRY_COMMIT` defaults to empty ("track the default branch"); resolved SHA is recorded in `install.json` at build time. Built with `-fcommon -m64` (see commit `d0e0def7`, issue #13). | Resolved SHA recorded in `/opt/textlayout-tools/install.json` |
| FasterCap | **Not pinned.** Cloned from default branch; `FASTERCAP_COMMIT` defaults to empty; resolved SHA is recorded in `install.json` at build time. Headless build (`-DFASTFIELDSOLVERS_HEADLESS=ON`). | Resolved SHA recorded in `/opt/textlayout-tools/install.json` |
| Base image | `ubuntu:24.04`, `--platform=linux/amd64` (both stages) | — |
| arpack | `arpackng` shim pinned to version `3.9.1` in a locally written `arpackng-config.cmake` (system `libarpack`/`libparpack`, not a source build) | — |

Per-solver bake images (`docker/*.Dockerfile`) pin the same values where
they exist: `docker/openems.Dockerfile` repeats `OPENEMS_COMMIT`
`5f36e7f3a2367123f00999491a069aed50c6f244` with
`OPENEMS_SHA256`
`57389b04fc0613d266b2d8d73d87ecb8a5405ad124081f6e5b73987c6253f473`;
`docker/josim.Dockerfile` repeats JoSIM `v2.7` with commit
`02a34ee5e7a3a6952b21ccc726fbf7a6d5e2b224` and sha256
`900d763011bcaba3413d18d159514aab74ec69d319346bc8ca646dc75fc6e4eb`.

`WITH_SOLVERS=1` (the default) builds every native solver and **fails the
image if any one cannot be produced**. `WITH_SOLVERS=0` builds a
geometry/doctor-only image, honestly labelled `solvers=absent`. The build
fails if any expected solver binary is missing or not executable, and the
resolved commits are written to `/opt/textlayout-tools/install.json`
(schema `textlayout.container-install.v1`).

## QEMU concurrency workaround

Context (issue #13, 2026-11-15 commit history): at least 10 docker fix
commits in one day, including `66c2c63a` (`-j1` to avoid openEMS/Palace
build QEMU TCG concurrency segfaults) and `8799139c` (update_openEMS.sh
changed to "safe `-j2`", `--disable-hyp2mat` flag removed). The `-j2`
variant exists only in that commit history.

**What the current tree does — `-j1` everywhere:**

| Build step | Parallelism in the current `Dockerfile` |
| --- | --- |
| FasterCap | `cmake --build . -j1` |
| openEMS | `sed -i -E 's/make -j[0-9]+/make -j1/g' update_openEMS.sh` before running it |
| Palace | `cmake --build . -j1` |

Do not raise the parallelism without re-running the full baseline build:
the segfaults the `-j1` cap avoids are QEMU TCG concurrency failures that
appear only under emulation (the image is `linux/amd64`, so Apple Silicon
hosts build it under Docker Desktop emulation). If a future change
re-introduces `-j2`, it must cite a successful baseline build at that
setting, with SHA and date, here.

## Troubleshooting entry points

- `textlayout doctor` — environment and solver health; a missing solver
  must report `MISSING`, not `BROKEN` (commit `95ade080` removed
  hardcoded solver `ENV` paths from the Dockerfile for exactly this
  reason).
- Build failure in the openEMS step prints the build log first:
  `./update_openEMS.sh ... || (cat build_*.log; exit 1)`.
- A failed solver build fails the image (`set -eu` in every solver block),
  rather than shipping an image with an empty `bin/` directory.
- If the build fails, do not fix it by editing a commit message: fix the
  `Dockerfile`, rebuild the baseline command above, and record the new
  evidence (command + SHA + date) in this file.
