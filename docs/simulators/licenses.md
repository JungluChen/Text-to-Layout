# Simulator licenses and redistribution rules

This project never vendors simulator source or binaries into the repository;
everything lands in the git-ignored `.tools/` directory on the user's
machine. What the bootstrap is allowed to do differs per tool:

| Tool | License | What our scripts do | Why |
| --- | --- | --- | --- |
| JoSIM | MIT (github.com/JoeyDelp/JoSIM) | Download official release artifacts and/or build from source automatically | MIT explicitly permits use and redistribution; we still fetch only from the official release channel |
| PSCAN2 | See http://pscan2sim.org/ | Detect only; print official install instructions | No scriptable, license-clear distribution path is documented for automation |
| WRspice (XicTools) | Apache-2.0 (github.com/wrcad/xictools); some components GNU-licensed (e.g. the mozy help viewer, excluded from our build); KLU plugin LGPL (SuiteSparse); binaries distributed by Whiteley Research at wrcad.com | Detect only; never download or mirror binaries | We do not assume redistribution/mirroring rights over wrcad.com binary packages; users install from the official site |
| ngspice | Modified BSD (BSD-3-Clause; SourceForge project ngspice; component exceptions: KLU LGPLv2, numparam LGPLv2-or-newer, sparse MIT, osdi MPLv2.0, xspice public domain except table GPLv2-or-newer) | Build from the pinned SourceForge release tarball into an isolated prefix automatically (see docs/integrations/plugins/051-ngspice.json) | BSD permits use and redistribution with the copyright notice retained; we fetch only from the official SourceForge release channel |
| Xyce | GPL-3.0-or-later (github.com/Xyce/Xyce; Trilinos BSD-3-Clause, SuiteSparse AMD BSD-3-Clause) | Build from the pinned GitHub release-tag codeload tarball into an isolated prefix automatically (see docs/integrations/plugins/052-xyce.json) | GPL permits use and redistribution with the license retained; the adapter only invokes the external binary as a subprocess and never links or vendors Xyce code, so the copyleft reaches Xyce itself and not the MIT-licensed core; we fetch only from the official GitHub release channel |
| PySpice | GPL-3.0 (github.com/PySpice-org/PySpice; ngspice backend BSD-3-Clause) | Install the pinned PyPI wheel into an isolated venv automatically, with the ngspice 47 shared library built from the pinned SourceForge tarball into the same isolated prefix (see docs/integrations/plugins/053-pyspice.json) | GPL permits use and redistribution with the license retained; the adapter never imports PySpice and only invokes the user-installed interpreter as a subprocess with a driver script, so the copyleft reaches PySpice itself and not the MIT-licensed core; we fetch only from the official PyPI / SourceForge release channels |
| OpenVAF | GPL-3.0 (github.com/OpenVAF/OpenVAF-Reloaded; original pascalkuthe/OpenVAF unmaintained since Dec 2023; copyright/ also holds an MIT licence for rustc-derived code) | Download the pinned GitHub release tarball (v24.0.2mob) into an isolated prefix automatically (see docs/integrations/plugins/054-openvaf.json); the script's step 0 installs the host runtime prerequisite libllvm18 when missing | GPL permits use and redistribution with the license retained; the adapter only invokes the external openvaf-r binary as a subprocess and never imports, links, or vendors OpenVAF code, so the copyleft reaches OpenVAF itself and not the MIT-licensed core; we fetch only from the official GitHub release channel |
| Xschem | GPL-2.0-or-later (github.com/StefanSchippers/xschem; bundled scconfig helper LGPL-2-or-later; the GitHub license field reports NOASSERTION, a detection quirk -- the LICENSE file header grants GPLv2 or any later version) | Build from the pinned GitHub release-tag codeload tarball into an isolated prefix automatically (see docs/integrations/plugins/055-xschem.json); the script's step 0 installs the host build prerequisites tcl-dev, tk-dev, libxpm-dev, bison, flex, libxrender-dev when missing | GPL permits use and redistribution with the license retained; the adapter only invokes the external xschem binary as a subprocess and never imports, links, or vendors xschem code, so the copyleft reaches xschem itself and not the MIT-licensed core; we fetch only from the official GitHub release channel |
| SPICE OPUS | SPICE OPUS License Agreement (www.spiceopus.si/license.html; Faculty of Electrical Engineering, University of Ljubljana; free use for any purpose, verbatim copying/distribution permitted with the copyright notice preserved, acknowledgment required -- no modification rights, so freeware, not OSI open source) | Download the pinned prebuilt binary tarball from the official download page into an isolated prefix automatically (see docs/integrations/plugins/056-spice-opus.json); no source build, no host build prerequisites (ldd finds all libraries on Ubuntu 24.04) | The license expressly permits free use for any purpose and verbatim redistribution, so downloading and running the binary is inside the grant; the adapter only invokes the external spiceopus binary as a subprocess and never imports, links, vendors, modifies, or redistributes SPICE OPUS code; we fetch only from the official download page (registration is optional there) |
| FasterCap / FastCap2 | FastFieldSolvers distribution terms (fastfieldsolvers.com) | Detect only | Same conservatism: official channel, user-driven install |

Additional rules encoded in the tooling:

- `.tools/` is git-ignored; CI and Docker builds re-fetch rather than commit.
- No third-party build trees or caches under `src/` — scratch space is
  `.tools/build/`.
- The reference repository `external_references/JTWPA_Numerical_Simulations`
  has **no license file** (all rights reserved by default): it is cloned
  locally for study only, never redistributed, and nothing from it is copied
  into generated decks. Citation: doi 10.1109/TASC.2024.3364125.
- Docker images built from `docker/simulators.Dockerfile` contain a JoSIM
  binary obtained from the official MIT-licensed releases; do not add
  WRspice/PSCAN2 layers to published images without checking their terms.

