"""Probe ring-down resonance extraction (showcase 05) and its canonical build.

The 05 headline value is re-derived from committed ``res_ut`` probe time
series, not from S-parameters: the committed Touchstone is the superseded
2026-07-05 run (401/401 samples NaN), and a directly driven resonator has no
meaningful S21. These tests pin the extractor's behaviour -- the exact
re-extracted frequency, the SNR and band-edge gates that refuse noise or a
sweep edge -- and the canonical record built from it.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from textlayout.simulation.runners import extract_resonance_from_probe_ringdown

ROOT = Path(__file__).resolve().parents[2]
SHOWCASE = ROOT / "examples" / "showcase" / "05_quarter_wave_resonator_6ghz"
PROBE_DIR = SHOWCASE / "extraction" / "probe_ringdown"


class TestProbeRingdownExtractor:
    def test_headline_run_re_extracts_6_ghz(self) -> None:
        result = extract_resonance_from_probe_ringdown(PROBE_DIR / "res_ut_longq.txt")
        assert result["resonance_frequency_ghz"] == pytest.approx(6.000324, rel=1e-6)
        assert result["snr"] == pytest.approx(230.6, rel=0.01)
        assert result["n_tail_samples"] == pytest.approx(2330, rel=0.01)

    def test_lossy_runs_and_port_control_agree_within_0p1_percent(self) -> None:
        values = {}
        for name in ("res_ut_lossy.txt", "res_ut_63k.txt", "port_ut1_longq.txt"):
            values[name] = extract_resonance_from_probe_ringdown(PROBE_DIR / name)[
                "resonance_frequency_ghz"
            ]
        assert values["res_ut_lossy.txt"] == pytest.approx(6.000327, rel=1e-6)
        assert values["res_ut_63k.txt"] == pytest.approx(6.000247, rel=1e-6)
        assert values["port_ut1_longq.txt"] == pytest.approx(6.000357, rel=1e-6)
        spread = (max(values.values()) - min(values.values())) / 6.0 * 100.0
        assert spread < 0.1

    def test_pure_noise_has_no_resonance(self, tmp_path: Path) -> None:
        rng = np.random.default_rng(0)
        times = np.arange(2403) * 13.886e-12
        volts = rng.normal(0.0, 1e-9, size=len(times))
        path = tmp_path / "noise.txt"
        np.savetxt(path, np.column_stack([times, volts]))
        with pytest.raises(ValueError, match="SNR"):
            extract_resonance_from_probe_ringdown(path)

    @pytest.mark.parametrize(
        "tone_ghz",
        [2.0, 2.5, 2.91, 2.95, 9.5, 10.5],
    )
    def test_out_of_band_tone_is_not_a_resonance(self, tmp_path: Path, tone_ghz: float) -> None:
        # A pure tone outside the 3-9 GHz search band must never read back
        # as an in-band resonance, however close it sits to the edge: its
        # first sidelobe lands a few unpadded bins inside the band.
        times = np.arange(2403) * 13.886e-12
        volts = 6e-5 * np.sin(2.0 * np.pi * tone_ghz * 1e9 * times)
        path = tmp_path / "edge.txt"
        np.savetxt(path, np.column_stack([times, volts]))
        with pytest.raises(ValueError, match="band edge"):
            extract_resonance_from_probe_ringdown(path)

    def test_stronger_out_of_band_tone_dominates(self, tmp_path: Path) -> None:
        # A weak genuine 6.0 GHz tone plus a 10x stronger 2.91 GHz tone:
        # the in-band peak is real but it is not the dominant coherent
        # peak, so it cannot be trusted as the resonator mode.
        times = np.arange(2403) * 13.886e-12
        volts = 6e-5 * np.sin(2.0 * np.pi * 2.91e9 * times) + 6e-6 * np.sin(
            2.0 * np.pi * 6.0e9 * times
        )
        path = tmp_path / "two_tone.txt"
        np.savetxt(path, np.column_stack([times, volts]))
        with pytest.raises(ValueError, match="outside the search band"):
            extract_resonance_from_probe_ringdown(path)

    def test_too_short_a_tail_is_refused(self, tmp_path: Path) -> None:
        times = np.arange(20) * 13.886e-12
        volts = np.sin(2.0 * np.pi * 6.0e9 * times)
        path = tmp_path / "short.txt"
        np.savetxt(path, np.column_stack([times, volts]))
        with pytest.raises(ValueError, match="tail samples"):
            extract_resonance_from_probe_ringdown(path)

    def test_missing_file_is_refused(self) -> None:
        with pytest.raises(ValueError, match="cannot read"):
            extract_resonance_from_probe_ringdown(PROBE_DIR / "does_not_exist.txt")


class TestProbeRingdownBounded:
    def test_committed_tails_are_bounded_not_growing(self) -> None:
        from textlayout.simulation.runners import check_probe_ringdown_bounded

        # lossless flat (~1.00), lossy decaying (< 1.0): both bounded
        expected = {
            "res_ut_longq.txt": pytest.approx(0.9996, rel=1e-3),
            "res_ut_lossy.txt": pytest.approx(0.9658, rel=1e-3),
            "res_ut_63k.txt": pytest.approx(0.8478, rel=1e-3),
            "port_ut1_longq.txt": pytest.approx(0.9996, rel=1e-3),
        }
        for name, ratio in expected.items():
            result = check_probe_ringdown_bounded(PROBE_DIR / name)
            assert result["bounded"] is True
            assert result["rms_ratio"] == ratio

    def test_growing_tail_is_not_bounded(self, tmp_path: Path) -> None:
        from textlayout.simulation.runners import check_probe_ringdown_bounded

        times = np.arange(2403) * 13.886e-12
        volts = 6e-5 * np.sin(2.0 * np.pi * 6.0e9 * times) * np.exp(times / 5e-9)
        path = tmp_path / "growing.txt"
        np.savetxt(path, np.column_stack([times, volts]))
        result = check_probe_ringdown_bounded(path)
        assert result["bounded"] is False
        assert result["rms_ratio"] > 1.5

    def test_decaying_tail_is_bounded(self, tmp_path: Path) -> None:
        from textlayout.simulation.runners import check_probe_ringdown_bounded

        times = np.arange(2403) * 13.886e-12
        volts = 6e-5 * np.sin(2.0 * np.pi * 6.0e9 * times) * np.exp(-times / 5e-9)
        path = tmp_path / "decaying.txt"
        np.savetxt(path, np.column_stack([times, volts]))
        assert check_probe_ringdown_bounded(path)["bounded"] is True


class TestProbeRingdownCanonicalBuild:
    def test_canonical_record_is_verified(self) -> None:
        from textlayout.evidence.build import RECIPES, build_canonical
        from textlayout.evidence.canonical import load_canonical

        committed = load_canonical(SHOWCASE / "evidence" / "canonical.json")
        fresh = build_canonical(SHOWCASE, ROOT, timestamp=committed.timestamp)
        assert fresh.status.value == "PHYSICS_VERIFIED"
        assert fresh.scientific_validation_level == "NUMERICALLY_CONVERGED"
        assert fresh.extracted_value == pytest.approx(6.000324, rel=1e-6)
        assert fresh.error_percent == pytest.approx(0.005394, rel=1e-3)
        assert fresh.target_tolerance_passed is True
        assert fresh.convergence is not None and fresh.convergence.converged is True
        assert fresh.evidence_id == committed.evidence_id
        assert fresh.output_file_hashes == committed.output_file_hashes
        assert "05_quarter_wave_resonator_6ghz" in RECIPES

    def test_recipe_binds_the_q_calibration(self) -> None:
        from textlayout.evidence.build import RECIPES

        config = RECIPES["05_quarter_wave_resonator_6ghz"].extraction_config
        calibration = config["q_calibration"]
        assert calibration["k"] == pytest.approx(1.44)
        assert calibration["q_measured"] == {"633000": 14190, "63300": 1448}

    def test_growing_tail_refuses_convergence(self, tmp_path: Path) -> None:
        """Frequency agreement must not promote a growing oscillation.

        A tmp showcase with the lossy series replaced by an exponentially
        growing 6 GHz tail still re-extracts the same f0 -- but the
        convergence check must refuse it, so build_canonical cannot
        promote it to PHYSICS_VERIFIED.
        """
        import shutil

        from textlayout.evidence.build import _probe_ringdown_convergence

        fake = tmp_path / "05_quarter_wave_resonator_6ghz"
        shutil.copytree(PROBE_DIR, fake / "extraction" / "probe_ringdown")
        series = np.loadtxt(
            fake / "extraction" / "probe_ringdown" / "res_ut_lossy.txt", comments="%"
        )
        times = series[:, 0]
        grown = series[:, 1] * np.exp(times / 5e-9)
        np.savetxt(
            fake / "extraction" / "probe_ringdown" / "res_ut_lossy.txt",
            np.column_stack([times, grown]),
        )
        convergence = _probe_ringdown_convergence(fake)
        assert convergence.converged is False
        assert any("grows" in note for note in convergence.notes)

    def test_run_manifest_lists_the_headline_run(self) -> None:
        manifest = json.loads((PROBE_DIR / "runs.json").read_text(encoding="utf-8"))
        assert manifest["headline_run"] == 47282151432
        run_ids = [run["github_run_id"] for run in manifest["runs"]]
        assert run_ids == [47269412171, 47282151432, 47326459820, 47446577815, 47446584658]
        assert manifest["q_calibration"]["k"] == pytest.approx(1.44)
