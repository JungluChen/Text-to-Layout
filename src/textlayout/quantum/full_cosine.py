"""Full-cosine EPR branch for very anharmonic circuits (fluxonium / SQUID).

Extends the product-path EPR in :mod:`textlayout.quantum.epr` (Minev et al.,
npj Quantum Inf. 7, 131 (2021), first-order quartic expansion) with the
exact-cosine treatment of Yilmaz et al., arXiv:2411.15039 (P7):

- P7 Eq. 16-17: ``H_nl = -E_J [cos(phi - phi_ext) + phi^2 / 2]`` with the
  cosine evaluated as a **matrix exponential** in the Fock basis of the
  linear eigenmodes — no Taylor truncation of the junction nonlinearity.
- P7 Eq. 12: ``phi_mj^2 = p_mj * hbar * omega_m / (2 E_J)`` gives the
  zero-point phase fluctuation of junction ``j`` in mode ``m`` from the
  energy participation ratio ``p_mj`` extracted from the EM simulation.

Why this branch exists
----------------------
The quartic expansion is a first-order perturbation theory in ``phi^4``. It
is accurate while ``phi_zpf ≲ 0.3`` but fails silently beyond that — and the
failure is worst exactly where it matters: at finite external flux, where
the fluxonium wavefunction straddles two wells. Measured on the P7
fluxonium (``E_C`` = 0.943, ``E_J`` = 4.028, ``E_L`` = 0.775 GHz):

- zero flux: quartic f01 error **+2.38%**, full-cosine **+0.006%**;
- half flux quantum: quartic f01 error **+394%**, full-cosine **+0.007%**
  (errors against an independent real-space grid diagonalisation of the
  same Hamiltonian — see ``docs/design/full-cosine-epr-v1.md``).

Switch rule (frozen by the evidence in that document)
------------------------------------------------------
``phi_zpf <= 0.3`` → quartic branch (the existing ``quantum.epr`` path);
``phi_zpf > 0.3`` → full-cosine branch (this module). An explicit request
for the quartic branch above the threshold raises instead of silently
returning a wrong answer.

Scope and honesty limits
------------------------
- Single junction, single mode. Multi-mode dispersive shift ``chi`` from
  the eigenvalues (P7 Eq. 18) is follow-up work, not implemented here.
- This module is **analytical**: it diagonalises the Hamiltonian built from
  caller-supplied ``(E_C, E_J, E_L, phi_ext)`` / participations. It does
  NOT extract participations from EM fields — that still needs a Palace /
  HFSS eigenmode solve feeding ``quantum.epr``. Results therefore carry
  ``ANALYTICAL_ONLY`` status until an EM-extracted participation is used.
- Validated domain: ``E_L``-confined circuits (fluxonium) at any tested
  ``phi_zpf`` (0.15–2.0, full-cosine error < 0.1%), and transmon-like
  circuits (``E_L`` = 0) only for ``phi_zpf ≲ 0.5``. For ``E_L`` = 0 and
  large ``phi_zpf`` the Fock construction on the real line sees the
  multi-well band structure of ``-E_J cos(phi)`` and the lowest gap
  collapses (tunnel splitting between wells) — the compact transmon
  spectrum there must come from a charge-basis diagonalisation
  (``scqubits`` cross-check in ``quantum.epr``), not from this module.
  :func:`full_cosine_spectrum` therefore refuses ``E_L == 0`` with
  ``phi_zpf > 0.5`` rather than returning a band artefact.
- Fock cutoff defaults to 30 states per mode (P7's choice); a convergence
  check at cutoff + 20 is always reported, and a > 1% drift raises.

This module imports only the standard library, NumPy, SciPy and Pydantic
(all core dependencies), so its tests run without any solver installed.
"""

from __future__ import annotations

import math
import warnings

import numpy as np
import numpy.typing as npt
from pydantic import BaseModel, ConfigDict, Field
from scipy.linalg import expm  # type: ignore[import-untyped]

FULL_COSINE_SCHEMA = "textlayout.full-cosine-epr.v1"

#: phi_zpf above which the quartic branch must not be used (frozen 2026-12-03;
#: worst case is finite flux — see docs/design/full-cosine-epr-v1.md §3).
PHI_ZPF_SWITCH = 0.3
#: phi_zpf above which the Fock construction is refused for E_L == 0 (band
#: artefact — see module docstring).
PHI_ZPF_TRANSMON_FOCK_LIMIT = 0.5
#: Default Fock cutoff per mode (P7, Sec. IV: "we truncate the Hilbert space
#: of each eigenmode to 30 Fock states").
FOCK_CUTOFF_DEFAULT = 30
#: Convergence-check offset: spectrum is recomputed at cutoff + this many.
FOCK_CONVERGENCE_OFFSET = 20
#: Largest tolerated |f01(cutoff) - f01(cutoff+20)| / f01 before refusing.
FOCK_CONVERGENCE_TOL_REL = 1e-2


def phi_zpf_from_participation(
    participation: float, frequency_ghz: float, e_j_ghz: float
) -> float:
    """Zero-point phase fluctuation from an EPR participation (P7 Eq. 12).

    ``phi_mj^2 = p_mj * h * f_m / (2 E_J)`` with ``E_J`` and ``f_m`` both in
    frequency units (GHz here), so ``phi_mj = sqrt(p * f / (2 E_J))``.
    """
    if not 0.0 <= participation <= 1.0:
        raise ValueError(f"participation out of [0, 1]: {participation}")
    if frequency_ghz <= 0 or e_j_ghz <= 0:
        raise ValueError("frequency_ghz and e_j_ghz must be positive")
    return math.sqrt(participation * frequency_ghz / (2.0 * e_j_ghz))


def phi_zpf_single_mode(e_c_ghz: float, e_j_ghz: float, e_l_ghz: float = 0.0) -> float:
    """phi_zpf of the single-mode junction Hamiltonian.

    ``phi_zpf = (2 E_C / (E_J + E_L)) ** 1/4`` — identical to Eq. 12 with
    ``p = E_J / (E_J + E_L)`` and ``f = sqrt(8 E_C (E_J + E_L))``.
    """
    if e_c_ghz <= 0 or e_j_ghz <= 0 or e_l_ghz < 0:
        raise ValueError("require E_C > 0, E_J > 0, E_L >= 0")
    # float(...) — mypy 2.x types `float ** float` as Any (no-any-return).
    return float((2.0 * e_c_ghz / (e_j_ghz + e_l_ghz)) ** 0.25)


def linear_mode_frequency_ghz(e_c_ghz: float, e_j_ghz: float, e_l_ghz: float = 0.0) -> float:
    """Linear (quadratic-part) mode frequency: ``sqrt(8 E_C (E_J + E_L))``."""
    if e_c_ghz <= 0 or e_j_ghz <= 0 or e_l_ghz < 0:
        raise ValueError("require E_C > 0, E_J > 0, E_L >= 0")
    return math.sqrt(8.0 * e_c_ghz * (e_j_ghz + e_l_ghz))


def select_epr_branch(phi_zpf: float) -> str:
    """``"fourth_order"`` for ``phi_zpf <= 0.3``, ``"full_cosine"`` above."""
    if phi_zpf < 0:
        raise ValueError(f"phi_zpf must be non-negative, got {phi_zpf}")
    return "fourth_order" if phi_zpf <= PHI_ZPF_SWITCH else "full_cosine"


def fourth_order_f01_ghz(
    e_c_ghz: float, e_j_ghz: float, e_l_ghz: float = 0.0, phi_ext_rad: float = 0.0
) -> float:
    """Minev quartic EPR f01 to first order in the quartic term.

    With ``H_nl^(4) = -E_J [cos phi_ext + phi sin phi_ext
    + phi^2 (1 - cos phi_ext)/2 - phi^3 sin phi_ext/6
    + phi^4 cos phi_ext/24]`` and ``<n|phi^2|n> = phi_zpf^2 (2n+1)``,
    ``<n|phi^4|n> = phi_zpf^4 (6n^2+6n+3)`` (odd powers have zero
    diagonal), first-order perturbation theory gives::

        f01 = w - E_J [(1 - cos phi_ext) phi_zpf^2
                       + (cos phi_ext / 2) phi_zpf^4]

    At zero flux this is the textbook ``sqrt(8 E_J E_C) - E_C`` (p = 1).
    """
    phi_zpf = phi_zpf_single_mode(e_c_ghz, e_j_ghz, e_l_ghz)
    omega = linear_mode_frequency_ghz(e_c_ghz, e_j_ghz, e_l_ghz)
    ce = math.cos(phi_ext_rad)
    return omega - e_j_ghz * ((1.0 - ce) * phi_zpf**2 + 0.5 * ce * phi_zpf**4)


def _ladder(cutoff: int) -> npt.NDArray[np.float64]:
    a = np.zeros((cutoff, cutoff))
    for n in range(1, cutoff):
        a[n - 1, n] = math.sqrt(n)
    return a


def _full_cosine_eigenvalues(
    e_c_ghz: float,
    e_j_ghz: float,
    e_l_ghz: float,
    phi_ext_rad: float,
    fock_cutoff: int,
    count: int = 4,
) -> npt.NDArray[np.float64]:
    """Lowest ``count`` eigenvalues (GHz) of the P7 full-cosine Hamiltonian.

    ``H = w a^dagger a - E_J [cos(phi_op - phi_ext) + phi_op^2 / 2]`` with
    ``phi_op = phi_zpf (a + a^dagger)`` and the cosine as a matrix
    exponential (P7 Eq. 16-17). Energies are relative to the dropped
    zero-point ``w / 2``; gaps are unaffected.
    """
    phi_zpf = phi_zpf_single_mode(e_c_ghz, e_j_ghz, e_l_ghz)
    omega = linear_mode_frequency_ghz(e_c_ghz, e_j_ghz, e_l_ghz)
    a = _ladder(fock_cutoff)
    phi_op = phi_zpf * (a.T + a)
    phi2 = phi_op @ phi_op
    eye = np.eye(fock_cutoff)
    displaced = phi_op - phi_ext_rad * eye
    cos_op = (expm(1j * displaced) + expm(-1j * displaced)) / 2.0
    hamiltonian = omega * (a.T @ a) - e_j_ghz * (cos_op.real + 0.5 * phi2)
    hermitian_residual = float(np.max(np.abs(hamiltonian - hamiltonian.T)))
    scale = max(1.0, float(np.max(np.abs(hamiltonian))))
    if hermitian_residual > 32 * np.finfo(float).eps * scale:
        raise ValueError(
            f"full-cosine Hamiltonian not Hermitian within roundoff: "
            f"residual {hermitian_residual:.3e} vs bound "
            f"{32 * np.finfo(float).eps * scale:.3e}"
        )
    return np.linalg.eigvalsh(hamiltonian)[:count]


class FullCosineResult(BaseModel):
    """One full-cosine (or quartic, for the switch record) EPR evaluation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = Field(default=FULL_COSINE_SCHEMA)
    e_c_ghz: float = Field(gt=0)
    e_j_ghz: float = Field(gt=0)
    e_l_ghz: float = Field(ge=0)
    phi_ext_rad: float = Field(default=0.0)
    phi_zpf: float = Field(ge=0, description="EPR zero-point phase (P7 Eq. 12).")
    branch: str = Field(description='"fourth_order" | "full_cosine" (switch at 0.3).')
    f01_ghz: float
    f12_ghz: float | None = Field(default=None)
    levels_ghz: list[float] = Field(default_factory=list)
    fock_cutoff: int | None = Field(
        default=None, description="Fock states per mode (full-cosine only)."
    )
    convergence_drift_rel: float | None = Field(
        default=None,
        description="|f01(cutoff) - f01(cutoff+20)| / f01 (full-cosine only).",
    )
    method: str = Field(
        description="Quartic: Minev first-order perturbation. Full-cosine: "
        "P7 matrix-exponential cosine, Fock diagonalisation."
    )
    status: str = Field(
        default="ANALYTICAL_ONLY",
        description="ANALYTICAL_ONLY: Hamiltonian from caller-supplied "
        "energies, no EM-extracted participation. Never field-solved.",
    )
    assumptions: list[str] = Field(default_factory=list)
    provenance: dict[str, str] = Field(default_factory=dict)


def full_cosine_spectrum(
    e_c_ghz: float,
    e_j_ghz: float,
    e_l_ghz: float = 0.0,
    phi_ext_rad: float = 0.0,
    fock_cutoff: int = FOCK_CUTOFF_DEFAULT,
) -> FullCosineResult:
    """Full-cosine EPR spectrum for one junction, one mode (P7 method).

    Refuses ``E_L == 0`` with ``phi_zpf > 0.5`` (band artefact — see the
    module docstring) and refuses to return a result when the Fock-cutoff
    convergence check drifts by more than 1%.
    """
    phi_zpf = phi_zpf_single_mode(e_c_ghz, e_j_ghz, e_l_ghz)
    if e_l_ghz == 0.0 and phi_zpf > PHI_ZPF_TRANSMON_FOCK_LIMIT:
        raise ValueError(
            f"E_L == 0 with phi_zpf = {phi_zpf:.2f} > "
            f"{PHI_ZPF_TRANSMON_FOCK_LIMIT}: the Fock construction on the real "
            "line sees the multi-well band structure of -E_J cos(phi) and the "
            "lowest gap collapses to a tunnel splitting; use a charge-basis "
            "diagonalisation (scqubits cross-check) instead"
        )
    if fock_cutoff < 10:
        raise ValueError(f"fock_cutoff too small: {fock_cutoff}")
    levels = _full_cosine_eigenvalues(
        e_c_ghz, e_j_ghz, e_l_ghz, phi_ext_rad, fock_cutoff, count=4
    )
    check = _full_cosine_eigenvalues(
        e_c_ghz, e_j_ghz, e_l_ghz, phi_ext_rad,
        fock_cutoff + FOCK_CONVERGENCE_OFFSET, count=2,
    )
    f01 = float(levels[1] - levels[0])
    f01_check = float(check[1] - check[0])
    drift = abs(f01 - f01_check) / abs(f01) if f01 != 0 else float("inf")
    if drift > FOCK_CONVERGENCE_TOL_REL:
        raise ValueError(
            f"Fock-cutoff convergence failed: f01({fock_cutoff}) = {f01:.4f} GHz vs "
            f"f01({fock_cutoff + FOCK_CONVERGENCE_OFFSET}) = {f01_check:.4f} GHz "
            f"(drift {drift * 100:.2f}% > 1%)"
        )
    return FullCosineResult(
        e_c_ghz=e_c_ghz,
        e_j_ghz=e_j_ghz,
        e_l_ghz=e_l_ghz,
        phi_ext_rad=phi_ext_rad,
        phi_zpf=phi_zpf,
        branch="full_cosine",
        f01_ghz=f01,
        f12_ghz=float(levels[2] - levels[1]),
        levels_ghz=[float(v) for v in levels],
        fock_cutoff=fock_cutoff,
        convergence_drift_rel=drift,
        method="P7 full cosine: matrix-exponential cos(phi - phi_ext) in the "
        "Fock basis, exact diagonalisation (Yilmaz et al., arXiv:2411.15039, "
        "Eq. 16-17); Fock cutoff "
        f"{fock_cutoff} states/mode (P7 Sec. IV)",
        assumptions=[
            "Single junction, single mode; H = 4 E_C n^2 + (E_L/2) phi^2 "
            "- E_J cos(phi - phi_ext), h = 1 units, energies in GHz.",
            "Linear mode from the quadratic part only; the full cosine is "
            "kept exactly (no Taylor truncation).",
            f"Fock cutoff {fock_cutoff} states/mode; convergence drift vs "
            f"cutoff+{FOCK_CONVERGENCE_OFFSET} is {drift * 100:.4f}% (must be < 1%).",
        ],
        provenance={
            "reference": "Yilmaz et al., arXiv:2411.15039 (P7)",
            "branch_rule": f"phi_zpf > {PHI_ZPF_SWITCH} -> full_cosine",
        },
    )


def analyze_junction(
    e_c_ghz: float,
    e_j_ghz: float,
    e_l_ghz: float = 0.0,
    phi_ext_rad: float = 0.0,
    *,
    method: str = "auto",
    fock_cutoff: int = FOCK_CUTOFF_DEFAULT,
) -> FullCosineResult:
    """Evaluate one junction with the branch selected by ``phi_zpf``.

    ``method="auto"`` (default) applies the frozen switch rule. An explicit
    ``method="fourth_order"`` above the threshold raises instead of
    silently returning a wrong answer; ``method="full_cosine"`` always uses
    the exact cosine. A ``UserWarning`` is emitted whenever the quartic
    branch is used within a factor of 1.5 of the threshold (``phi_zpf`` in
    (0.2, 0.3]) as a reminder that the next design step may need the
    full-cosine branch.
    """
    if method not in ("auto", "fourth_order", "full_cosine"):
        raise ValueError(f"unknown method: {method!r}")
    phi_zpf = phi_zpf_single_mode(e_c_ghz, e_j_ghz, e_l_ghz)
    branch = method if method != "auto" else select_epr_branch(phi_zpf)
    if branch == "fourth_order" and phi_zpf > PHI_ZPF_SWITCH:
        raise ValueError(
            f"refusing quartic EPR at phi_zpf = {phi_zpf:.3f} > "
            f"{PHI_ZPF_SWITCH}: the quartic expansion fails silently here "
            "(P7 fluxonium: +394% f01 error at half flux); use "
            "method='full_cosine'"
        )
    if branch == "fourth_order" and phi_zpf > 0.2:
        warnings.warn(
            f"quartic EPR at phi_zpf = {phi_zpf:.3f}, within 1.5x of the "
            f"{PHI_ZPF_SWITCH} switch threshold; verify against the "
            "full-cosine branch before relying on this number",
            UserWarning,
            stacklevel=2,
        )
    if branch == "full_cosine":
        return full_cosine_spectrum(
            e_c_ghz, e_j_ghz, e_l_ghz, phi_ext_rad, fock_cutoff=fock_cutoff
        )
    f01 = fourth_order_f01_ghz(e_c_ghz, e_j_ghz, e_l_ghz, phi_ext_rad)
    return FullCosineResult(
        e_c_ghz=e_c_ghz,
        e_j_ghz=e_j_ghz,
        e_l_ghz=e_l_ghz,
        phi_ext_rad=phi_ext_rad,
        phi_zpf=phi_zpf,
        branch="fourth_order",
        f01_ghz=f01,
        f12_ghz=None,
        levels_ghz=[],
        fock_cutoff=None,
        convergence_drift_rel=None,
        method="Minev et al. 2021 quartic EPR, first-order perturbation "
        "theory (textlayout.quantum.epr formulas)",
        assumptions=[
            "Single junction, single mode; quartic expansion of the "
            "junction cosine, first-order perturbation theory.",
            f"phi_zpf = {phi_zpf:.4f} <= {PHI_ZPF_SWITCH} (switch rule); "
            "quartic f01 error is < 0.1% in this range (transmon family, "
            "zero flux; see docs/design/full-cosine-epr-v1.md).",
        ],
        provenance={
            "reference": "Minev et al., npj Quantum Inf. 7, 131 (2021)",
            "branch_rule": f"phi_zpf <= {PHI_ZPF_SWITCH} -> fourth_order",
        },
    )


__all__ = [
    "FOCK_CONVERGENCE_OFFSET",
    "FOCK_CONVERGENCE_TOL_REL",
    "FOCK_CUTOFF_DEFAULT",
    "FULL_COSINE_SCHEMA",
    "PHI_ZPF_SWITCH",
    "PHI_ZPF_TRANSMON_FOCK_LIMIT",
    "FullCosineResult",
    "analyze_junction",
    "fourth_order_f01_ghz",
    "full_cosine_spectrum",
    "linear_mode_frequency_ghz",
    "phi_zpf_from_participation",
    "phi_zpf_single_mode",
    "select_epr_branch",
]
