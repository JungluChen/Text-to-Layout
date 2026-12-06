"""Touchstone 1.x S-parameter interchange (.s1p / .s2p).

This module preserves the full 1- or 2-port S-parameter matrix (unlike the
solver-extraction helper, which only needs S11/S21). It supports the option
line frequency units (Hz/kHz/MHz/GHz), RI/MA/DB data formats and reference
impedance used by ADS, HFSS and CST. Touchstone 2.x keyword files and
non-S parameter types are rejected honestly; scikit-rf (the optional ``rf``
extra) remains the route for those.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

TouchstoneFormat = Literal["RI", "MA", "DB"]
TouchstoneUnit = Literal["Hz", "kHz", "MHz", "GHz"]

_UNIT_SCALE: dict[str, float] = {"hz": 1.0, "khz": 1e3, "mhz": 1e6, "ghz": 1e9}
Matrix = tuple[tuple[complex, ...], ...]


@dataclass(frozen=True, slots=True)
class TouchstoneNetwork:
    """A validated 1- or 2-port S-parameter sweep."""

    frequencies_hz: tuple[float, ...]
    s_parameters: tuple[Matrix, ...]
    reference_ohm: float = 50.0

    def __post_init__(self) -> None:
        if not self.frequencies_hz:
            raise ValueError("Touchstone network needs at least one frequency sample")
        if len(self.frequencies_hz) != len(self.s_parameters):
            raise ValueError("Touchstone frequencies and S-parameter matrices differ in length")
        if not math.isfinite(self.reference_ohm) or self.reference_ohm <= 0:
            raise ValueError("Touchstone reference impedance must be positive and finite")
        if any(not math.isfinite(freq) or freq < 0 for freq in self.frequencies_hz):
            raise ValueError("Touchstone frequencies must be finite and non-negative")
        if any(
            current <= previous
            for previous, current in zip(self.frequencies_hz, self.frequencies_hz[1:])
        ):
            raise ValueError("Touchstone frequencies must be strictly increasing")
        port_count = self.port_count
        if port_count not in {1, 2}:
            raise ValueError("only 1- and 2-port Touchstone networks are supported")
        for matrix in self.s_parameters:
            if len(matrix) != port_count or any(len(row) != port_count for row in matrix):
                raise ValueError("Touchstone S-parameter matrices must be square and consistent")
            if any(
                not (math.isfinite(value.real) and math.isfinite(value.imag))
                for row in matrix
                for value in row
            ):
                raise ValueError("Touchstone S-parameters must be finite")

    @property
    def port_count(self) -> int:
        if not self.s_parameters:
            return 0
        return len(self.s_parameters[0])


def read_touchstone(path: str | Path) -> TouchstoneNetwork:
    """Read a .s1p/.s2p Touchstone 1.x file."""
    source = Path(path)
    port_count = {".s1p": 1, ".s2p": 2}.get(source.suffix.casefold())
    if port_count is None:
        raise ValueError(f"{source.name}: only .s1p and .s2p Touchstone files are supported")
    return parse_touchstone(
        source.read_text(encoding="utf-8"), port_count=port_count, name=source.name
    )


def parse_touchstone(text: str, *, port_count: int, name: str = "touchstone") -> TouchstoneNetwork:
    """Parse Touchstone 1.x text for a 1- or 2-port network."""
    if port_count not in {1, 2}:
        raise ValueError("only 1- and 2-port Touchstone networks are supported")
    scale = _UNIT_SCALE["ghz"]  # Touchstone defaults: GHz, MA, R 50.
    data_format = "ma"
    reference = 50.0
    values: list[float] = []
    for raw_line in text.splitlines():
        line = raw_line.split("!", 1)[0].strip()
        if not line:
            continue
        if line.startswith("["):
            raise ValueError(f"{name}: Touchstone 2.x keyword files are not supported")
        if line.startswith("#"):
            scale, data_format, reference = _parse_option_line(line, name)
            continue
        try:
            values.extend(float(token) for token in line.split())
        except ValueError as exc:
            raise ValueError(f"{name}: non-numeric Touchstone data {line!r}") from exc
    row_width = 1 + 2 * port_count * port_count
    if not values or len(values) % row_width:
        raise ValueError(
            f"{name}: {port_count}-port Touchstone data must contain complete "
            f"{row_width}-value rows (noise parameters are not supported)"
        )
    frequencies: list[float] = []
    matrices: list[Matrix] = []
    for start in range(0, len(values), row_width):
        row = values[start : start + row_width]
        frequencies.append(row[0] * scale)
        pairs = [_pair(row[index], row[index + 1], data_format) for index in range(1, row_width, 2)]
        if port_count == 1:
            matrices.append(((pairs[0],),))
        else:
            # Touchstone 2-port order is S11, S21, S12, S22.
            s11, s21, s12, s22 = pairs
            matrices.append(((s11, s12), (s21, s22)))
    network = TouchstoneNetwork(tuple(frequencies), tuple(matrices), reference)
    if network.port_count != port_count:  # pragma: no cover - construction invariant
        raise ValueError(f"{name}: inconsistent Touchstone port count")
    return network


def render_touchstone(
    network: TouchstoneNetwork,
    *,
    data_format: TouchstoneFormat = "RI",
    unit: TouchstoneUnit = "GHz",
) -> str:
    """Render a network as Touchstone 1.x text.

    RI output uses ``repr`` floats, so an RI write/read round trip is exact.
    MA/DB are provided for tools that prefer them and round-trip to floating
    point precision; DB cannot represent an exact zero magnitude and raises.
    """
    if network.port_count not in {1, 2}:
        raise ValueError("only 1- and 2-port Touchstone networks are supported")
    scale = _UNIT_SCALE[unit.casefold()]
    lines = [
        "! Text-to-Layout Touchstone export",
        f"# {unit} S {data_format} R {network.reference_ohm!r}",
    ]
    for frequency, matrix in zip(network.frequencies_hz, network.s_parameters):
        if network.port_count == 1:
            ordered = [matrix[0][0]]
        else:
            ordered = [matrix[0][0], matrix[1][0], matrix[0][1], matrix[1][1]]
        fields = [repr(frequency / scale)]
        for value in ordered:
            fields.extend(_format_pair(value, data_format))
        lines.append(" ".join(fields))
    return "\n".join(lines) + "\n"


def write_touchstone(
    network: TouchstoneNetwork,
    path: str | Path,
    *,
    data_format: TouchstoneFormat = "RI",
    unit: TouchstoneUnit = "GHz",
) -> Path:
    """Write ``network`` to a .s1p/.s2p path matching its port count."""
    out = Path(path)
    expected = f".s{network.port_count}p"
    if out.suffix.casefold() != expected:
        raise ValueError(
            f"{out.name}: {network.port_count}-port network must use the {expected} extension"
        )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_touchstone(network, data_format=data_format, unit=unit), encoding="utf-8")
    return out


def _parse_option_line(line: str, name: str) -> tuple[float, str, float]:
    tokens = line[1:].casefold().split()
    parameters = set(tokens) & {"s", "y", "z", "h", "g"}
    if parameters and parameters != {"s"}:
        raise ValueError(f"{name}: only S-parameters are supported")
    units = [token for token in tokens if token in _UNIT_SCALE]
    formats = [token for token in tokens if token in {"ri", "ma", "db"}]
    if len(units) > 1 or len(formats) > 1:
        raise ValueError(f"{name}: conflicting Touchstone option line")
    scale = _UNIT_SCALE[units[0]] if units else _UNIT_SCALE["ghz"]
    data_format = formats[0] if formats else "ma"
    reference = 50.0
    if "r" in tokens:
        position = tokens.index("r") + 1
        if position >= len(tokens):
            raise ValueError(f"{name}: missing reference impedance in option line")
        reference = float(tokens[position])
    return scale, data_format, reference


def _pair(first: float, second: float, data_format: str) -> complex:
    if data_format == "ri":
        return complex(first, second)
    magnitude = 10 ** (first / 20.0) if data_format == "db" else first
    angle = math.radians(second)
    return magnitude * complex(math.cos(angle), math.sin(angle))


def _format_pair(value: complex, data_format: TouchstoneFormat) -> tuple[str, str]:
    if data_format == "RI":
        return repr(value.real), repr(value.imag)
    magnitude = abs(value)
    angle = math.degrees(math.atan2(value.imag, value.real))
    if data_format == "MA":
        return repr(magnitude), repr(angle)
    if magnitude == 0.0:
        raise ValueError("DB format cannot represent an exact zero S-parameter magnitude")
    return repr(20.0 * math.log10(magnitude)), repr(angle)
