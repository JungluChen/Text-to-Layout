"""Typed parameters for process test structures (what you don't know, you measure).

A test structure turns an unknown process parameter into a readable
pattern: overlay error, undercut, min spacing, junction size, dose.
Each kind ships with its reading rule in the generator metadata — a test
structure without a stated reading rule is decoration.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

TestStructureKind = Literal["vernier", "dose_matrix", "spacing_sweep", "junction_sweep"]


class ProcessTestStructureSpec(BaseModel):
    """Parameters for one process test structure.

    All fields carry defaults so a CLI call needs only ``--kind`` plus the
    parameter under test; the validator enforces the per-kind ranges.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: TestStructureKind = Field(description="What the structure measures.")

    # --- vernier (overlay error) ---
    vernier_pitch_um: float = Field(default=10.0, gt=0, description="Vernier fixed-scale pitch (µm).")
    vernier_step_um: float = Field(default=0.1, gt=0, description="Vernier resolution per tick (µm).")
    vernier_ticks: int = Field(default=11, ge=3, le=51, description="Ticks per scale (odd, centred).")
    vernier_line_um: float = Field(default=1.0, gt=0, description="Vernier tick line width (µm).")

    # --- dose matrix (dose → CD) ---
    dose_columns: int = Field(default=5, ge=2, le=12, description="Dose steps across (columns).")
    dose_rows: int = Field(default=3, ge=1, le=12, description="Repeat rows (identical dose per column).")
    dose_base_um: float = Field(default=10.0, gt=0, description="Feature size at dose factor 1.0 (µm).")
    dose_start: float = Field(default=0.8, gt=0, description="Relative dose of the first column.")
    dose_step: float = Field(default=0.1, gt=0, description="Relative dose increment per column.")
    dose_pitch_um: float = Field(default=30.0, gt=0, description="Matrix pitch (µm).")

    # --- spacing sweep (min spacing) ---
    sweep_line_width_um: float = Field(default=2.0, gt=0, description="Sweep line width (µm).")
    sweep_gap_start_um: float = Field(default=0.5, gt=0, description="First gap (µm).")
    sweep_gap_step_um: float = Field(default=0.5, gt=0, description="Gap increment (µm).")
    sweep_count: int = Field(default=8, ge=2, le=20, description="Number of gaps.")
    sweep_length_um: float = Field(default=100.0, gt=0, description="Line length (µm).")

    # --- junction sweep (junction size) ---
    junction_start_um: float = Field(default=0.1, gt=0, description="Smallest junction side (µm).")
    junction_step_um: float = Field(default=0.1, gt=0, description="Junction size increment (µm).")
    junction_count: int = Field(default=8, ge=2, le=20, description="Number of junction sizes.")
    junction_pitch_um: float = Field(default=20.0, gt=0, description="Sweep pitch (µm).")

    metal: str = Field(default="M1")
    metal2: str = Field(default="M2")
    junction_layer: str = Field(default="JJ")

    @model_validator(mode="after")
    def _kind_ranges(self) -> ProcessTestStructureSpec:
        if self.kind == "vernier":
            if self.vernier_ticks % 2 == 0:
                raise ValueError("vernier_ticks must be odd (centred scale)")
            if self.vernier_step_um >= self.vernier_pitch_um:
                raise ValueError("vernier_step_um must be smaller than vernier_pitch_um")
        if self.kind == "dose_matrix":
            if self.dose_pitch_um <= self.dose_base_um * (self.dose_start + self.dose_step * (self.dose_columns - 1)):
                raise ValueError("dose_pitch_um must exceed the largest dose-scaled feature")
        if self.kind == "spacing_sweep":
            if self.sweep_gap_start_um >= self.sweep_line_width_um * 4:
                raise ValueError("sweep_gap_start_um is implausibly large for a min-spacing sweep")
        if self.kind == "junction_sweep":
            if self.junction_pitch_um <= self.junction_start_um + self.junction_step_um * (self.junction_count - 1):
                raise ValueError("junction_pitch_um must exceed the largest junction")
        return self
