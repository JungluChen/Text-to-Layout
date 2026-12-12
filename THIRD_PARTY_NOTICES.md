# Third Party Notices

This file is generated from `external_tools/registry.toml`.
It records upstream license metadata and integration policy; it is not legal advice.

Commercial solver binaries, license files, and proprietary libraries must not be committed.
GPL tools are kept in separate processes or environments with file-exchange adapters unless reviewed separately.

## Palace

- Upstream: https://github.com/awslabs/palace
- Pinned ref: `v0.17.0`
- Resolved commit: `12d8069afb5aa9e169a17e303d735e120968e9f2`
- Source archive SHA-256: `169f7fe210ea6e771a29bfe0803dd84a774b25b00d2aa3a1f33b9d97a510ff9d`
- SPDX license identifier: `Apache-2.0`
- Copyright holder: Amazon.com, Inc. or its affiliates
- Install mode: pinned source build or pinned container
- Integration mode: external executable via subprocess and file exchange
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.palace.backend`
- Dataset license: not_applicable
- Human review required: false

## Gmsh

- Upstream: https://gitlab.onelab.info/gmsh/gmsh
- Pinned ref: `gmsh_4_15_2`
- Resolved commit: `657c8e915f60405e6cad0c8ec7faf812bfff1a60`
- Source archive SHA-256: `9c743bcddc5199bbcb9ee5aaf333a47d2c450e6157b042716c549650a990dcd9`
- SPDX license identifier: `GPL-2.0-or-later`
- Copyright holder: Christophe Geuzaine and Jean-Francois Remacle
- Install mode: uv optional dependency group mesh; external GPL runtime, source not vendored into the MIT package
- Integration mode: external GPL mesh runtime producing .msh files for process-isolated file exchange with Palace
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.mesh.runtime`
- Dataset license: not_applicable
- Human review required: false

## ParaView

- Upstream: https://github.com/Kitware/ParaView
- Pinned ref: `v5.13.3`
- Resolved commit: `33274c1e71474b91721a41e3c449277d1e67d1ae`
- Source archive SHA-256: `9089d61f5928cd20ff90218b6e77a02f08690ca75518cab96f455dc86fc7a719`
- SPDX license identifier: `BSD-3-Clause`
- Copyright holder: ParaView contributors and Kitware, Inc.
- Install mode: isolated official binary extraction under .tools/paraview
- Integration mode: external pvpython executable via subprocess and file exchange
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.palace.paraview`
- Dataset license: not_applicable
- Human review required: false

## JosephsonCircuits.jl

- Upstream: https://github.com/kpobrien/JosephsonCircuits.jl
- Pinned ref: `v0.5.2`
- Resolved commit: `f688e70663ead21aef480bc74711bbf320d7825e`
- Source archive SHA-256: `a47576ea42c9ff38b6783c09706b7a9327760db3f9b43b5d5d9253aba4c28d85`
- SPDX license identifier: `MIT`
- Copyright holder: JosephsonCircuits.jl contributors
- Install mode: isolated Julia project
- Integration mode: Julia subprocess and JSON/netlist file exchange
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.josephsoncircuits`
- Dataset license: not_applicable
- Human review required: false

## scqubits

- Upstream: https://github.com/scqubits/scqubits
- Pinned ref: `v4.3.1`
- Resolved commit: `1dfb8b6ef3337d9fea5eb4bba21af8e36551adaa`
- Source archive SHA-256: `cdba2edc0f58b663bdbc1bf3c9b4d69f12951ba3d4acfd8478f5c90c095ad922`
- SPDX license identifier: `BSD-3-Clause`
- Copyright holder: scqubits contributors
- Install mode: uv optional dependency group quantum
- Integration mode: Python package adapter
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.scqubits_adapter`
- Dataset license: not_applicable
- Human review required: false

## pyEPR

- Upstream: https://github.com/zlatko-minev/pyEPR
- Pinned ref: `1.0.0`
- Resolved commit: `39a85e5501421d57f869ae3d7337a2c20da830f3`
- Source archive SHA-256: `8ea231e715dd560993396769c2227eb86359619272590f950af3d2e54fad7a13`
- SPDX license identifier: `NOASSERTION`
- Copyright holder: pyEPR contributors
- Install mode: unsupported historical reference; no install path in supported dependency groups or OCI images
- Integration mode: disabled commercial-HFSS path; retained only for attribution and imported field-energy compatibility notes
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.epr`
- Dataset license: not_applicable
- Human review required: true

## openEMS

- Upstream: https://github.com/thliebig/openEMS
- Pinned ref: `v0.0.36`
- Resolved commit: `5f36e7f3a2367123f00999491a069aed50c6f244`
- Source archive SHA-256: `57389b04fc0613d266b2d8d73d87ecb8a5405ad124081f6e5b73987c6253f473`
- SPDX license identifier: `GPL-3.0-or-later`
- Copyright holder: openEMS contributors
- Install mode: isolated OCI image or external executable
- Integration mode: external GPL FDTD runtime via subprocess and process-isolated file exchange
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout._legacy.solvers.openems`
- Dataset license: not_applicable
- Human review required: false

## JoSIM

- Upstream: https://github.com/JoeyDelp/JoSIM
- Pinned ref: `v2.7`
- Resolved commit: `02a34ee5e7a3a6952b21ccc726fbf7a6d5e2b224`
- Source archive SHA-256: `900d763011bcaba3413d18d159514aab74ec69d319346bc8ca646dc75fc6e4eb`
- SPDX license identifier: `MIT`
- Copyright holder: Johannes Delport and JoSIM contributors
- Install mode: official release artifact or pinned source build
- Integration mode: external MIT-licensed transient runtime via subprocess and file exchange
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.simulation.josim`
- Dataset license: not_applicable
- Human review required: false

## SQuADDS

- Upstream: https://github.com/LFL-Lab/SQuADDS
- Pinned ref: `v0.4.5`
- Resolved commit: `beace3e52ceb491b8ef85b7e3f5439cb8273f248`
- Source archive SHA-256: `f4e1d195b3edbfcd34826694ffa5bd99233f381cf87a5899304b54590ce88df2`
- SPDX license identifier: `MIT`
- Copyright holder: SQuADDS contributors
- Install mode: separate environment and optional MCP server
- Integration mode: MCP process returning priors and dataset metadata only
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.external.squadds_mcp`
- Dataset license: recorded_by_dataset_metadata
- Human review required: false

## Quantum Metal / Qiskit Metal

- Upstream: https://github.com/qiskit-community/qiskit-metal
- Pinned ref: `v0.7.5`
- Resolved commit: `3ec90a580ab05c2c1b94ef934942f742daf1d8ab`
- Source archive SHA-256: `3b6b1399b6bcdaee32ec5bd7b2f687aa82534dec1eaef04fcba3226526c9da1f`
- SPDX license identifier: `Apache-2.0`
- Copyright holder: Qiskit Metal contributors
- Install mode: uv optional dependency group metal
- Integration mode: optional Python interoperability adapter
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.external.quantum_metal`
- Dataset license: not_applicable
- Human review required: false

## SQDMetal

- Upstream: https://github.com/sqdlab/SQDMetal
- Pinned ref: `c0026ea6ee5b932dbdcd20843bc70e130f705d69`
- Resolved commit: `c0026ea6ee5b932dbdcd20843bc70e130f705d69`
- Source archive SHA-256: `8cbd054f73ddfcd2422ca55f1b90efcb504a6ad84a15d4895e3e2de160a31e01`
- SPDX license identifier: `Apache-2.0`
- Copyright holder: SQDMetal contributors
- Install mode: separate Python environment
- Integration mode: file-exchange reference workflow adapter
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.external.sqdmetal`
- Dataset license: not_applicable
- Human review required: false

## KQCircuits

- Upstream: https://github.com/iqm-finland/KQCircuits
- Pinned ref: `v4.9.12`
- Resolved commit: `71cad094a65da90d65b7b9f8c5ed0e6c6f079d18`
- Source archive SHA-256: `af6cf100b61cc1149d62ac3742ae57f1c0b6213af3a9cf616f24fef33b76716f`
- SPDX license identifier: `GPL-3.0`
- Copyright holder: IQM Finland Oy and KQCircuits contributors
- Install mode: separate KLayout environment
- Integration mode: process-isolated GDS, JSON, runset, and result file exchange
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.external.kqcircuits_bridge`
- Dataset license: not_applicable
- Human review required: false

## KLayout

- Upstream: https://github.com/KLayout/klayout
- Pinned ref: `v0.30.9`
- Resolved commit: `6270877110ef808dd442fd2244164cec06a7b10e`
- Source archive SHA-256: `2d0582a893a1dbae50ed238b57b0ee76f3e4143f07b83b438d14cd612000bd63`
- SPDX license identifier: `GPL-3.0`
- Copyright holder: KLayout contributors
- Install mode: external executable or PyPI wheel, not vendored source
- Integration mode: process-isolated DRC/LVS runsets and report file exchange
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.verification.klayout`
- Dataset license: not_applicable
- Human review required: false

## spdx-tools

- Upstream: https://github.com/spdx/tools-python
- Pinned ref: `v0.8.3`
- Resolved commit: `spdx-tools-0.8.3`
- Source archive SHA-256: `68b8f9ce2893b5216bd90b2e63f1c821c2884e4ebc4fd295ebbf1fa8b8a94b93`
- SPDX license identifier: `Apache-2.0`
- Copyright holder: SPDX tools-python contributors
- Install mode: uvx ephemeral pinned Python package
- Integration mode: external CLI validates generated SPDX JSON documents
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `scripts.validate_spdx_sbom`
- Dataset license: not_applicable
- Human review required: false

## Syft

- Upstream: https://github.com/anchore/syft
- Pinned ref: `v1.46.0`
- Resolved commit: `b15c5dbfe2bb21c9d73002c1056a829c8c411c75`
- Source archive SHA-256: `8bbbb3a27cca304c70192923834faa4c025b75a5ddbc9303ec5eed6e486e224a`
- SPDX license identifier: `Apache-2.0`
- Copyright holder: Anchore, Inc. and Syft contributors
- Install mode: pinned OCI image
- Integration mode: external container generates release SPDX JSON SBOMs
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `scripts.generate_syft_sbom`
- Dataset license: not_applicable
- Human review required: false

## FasterCap

- Upstream: https://github.com/ediloren/FasterCap
- Pinned ref: `master`
- Resolved commit: `b42179a8fdd25ab42fe45527282b4a738d7e7f87`
- Source archive SHA-256: `fe64f2cff785194274861ec4a0bd8e67c4decd3cd7cef672c56ebb7cb3169ae4`
- SPDX license identifier: `LGPL-2.1`
- Copyright holder: FasterCap contributors
- Install mode: external executable discovered under .tools/ or $HOME/.cache/textlayout-*, never pulled in by pip; upstream carries no release tags, so the pin is the default-branch HEAD at review time
- Integration mode: external LGPL executable via subprocess and process-isolated file exchange
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.fastercap_adapter`
- Dataset license: not_applicable
- Human review required: false

## WRspice

- Upstream: https://github.com/wrcad/xictools
- Pinned ref: `xt-4.3.24`
- Resolved commit: `8591744a22359b14d7b7bcb015aa625f4fef43bc`
- Source archive SHA-256: `b71cf8d9dbf1b2f206cbf1a8114519cf66f3365e093331ea7410909a028c669c`
- SPDX license identifier: `Apache-2.0`
- Copyright holder: Whiteley Research (Stephen R. White)
- Install mode: external executable from the XicTools release (tag xt-4.3.24); discovered, never pulled in by pip
- Integration mode: external SPICE executable via subprocess and file exchange
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.wrspice_adapter`
- Dataset license: not_applicable
- Human review required: false

## PSCAN2

- Upstream: http://www.pscan2sim.org
- Pinned ref: `1.0.23-src`
- Resolved commit: `pscan2_1.0.23.src`
- Source archive SHA-256: `bea5f0b64ea5c037628c204b778b5badb486473377a4111563b70997bf9b4596`
- SPDX license identifier: `LGPL-2.1-or-later`
- Copyright holder: Pavel Shevchenko
- Install mode: isolated conda build (pscan2-1.0.33-py38_0) under .tools/; the registry pins the latest published source tarball (1.0.23), verified by download against the sha256 recorded in the adapter
- Integration mode: external LGPL transient runtime via isolated Python 3.8 subprocess and process-isolated file exchange
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.pscan2_adapter`
- Dataset license: not_applicable
- Human review required: false

## XicTools

- Upstream: https://github.com/wrcad/xictools
- Pinned ref: `xt-4.3.24`
- Resolved commit: `8591744a22359b14d7b7bcb015aa625f4fef43bc`
- Source archive SHA-256: `b71cf8d9dbf1b2f206cbf1a8114519cf66f3365e093331ea7410909a028c669c`
- SPDX license identifier: `Apache-2.0`
- Copyright holder: Whiteley Research (Stephen R. White)
- Install mode: external executables from the XicTools release (tag xt-4.3.24); discovered, never pulled in by pip
- Integration mode: external editor/simulator suite via subprocess and file exchange
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.xictools_adapter`
- Dataset license: not_applicable
- Human review required: false

## Matplotlib

- Upstream: https://github.com/matplotlib/matplotlib
- Pinned ref: `3.11.2`
- Resolved commit: `matplotlib-3.11.2`
- Source archive SHA-256: `cec596316640f2b394b8f0daa0ea61a8eae82d017b620b9f202befb972a59ea4`
- SPDX license identifier: `PSF-2.0`
- Copyright holder: Matplotlib Development Team
- Install mode: PyPI package; pinned sdist in the core dependency set
- Integration mode: Python package adapter (in-process library)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.plotting.render`
- Dataset license: not_applicable
- Human review required: false

## gdsfactory

- Upstream: https://github.com/gdsfactory/gdsfactory
- Pinned ref: `9.51.0`
- Resolved commit: `gdsfactory-9.51.0`
- Source archive SHA-256: `623348e72343db56f3416e3ba321938266a888016d9e17bc0939369609ef5b57`
- SPDX license identifier: `MIT`
- Copyright holder: gdsfactory contributors
- Install mode: PyPI package; pinned sdist in the core dependency set
- Integration mode: Python package adapter (in-process library)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.gdsfactory_adapter`
- Dataset license: not_applicable
- Human review required: false

## kfactory

- Upstream: https://github.com/gdsfactory/kfactory
- Pinned ref: `3.0.4`
- Resolved commit: `kfactory-3.0.4`
- Source archive SHA-256: `40aab620d93cd389c74e76a96980aa4914249422ad1817b20b747abed65f566b`
- SPDX license identifier: `MIT`
- Copyright holder: gdsfactory contributors
- Install mode: PyPI package; pinned sdist in the core dependency set
- Integration mode: Python package adapter (in-process library)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.kfactory_adapter`
- Dataset license: not_applicable
- Human review required: false

## gdspy

- Upstream: https://github.com/heitzmann/gdspy
- Pinned ref: `v1.6.13`
- Resolved commit: `5234778068e8d85dde955056517dd5f95379b6d4`
- Source archive SHA-256: `aca51d4480159e8f3de7999b5d1a80d5cb87eb24934ea0c622eba30e1742379a`
- SPDX license identifier: `BSL-1.0`
- Copyright holder: Lucas Heitzmann Gabrielli
- Install mode: PyPI package; pinned sdist in the core dependency set
- Integration mode: Python package adapter (in-process library)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.gdspy_adapter`
- Dataset license: not_applicable
- Human review required: false

## LangGraph

- Upstream: https://github.com/langchain-ai/langgraph
- Pinned ref: `1.2.25`
- Resolved commit: `langgraph-1.2.25`
- Source archive SHA-256: `7bc29df1258c46fb4d55dcfa0f9fb5aae4753741569ba8843ac74c1d21e1b119`
- SPDX license identifier: `MIT`
- Copyright holder: LangChain, Inc.
- Install mode: PyPI package; pinned sdist in the core dependency set
- Integration mode: Python package adapter (in-process library)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.langgraph_adapter`
- Dataset license: not_applicable
- Human review required: false

## scikit-rf

- Upstream: https://github.com/scikit-rf/scikit-rf
- Pinned ref: `2.3.0`
- Resolved commit: `scikit_rf-2.3.0`
- Source archive SHA-256: `3bae224a2eecfcae0bbc115dff1c99b569926d7ac6593aef96b6dd2ffcdbdcf5`
- SPDX license identifier: `BSD-3-Clause`
- Copyright holder: scikit-rf contributors
- Install mode: PyPI package; pinned sdist in the core dependency set
- Integration mode: Python package adapter (in-process library)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.skrf_adapter`
- Dataset license: not_applicable
- Human review required: false

## NumPy

- Upstream: https://github.com/numpy/numpy
- Pinned ref: `2.5.5`
- Resolved commit: `numpy-2.5.5`
- Source archive SHA-256: `5cddc243c75114ba845f01b1f87aca1572dbf7b6c2d88636ed3e1d2bccd7f1bf`
- SPDX license identifier: `BSD-3-Clause`
- Copyright holder: Travis E. Oliphant et al.
- Install mode: PyPI package; pinned sdist in the core dependency set
- Integration mode: Python package adapter (in-process library)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.plotting.data`
- Dataset license: not_applicable
- Human review required: false

## SciPy

- Upstream: https://github.com/scipy/scipy
- Pinned ref: `1.18.1`
- Resolved commit: `scipy-1.18.1`
- Source archive SHA-256: `52c4b7422442aba924d03ad4019852b08a92e64ea187b933135687bfe2747307`
- SPDX license identifier: `BSD-3-Clause`
- Copyright holder: SciPy Developers
- Install mode: PyPI package; pinned sdist in the core dependency set
- Integration mode: Python package adapter (in-process library)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.optimization.cpw`
- Dataset license: not_applicable
- Human review required: false

## Pillow

- Upstream: https://github.com/python-pillow/Pillow
- Pinned ref: `13.0.0`
- Resolved commit: `pillow-13.0.0`
- Source archive SHA-256: `cdcd1ba258178f7356d74170c9a81ba4eab6a5d55748bc402a5a2a6fe6be3510`
- SPDX license identifier: `MIT-CMU`
- Copyright holder: Pillow Contributors
- Install mode: PyPI package; pinned sdist in the core dependency set
- Integration mode: Python package adapter (in-process library)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.integrations.inventory`
- Dataset license: not_applicable
- Human review required: false

## Pydantic

- Upstream: https://github.com/pydantic/pydantic
- Pinned ref: `2.13.5`
- Resolved commit: `pydantic-2.13.5`
- Source archive SHA-256: `51a9c5f7b2f8e636f04c6cada605d9b6a3bf1348fdf945a3d8869b19bba0ee08`
- SPDX license identifier: `MIT`
- Copyright holder: Pydantic contributors
- Install mode: PyPI package; pinned sdist in the core dependency set
- Integration mode: Python package adapter (in-process library)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.schemas.dsl`
- Dataset license: not_applicable
- Human review required: false

## PyYAML

- Upstream: https://github.com/yaml/pyyaml
- Pinned ref: `6.0.4`
- Resolved commit: `pyyaml-6.0.4`
- Source archive SHA-256: `e24bf71af8a432d7808fabff134d38dfe16d3cbb41f2873bb4b1e42422de0a1a`
- SPDX license identifier: `MIT`
- Copyright holder: Kirill Simonov
- Install mode: PyPI package; pinned sdist in the core dependency set
- Integration mode: Python package adapter (in-process library)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.pdk.loader`
- Dataset license: not_applicable
- Human review required: false

## trimesh

- Upstream: https://github.com/mikedh/trimesh
- Pinned ref: `5.2.2`
- Resolved commit: `trimesh-5.2.2`
- Source archive SHA-256: `720b37ba1c72617c96fa1906cfd8beccd7abab808dbd63799d8600a0e95a891a`
- SPDX license identifier: `MIT`
- Copyright holder: Michael Dawson-Haggerty
- Install mode: PyPI package; pinned sdist in the core dependency set
- Integration mode: Python package adapter (in-process library)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.integrations.inventory`
- Dataset license: not_applicable
- Human review required: false

## FastAPI

- Upstream: https://github.com/fastapi/fastapi
- Pinned ref: `0.165.0`
- Resolved commit: `fastapi-0.165.0`
- Source archive SHA-256: `dd94d4128319c1e1d50535ab023ab698f850a4d2822f0e181747b46f4ff3c0ab`
- SPDX license identifier: `MIT`
- Copyright holder: Sebastián Ramírez
- Install mode: PyPI package; pinned sdist in the core dependency set
- Integration mode: Python package adapter (in-process library)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.backend.app`
- Dataset license: not_applicable
- Human review required: false

## Uvicorn

- Upstream: https://github.com/encode/uvicorn
- Pinned ref: `0.55.0`
- Resolved commit: `uvicorn-0.55.0`
- Source archive SHA-256: `b65ae5f0f30cdcbc26a104b93d7d19723aa5f46fec3915a6c247d5795449331c`
- SPDX license identifier: `BSD-3-Clause`
- Copyright holder: Encode (Tom Christie)
- Install mode: PyPI package; pinned sdist in the core dependency set
- Integration mode: Python package adapter (in-process library)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.backend.__main__`
- Dataset license: not_applicable
- Human review required: false

## MCP Python SDK

- Upstream: https://github.com/modelcontextprotocol/python-sdk
- Pinned ref: `2.3.0`
- Resolved commit: `mcp-2.3.0`
- Source archive SHA-256: `8b147a50441cf059dc88c684e0aeed3687f0aa0f39c6cde7b90330effd2b34d8`
- SPDX license identifier: `MIT`
- Copyright holder: Model Context Protocol a Series of LF Projects, LLC.
- Install mode: PyPI package; pinned sdist in the core dependency set
- Integration mode: Python package adapter (in-process library)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout._legacy.server`
- Dataset license: not_applicable
- Human review required: false

## SKiDL

- Upstream: https://github.com/devbisme/skidl
- Pinned ref: `3.0.0`
- Resolved commit: `skidl-3.0.0`
- Source archive SHA-256: `265f2b188a87c4e7190a46e08ac76e8e010b00232aef5093f5d801e062885b0e`
- SPDX license identifier: `MIT`
- Copyright holder: Dave Vandenbout
- Install mode: pinned sdist pip install into an isolated venv under $HOME/.cache/textlayout-skidl
- Integration mode: external process via subprocess and file exchange (KiCad netlist)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.skidl_adapter`
- Dataset license: not_applicable
- Human review required: false

## OpenQL

- Upstream: https://github.com/QuTech-Delft/OpenQL
- Pinned ref: `0.12.2`
- Resolved commit: `68d1516abd4345e934603b6e0ce13dd5aa7c0b3d`
- Source archive SHA-256: `259586c99a99c1694fa407295e179a2de41b152d3ad6717583c11b0be7ef3382`
- SPDX license identifier: `Apache-2.0`
- Copyright holder: QuTech, TU Delft
- Install mode: pinned wheel pip install into an isolated venv under $HOME/.cache/textlayout-openql
- Integration mode: external process via subprocess and file exchange (cQASM)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.openql_adapter`
- Dataset license: not_applicable
- Human review required: false

## QuTiP

- Upstream: https://github.com/qutip/qutip
- Pinned ref: `5.3.1`
- Resolved commit: `qutip-5.3.1`
- Source archive SHA-256: `056206b40cbe97c3c7e4f85eff11873406669cd72b2db039fa1a3812767395e9`
- SPDX license identifier: `BSD-3-Clause`
- Copyright holder: QuTiP developers and contributors
- Install mode: pinned wheel pip install into an isolated venv under $HOME/.cache/textlayout-qutip
- Integration mode: external process via subprocess and file exchange (JSON expectation series)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.qutip_adapter`
- Dataset license: not_applicable
- Human review required: false

## pyGSTi

- Upstream: https://github.com/sandialabs/pyGSTi
- Pinned ref: `0.10.2`
- Resolved commit: `pygsti-0.10.2`
- Source archive SHA-256: `11f6dec2e52b5d59ef823918a59e65a8877a23ae6412ffb03d80f6ab7be9f73c`
- SPDX license identifier: `Apache-2.0`
- Copyright holder: National Technology & Engineering Solutions of Sandia, LLC (NTESS)
- Install mode: pinned wheel pip install into an isolated venv under $HOME/.cache/textlayout-pygsti
- Integration mode: external process via subprocess and file exchange (JSON probability series)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.pygsti_adapter`
- Dataset license: not_applicable
- Human review required: false

## Mitiq

- Upstream: https://github.com/unitaryfoundation/mitiq
- Pinned ref: `1.1.0`
- Resolved commit: `mitiq-1.1.0`
- Source archive SHA-256: `4db99d4667bd7f606e59f3715ecfccc37992ed146d1c8d373023405ff9ee38f0`
- SPDX license identifier: `GPL-3.0`
- Copyright holder: Unitary Foundation
- Install mode: pinned wheel pip install into an isolated venv under $HOME/.cache/textlayout-mitiq
- Integration mode: external process via subprocess and file exchange (JSON ZNE values)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.mitiq_adapter`
- Dataset license: not_applicable
- Human review required: false

## JAX

- Upstream: https://github.com/jax-ml/jax
- Pinned ref: `0.12.1`
- Resolved commit: `jax-0.12.1`
- Source archive SHA-256: `34b04d0df57f7ce81aacb3ee2c969d7a18e5b729ea5f0bf37969f5c5e010f4a8`
- SPDX license identifier: `Apache-2.0`
- Copyright holder: JAX team
- Install mode: pinned wheel pip install into an isolated venv under $HOME/.cache/textlayout-jax
- Integration mode: external process via subprocess and file exchange (JSON autodiff values)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.jax_adapter`
- Dataset license: not_applicable
- Human review required: false

## numpy-stl

- Upstream: https://github.com/WoLpH/numpy-stl
- Pinned ref: `4.1.4`
- Resolved commit: `numpy_stl-4.1.4`
- Source archive SHA-256: `d3985564c49a40e1ab7f07f8f85ee8ef8bef906f762f20cef377f1cdf6895d36`
- SPDX license identifier: `BSD-3-Clause`
- Copyright holder: Rick van Hattem
- Install mode: pinned wheel pip install into an isolated venv under $HOME/.cache/textlayout-numpy-stl
- Integration mode: in-process optional Python library via lazy import and file exchange (binary/ASCII STL)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.numpy_stl_adapter`
- Dataset license: not_applicable
- Human review required: false

## Yosys

- Upstream: https://github.com/YosysHQ/yosys
- Pinned ref: `0.71`
- Resolved commit: `b4c586fd37d0ec61bb38fc1a85fd6a2fde48fcd1`
- Source archive SHA-256: `ed9e4778250a2946f7e1c198d36ad9c41a384dea67094eaeb0e3ed98e09b4997`
- SPDX license identifier: `ISC`
- Copyright holder: Claire Xenia Wolf and Yosys contributors
- Install mode: pinned conda-forge package installed by sha256-verified micromamba into an isolated prefix under $HOME/.cache/textlayout-yosys (no apt)
- Integration mode: external process via subprocess and file exchange (Verilog in, JSON netlist out)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.yosys_adapter`
- Dataset license: not_applicable
- Human review required: false

## MCP Python SDK

- Upstream: https://github.com/modelcontextprotocol/python-sdk
- Pinned ref: `v2.3.0`
- Resolved commit: `mcp-2.3.0`
- Source archive SHA-256: `8b147a50441cf059dc88c684e0aeed3687f0aa0f39c6cde7b90330effd2b34d8`
- SPDX license identifier: `MIT`
- Copyright holder: Model Context Protocol contributors
- Install mode: pinned wheel pip install into an isolated venv under $HOME/.cache/textlayout-mcp-python-sdk
- Integration mode: external process via subprocess and file exchange (JSON tool-call values over MCP stdio)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.mcp_python_sdk_adapter`
- Dataset license: not_applicable
- Human review required: false

## ZeroMQ (PyZMQ)

- Upstream: https://github.com/zeromq/pyzmq
- Pinned ref: `27.3.0`
- Resolved commit: `pyzmq-27.3.0`
- Source archive SHA-256: `bbedb3d1d99babc625f1dd9d7438acefd442b36b75073fd6bc1ef7c0a4b96d56`
- SPDX license identifier: `BSD-3-Clause`
- Copyright holder: Brian E. Granger, Min Ragan-Kelley (PyZMQ Contributors); bundled libzmq MPL-2.0
- Install mode: pinned wheel pip install into an isolated venv under $HOME/.cache/textlayout-pyzmq
- Integration mode: in-process optional Python library via lazy import (REQ/REP inproc multipart messaging)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.pyzmq_adapter`
- Dataset license: not_applicable
- Human review required: false

## gRPC

- Upstream: https://github.com/grpc/grpc
- Pinned ref: `1.86.0`
- Resolved commit: `grpcio-1.86.0`
- Source archive SHA-256: `2abff0d9fc4ddf18b9cc5ad9c6464065eadd8166dbf752ca8321f69932173975`
- SPDX license identifier: `Apache-2.0`
- Copyright holder: The gRPC Authors
- Install mode: pinned wheel pip install into an isolated venv under $HOME/.cache/textlayout-grpc
- Integration mode: in-process optional Python library via lazy import (generic-handler unary-unary RPC over a unix socket)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.grpc_adapter`
- Dataset license: not_applicable
- Human review required: false

## BoTorch

- Upstream: https://github.com/meta-pytorch/botorch
- Pinned ref: `0.18.1`
- Resolved commit: `botorch-0.18.1`
- Source archive SHA-256: `f3e444efae2622b3ad88a5efe1859583ba2cd0913761f76677a189b2fd1aee99`
- SPDX license identifier: `MIT`
- Copyright holder: Meta Platforms, Inc.
- Install mode: pinned wheel pip install into an isolated venv under $HOME/.cache/textlayout-botorch (CPU torch first)
- Integration mode: external process via subprocess and file exchange (JSON GP posterior/EI values)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.botorch_adapter`
- Dataset license: not_applicable
- Human review required: false

## OpenSTA

- Upstream: https://github.com/The-OpenROAD-Project/OpenSTA
- Pinned ref: `3.2.0`
- Resolved commit: `e58fa374ef29a4abe9ac9f4f297631fa100abf5b`
- Source archive SHA-256: `d7164807105827dc14768f43f3fbb1341763d4488ad7d196a7afb3ce7d2605c2`
- SPDX license identifier: `GPL-3.0`
- Copyright holder: Parallax Software, Inc.
- Install mode: pinned source tarball built into an isolated prefix under $HOME/.cache/textlayout-opensta with conda-forge build tools via sha256-verified micromamba (no apt; no prebuilt package exists)
- Integration mode: external process via subprocess and file exchange (liberty/Verilog/Tcl in, timing report out); GPL-3.0, never linked or redistributed
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.opensta_adapter`
- Dataset license: not_applicable
- Human review required: false

## Stable Baselines3

- Upstream: https://github.com/DLR-RM/stable-baselines3
- Pinned ref: `2.9.2`
- Resolved commit: `stable_baselines3-2.9.2`
- Source archive SHA-256: `8af267e9513343f481b3f0680b7740ad79a746873db24f18a9fb2edcbd9a2df7`
- SPDX license identifier: `MIT`
- Copyright holder: Antonin Raffin
- Install mode: pinned wheel pip install into an isolated venv under $HOME/.cache/textlayout-stable-baselines3 (CPU torch first)
- Integration mode: external process via subprocess and file exchange (JSON PPO evaluation values)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.stable_baselines3_adapter`
- Dataset license: not_applicable
- Human review required: false

## Verilator

- Upstream: https://github.com/verilator/verilator
- Pinned ref: `5.054`
- Resolved commit: `bbb60a403932a9f695cb6ff001ceb73de6ad9234`
- Source archive SHA-256: `8c55fcaa5df7004169c3e75fce97f3c63d7769a1eeb85db6045096de40a88ec6`
- SPDX license identifier: `LGPL-3.0-only`
- Copyright holder: Wilson Snyder and Verilator contributors
- Install mode: pinned conda-forge package plus conda-forge C/C++ compilers installed by sha256-verified micromamba into an isolated prefix under $HOME/.cache/textlayout-verilator (no apt)
- Integration mode: external process via subprocess and file exchange (Verilog/C++ harness in, simulation output out)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.verilator_adapter`
- Dataset license: not_applicable
- Human review required: false

## Outlines

- Upstream: https://github.com/dottxt-ai/outlines
- Pinned ref: `1.3.3`
- Resolved commit: `outlines-1.3.3`
- Source archive SHA-256: `5dcd1b9d261ced1337042d6b1fd2bb4e706a09a0121957bcd9eb331d1ea6940c`
- SPDX license identifier: `Apache-2.0`
- Copyright holder: Outlines Developers
- Install mode: pinned wheel pip install into an isolated venv under $HOME/.cache/textlayout-outlines
- Integration mode: external process via subprocess and file exchange (JSON constraint values); no language model, no API key
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.outlines_adapter`
- Dataset license: not_applicable
- Human review required: false

## SkyWater PDK

- Upstream: https://github.com/google/skywater-pdk
- Pinned ref: `main`
- Resolved commit: `7198cf647113f56041e02abf3eb623692820c5e1`
- Source archive SHA-256: `82fa372bd6a526821e8f031ddcd04eee24b68e7efc011d01dac4e91828389270`
- SPDX license identifier: `Apache-2.0`
- Copyright holder: The SkyWater PDK Authors
- Install mode: pinned tarball download into an isolated prefix under $HOME/.cache/textlayout-skywater-pdk (sky130_fd_sc_hd library slice at gitlink ac7fb61f06e6470b94e8afdf7c25268f62fbd7b1, tarball sha256 c613384ff89ea065c0d91e31db223471d7d70e546f6972c3b96f2abb8e7a8faf)
- Integration mode: data files parsed in-process with stdlib LEF/Liberty-JSON parsers (no upstream code executed)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.skywater_pdk_adapter`
- Dataset license: Apache-2.0
- Human review required: false

## GF180MCU PDK

- Upstream: https://github.com/google/gf180mcu-pdk
- Pinned ref: `main`
- Resolved commit: `de3240d7529a6970437ac3344820aaae7839f215`
- Source archive SHA-256: `e2501730175a16294af95a4a8882d7cc142a703f1da8e56110b69bcc46eea834`
- SPDX license identifier: `Apache-2.0`
- Copyright holder: The GlobalFoundries PDK Authors
- Install mode: pinned tarball download into an isolated prefix under $HOME/.cache/textlayout-gf180mcu-pdk (gf180mcu_fd_sc_mcu7t5v0 library slice at gitlink 43beb45e4d323a76239de436db2df6732e9a689b, tarball sha256 0a758dfbc4d27537ac5b81ec7eda3de2e14f4b6a0154b47386412542caae3741)
- Integration mode: data files parsed in-process with stdlib LEF/Liberty-JSON parsers (no upstream code executed)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.gf180mcu_pdk_adapter`
- Dataset license: Apache-2.0
- Human review required: false

## Surelog

- Upstream: https://github.com/chipsalliance/Surelog
- Pinned ref: `1.96`
- Resolved commit: `448c7fe960c56dc5293d9428a9b384e214f61bac`
- Source archive SHA-256: `d4fbd888849c89c35ef4f42815e42c21128adc9b4e51246e159004c003cea8e7`
- SPDX license identifier: `Apache-2.0`
- Copyright holder: CHIPS Alliance / Surelog contributors
- Install mode: pinned conda-forge package (build py312he23b093_0) into an isolated prefix under $HOME/.cache/textlayout-surelog via sha256-verified micromamba (no apt)
- Integration mode: external process via subprocess and file exchange (SystemVerilog in, UHDM database and elaboration log out)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.surelog_adapter`
- Dataset license: not_applicable
- Human review required: false

## UHDM

- Upstream: https://github.com/chipsalliance/UHDM
- Pinned ref: `1.96`
- Resolved commit: `1712d24e31ba512b9ee27e5cb8316dd754f80778`
- Source archive SHA-256: `598964accbf124095738c95b648e79fe793430bd4e9bc087ec327faf9d27fde1`
- SPDX license identifier: `Apache-2.0`
- Copyright holder: CHIPS Alliance / UHDM contributors
- Install mode: pinned conda-forge package (build hacd6ef6_0) plus conda-forge C++ compiler into an isolated prefix under $HOME/.cache/textlayout-uhdm via sha256-verified micromamba (no apt)
- Integration mode: external processes via subprocess and file exchange (C++ Serializer probe compiled in the output directory, uhdm-hier/uhdm-dump readback)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.uhdm_adapter`
- Dataset license: not_applicable
- Human review required: false

## PyTorch Geometric

- Upstream: https://github.com/pyg-team/pytorch_geometric
- Pinned ref: `2.8.1`
- Resolved commit: `torch_geometric-2.8.1`
- Source archive SHA-256: `3d4431567fcf4865a29cfec25c52484382dd38fd46a45fb4f9d473545d64b812`
- SPDX license identifier: `MIT`
- Copyright holder: PyG Team
- Install mode: pinned wheel pip install into an isolated venv under $HOME/.cache/textlayout-pytorch-geometric (CPU torch first)
- Integration mode: external process via subprocess and file exchange (JSON GCNConv values)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.torch_geometric_adapter`
- Dataset license: not_applicable
- Human review required: false

## DGL

- Upstream: https://github.com/dmlc/dgl
- Pinned ref: `v2.3.0`
- Resolved commit: `4aa02d855c2bc83a6e91034a737c90b7b87eff97`
- Source archive SHA-256: `8445a95b2bb235c5bfce6fb870dd246b3308b79aca81d9418bef60bc6b3fce62`
- SPDX license identifier: `Apache-2.0`
- Copyright holder: DGL contributors
- Install mode: pinned conda-forge package install into an isolated conda env under $HOME/.cache/textlayout-dgl via hash-verified micromamba (CPU pytorch)
- Integration mode: external process via subprocess and file exchange (JSON GraphConv values)
- Redistributes source: false
- Redistributes binaries: false
- Adapter module: `textlayout.solvers.dgl_adapter`
- Dataset license: not_applicable
- Human review required: false
