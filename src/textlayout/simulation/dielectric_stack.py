"""Multi-layer dielectric stacks for the openEMS geometry builder (fix F8).

A single-layer substrate is a modelling choice, not a property of the
device: the Goppl CPW misses its measured f0 by -11% on a single-layer Si
stack because the 550 nm thermal oxide is omitted. This module is the input
side of the fix -- a validated list of (epsilon_r, tan_delta, thickness)
layers, bottom to top, that the openEMS renderer stacks into boxes.

Loss tangents are carried per layer and rendered into the driver only when
non-zero (openEMS ``SetMaterialProperty`` ``TanD``); a layer with
``tan_delta == 0.0`` is an explicitly lossless layer, not an unmodelled one.
No value is invented here: the Goppl oxide layer is lossless in this model
because no measured tan_delta for it is on file.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class DielectricLayer:
    """One dielectric layer of a substrate stack, bottom to top.

    ``thickness_um`` is the layer's vertical extent; ``epsilon_r`` its
    relative permittivity; ``tan_delta`` its loss tangent (0.0 = lossless
    in this model).
    """

    epsilon_r: float
    tan_delta: float
    thickness_um: float

    def __post_init__(self) -> None:
        if not math.isfinite(self.epsilon_r) or self.epsilon_r < 1.0:
            raise ValueError(f"epsilon_r must be finite and >= 1, got {self.epsilon_r!r}")
        if not math.isfinite(self.tan_delta) or self.tan_delta < 0.0:
            raise ValueError(f"tan_delta must be finite and >= 0, got {self.tan_delta!r}")
        if not math.isfinite(self.thickness_um) or self.thickness_um <= 0:
            raise ValueError(f"thickness_um must be finite and > 0, got {self.thickness_um!r}")

    def to_dict(self) -> dict[str, float]:
        return {
            "epsilon_r": self.epsilon_r,
            "tan_delta": self.tan_delta,
            "thickness_um": self.thickness_um,
        }


def validate_stack(layers: list[DielectricLayer]) -> list[DielectricLayer]:
    """Reject an empty or mistyped stack; return the layers unchanged."""
    if not layers:
        raise ValueError("a dielectric stack needs at least one layer")
    for layer in layers:
        if not isinstance(layer, DielectricLayer):
            raise ValueError(f"stack entries must be DielectricLayer, got {type(layer).__name__}")
    return list(layers)


def stack_total_thickness_um(layers: list[DielectricLayer]) -> float:
    """Total stack thickness in um."""
    return sum(layer.thickness_um for layer in validate_stack(layers))


@dataclass(frozen=True)
class StackBox:
    """One layer's box in the FDTD domain: material + z interval."""

    name: str
    epsilon_r: float
    tan_delta: float
    z_min_um: float
    z_max_um: float


def stack_boxes(layers: list[DielectricLayer], *, z_base_um: float) -> list[StackBox]:
    """Lay the stack out bottom-to-top starting at ``z_base_um``.

    Layer 1 (the bulk substrate) sits on the base; each following layer sits
    on the previous one. Names are ``substrate_layer_1..N`` so the generated
    driver reads the same way for any stack depth.
    """
    boxes: list[StackBox] = []
    z = z_base_um
    for index, layer in enumerate(validate_stack(layers), 1):
        boxes.append(
            StackBox(
                name=f"substrate_layer_{index}",
                epsilon_r=layer.epsilon_r,
                tan_delta=layer.tan_delta,
                z_min_um=z,
                z_max_um=z + layer.thickness_um,
            )
        )
        z += layer.thickness_um
    return boxes


def render_stack_material_octave(boxes: list[StackBox]) -> list[str]:
    """Octave lines declaring each box's material (epsilon, loss if any)."""
    lines: list[str] = []
    for box in boxes:
        lines.append(f"CSX = AddMaterial(CSX, '{box.name}');")
        lines.append(
            f"CSX = SetMaterialProperty(CSX, '{box.name}', 'Epsilon', {box.epsilon_r:.12g});"
        )
        if box.tan_delta > 0:
            lines.append(
                f"CSX = SetMaterialProperty(CSX, '{box.name}', 'TanD', {box.tan_delta:.12g});"
            )
    return lines
