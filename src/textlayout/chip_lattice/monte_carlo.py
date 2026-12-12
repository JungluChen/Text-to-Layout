"""Seeded Monte Carlo collision-yield analysis across a qubit lattice.

Each Monte Carlo sample draws one frequency per node, independently, from
``N(target_freq_ghz, freq_sigma_mhz)`` — ``freq_sigma_mhz`` is the node's own
input (typically produced upstream by :mod:`textlayout.yield_model` from JJ
process variation) so this module stays decoupled from how that spread was
derived. Readout and coupler frequencies are treated as fixed (not resampled)
— a simplification stated explicitly in every result's assumptions list.

A chip sample is collision-free only if every rule in
:func:`textlayout.chip_lattice.collision.evaluate_collisions` passes for that
sample's frequency draw. Risky pairs are ranked by how often each specific
(node_a, node_b, rule) triple is the one that fails.
"""

from __future__ import annotations

import math
from collections import Counter

import numpy as np

from textlayout.chip_lattice.collision import analyze_nominal, evaluate_collisions
from textlayout.chip_lattice.models import ChipYieldResult, QubitLattice, RiskyPair


def pair_collision_probability(
    spacing_mhz: float, sigma_mhz: float, min_detuning_mhz: float
) -> float:
    """Analytic two-qubit collision probability for one pair.

    Two qubits with nominal spacing ``spacing_mhz`` and independent
    Gaussian spreads of ``sigma_mhz`` each: their detuning is
    N(spacing, sqrt(2)*sigma), so P(|detuning| < min_detuning) is the
    normal CDF difference below. This is the closed-form cross-check
    for the Monte Carlo curve — same inputs must agree within sampling
    noise — and the design-rule shortcut for a single pair. It ignores
    the two-photon / charge-parity hooks (those need the full rule
    evaluator) and any correlation between the two qubits' spreads.
    """
    for name, value in (
        ("spacing_mhz", spacing_mhz),
        ("sigma_mhz", sigma_mhz),
        ("min_detuning_mhz", min_detuning_mhz),
    ):
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite, got {value!r}")
    if sigma_mhz < 0:
        raise ValueError("sigma_mhz must be non-negative")
    if min_detuning_mhz < 0:
        raise ValueError("min_detuning_mhz must be non-negative")
    if sigma_mhz == 0.0:
        return 1.0 if abs(spacing_mhz) < min_detuning_mhz else 0.0
    spread = math.sqrt(2.0) * sigma_mhz

    def _phi(x: float) -> float:
        return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))

    return _phi((min_detuning_mhz - spacing_mhz) / spread) - _phi(
        (-min_detuning_mhz - spacing_mhz) / spread
    )


def yield_vs_spread(
    lattice: QubitLattice,
    sigmas_mhz: list[float],
    *,
    n_samples: int = 2000,
    seed: int = 1234,
) -> list[ChipYieldResult]:
    """Collision-free yield at each per-qubit frequency sigma.

    Every node gets the same ``freq_sigma_mhz`` (the sweep variable) and
    :func:`run_chip_collision_yield` is run per point with the same seed
    base offset by the point index, so the curve is reproducible and
    comparable across sigmas. The curve answers the design question the
    single-sigma run cannot: how much spread the lattice tolerates, and
    where yield collapses. Use :func:`sigma_for_target_yield` to read a
    spread budget off the curve.
    """
    if not sigmas_mhz:
        raise ValueError("sigmas_mhz must not be empty")
    # NaN passes `s < 0`, and a NaN spread would sample NaN frequencies
    # whose comparisons all evaluate to false — reporting a perfect
    # 100% yield for garbage input. Reject non-finite sigmas up front.
    if any(not math.isfinite(s) or s < 0 for s in sigmas_mhz):
        raise ValueError("sigmas must be finite and non-negative")
    results: list[ChipYieldResult] = []
    for index, sigma in enumerate(sigmas_mhz):
        swept = lattice.model_copy(
            update={
                "nodes": [
                    node.model_copy(update={"freq_sigma_mhz": sigma})
                    for node in lattice.nodes
                ]
            }
        )
        results.append(
            run_chip_collision_yield(
                swept, n_samples=n_samples, seed=seed + index
            )
        )
    return results


def sigma_for_target_yield(
    sigmas_mhz: list[float],
    results: list[ChipYieldResult],
    target_pct: float,
) -> float | None:
    """Largest sigma (MHz) whose collision-free yield is >= target.

    Linear interpolation between the bracketing curve points; returns
    None when even the smallest swept sigma misses the target, and the
    largest swept sigma when the whole curve clears it. ``sigmas_mhz``
    and ``results`` must come from the same :func:`yield_vs_spread`
    call, in ascending-sigma order.
    """
    if not 0.0 < target_pct <= 100.0:
        raise ValueError("target_pct must be in (0, 100]")
    if not results or len(sigmas_mhz) != len(results):
        raise ValueError("sigmas_mhz and results must be non-empty and aligned")
    yields = [r.collision_free_pct for r in results]
    if yields[0] < target_pct:
        return None
    for i in range(1, len(results)):
        if yields[i] < target_pct:
            y0, y1 = yields[i - 1], yields[i]
            s0, s1 = sigmas_mhz[i - 1], sigmas_mhz[i]
            if y0 == y1:
                return s0
            return s0 + (target_pct - y0) * (s1 - s0) / (y1 - y0)
    return sigmas_mhz[-1]


def _wilson_ci95(successes: int, n: int) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    z = 1.959963984540054
    phat = successes / n
    denom = 1.0 + z * z / n
    center = (phat + z * z / (2 * n)) / denom
    half = z * math.sqrt(phat * (1 - phat) / n + z * z / (4 * n * n)) / denom
    lower = max(0.0, center - half)
    upper = min(1.0, center + half)
    return (lower * 100.0 if lower > 1e-12 else 0.0, upper * 100.0 if upper < 1 - 1e-12 else 100.0)


def run_chip_collision_yield(
    lattice: QubitLattice, *, n_samples: int = 2000, seed: int = 1234
) -> ChipYieldResult:
    """Monte Carlo probability that ``lattice`` is collision-free end to end."""
    if n_samples < 100:
        raise ValueError("need at least 100 samples for a meaningful yield estimate")
    # model_copy(update=...) bypasses the node's field validation, so a
    # NaN/inf spread smuggled into a lattice would sample NaN
    # frequencies and report a spurious 100% yield. Guard here too.
    for node in lattice.nodes:
        if not math.isfinite(node.freq_sigma_mhz) or node.freq_sigma_mhz < 0:
            raise ValueError(
                f"node {node.qubit_id!r} has a non-finite or negative "
                f"freq_sigma_mhz: {node.freq_sigma_mhz!r}"
            )
    rng = np.random.default_rng(seed)

    node_ids = [node.qubit_id for node in lattice.nodes]
    means = np.array([node.target_freq_ghz for node in lattice.nodes])
    sigmas_ghz = np.array([node.freq_sigma_mhz / 1e3 for node in lattice.nodes])

    passes = 0
    pair_failures: Counter[tuple[str, str, str]] = Counter()
    pair_totals: Counter[tuple[str, str, str]] = Counter()

    for _ in range(n_samples):
        draw = rng.normal(means, sigmas_ghz)
        frequencies = dict(zip(node_ids, draw, strict=True))
        findings = evaluate_collisions(lattice, frequencies)
        sample_ok = True
        for finding in findings:
            key = (finding.node_a, finding.node_b, finding.rule)
            pair_totals[key] += 1
            if finding.violated:
                pair_failures[key] += 1
                sample_ok = False
        if sample_ok:
            passes += 1

    risky_pairs = sorted(
        (
            RiskyPair(
                node_a=node_a,
                node_b=node_b,
                rule=rule,
                collision_probability=pair_failures[(node_a, node_b, rule)] / n_samples,
            )
            for (node_a, node_b, rule) in pair_totals
            if pair_failures[(node_a, node_b, rule)] > 0
        ),
        key=lambda pair: pair.collision_probability,
        reverse=True,
    )

    return ChipYieldResult(
        lattice_name=lattice.name,
        n_samples=n_samples,
        seed=seed,
        collision_free_pct=passes / n_samples * 100.0,
        collision_free_ci95_pct=_wilson_ci95(passes, n_samples),
        risky_pairs=risky_pairs,
        nominal_report=analyze_nominal(lattice),
        assumptions=[
            "Each node's frequency is drawn independently from "
            "N(target_freq_ghz, freq_sigma_mhz); freq_sigma_mhz is an input, "
            "typically produced upstream by textlayout.yield_model.",
            "Readout and coupler frequencies are treated as FIXED (not resampled).",
            "A chip sample passes only if every collision rule holds for every "
            "edge/node simultaneously.",
            "No correlated wafer-common factor across nodes in this module — "
            "if that correlation matters, derive freq_sigma_mhz including it "
            "upstream before calling this analysis.",
        ],
        provenance={
            "engine": "textlayout.chip_lattice.monte_carlo",
            "sampling": "numpy.random.default_rng",
        },
        synthetic=True,
    )
