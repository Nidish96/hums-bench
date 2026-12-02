"""Machinery kinematics: bearing defect frequencies, gear mesh frequencies and the list
of characteristic frequencies of a subcomponent at a given speed.

Formulas (shaft frequency f_r, n rolling elements, ball diameter d, pitch diameter D,
contact angle φ):

    BPFO = n/2 · (1 − d/D·cosφ) · f_r      outer-race defect
    BPFI = n/2 · (1 + d/D·cosφ) · f_r      inner-race defect
    BSF  = D/(2d) · (1 − (d/D·cosφ)²) · f_r  rolling-element (ball) spin
    FTF  = 1/2 · (1 − d/D·cosφ) · f_r      cage (fundamental train)

Gear stage with z_in teeth on the input shaft (f_in) meshing with z_out teeth:

    f_out = f_in · z_in / z_out
    GMF   = z_in · f_in = z_out · f_out
    f_HT  = GMF · N_a / (z_in · z_out),  N_a = gcd(z_in, z_out)   hunting-tooth frequency

Local tooth damage modulates the mesh → sidebands at k·GMF ± m·f_in (pinion damage) or
± m·f_out (wheel damage).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional

from .config import BearingConfig, GearStageConfig, SubcomponentConfig

# ----------------------------------------------------------------------------- catalogue
# Only entries with widely published, verifiable geometry are included. Add your own
# bearings in the Kinematics dialog (geometry from the manufacturer's data sheet), or type
# the defect-frequency orders straight from the catalogue.
BEARING_CATALOG: Dict[str, dict] = {
    "6205-2RS (deep groove) – CWRU drive-end": dict(n_balls=9, ball_d=7.94, pitch_d=39.04, contact_deg=0.0),
    "6203-2RS (deep groove) – CWRU fan-end": dict(n_balls=8, ball_d=6.75, pitch_d=28.50, contact_deg=0.0),
}


def bearing_orders(b: BearingConfig) -> Dict[str, float]:
    """Defect frequencies as multiples of the *bearing shaft* speed."""
    out = {}
    if b.n_balls > 0 and b.ball_d > 0 and b.pitch_d > 0:
        r = b.ball_d / b.pitch_d * math.cos(math.radians(b.contact_deg))
        out = {"BPFO": b.n_balls / 2 * (1 - r), "BPFI": b.n_balls / 2 * (1 + r),
               "BSF": b.pitch_d / (2 * b.ball_d) * (1 - r * r), "FTF": 0.5 * (1 - r)}
    for k in ("bpfo", "bpfi", "bsf", "ftf"):
        v = getattr(b, k, 0.0) or 0.0
        if v > 0:
            out[k.upper()] = v
    return out


def gear_info(g: GearStageConfig, ref_hz: float) -> Dict[str, float]:
    f_in = ref_hz * g.shaft_ratio
    f_out = f_in * g.z_in / max(g.z_out, 1)
    gmf = g.z_in * f_in
    na = math.gcd(int(g.z_in), int(g.z_out)) if g.z_in and g.z_out else 1
    return {"f_in": f_in, "f_out": f_out, "GMF": gmf, "f_HT": gmf * na / max(g.z_in * g.z_out, 1),
            "ratio": g.z_out / max(g.z_in, 1), "assembly_phases": na}


@dataclass
class CharFreq:
    component: str      # "Bearing Brg2", "Gear Stage 1", "Shaft"
    label: str          # "BPFO", "GMF", "2×GMF", "GMF−f_in", "1X"
    hz: float
    kind: str           # shaft | bearing | gear | sideband


def characteristic_frequencies(sub: SubcomponentConfig, rpm: Optional[float],
                               n_orders: int = 3, n_gmf: int = 3, n_sidebands: int = 2) -> List[CharFreq]:
    """All characteristic frequencies of a subcomponent at speed ``rpm`` (reference shaft)."""
    if not rpm:
        return []
    f_ref = rpm / 60.0
    out: List[CharFreq] = [CharFreq("Shaft", f"{k}X", k * f_ref, "shaft") for k in range(1, n_orders + 1)]
    for b in sub.bearings:
        fb = f_ref * b.shaft_ratio
        for lab, o in bearing_orders(b).items():
            out.append(CharFreq(f"Bearing {b.name}", lab, o * fb, "bearing"))
    for g in sub.gears:
        gi = gear_info(g, f_ref)
        if abs(g.shaft_ratio - 1.0) > 1e-9:
            out.append(CharFreq(f"Gear {g.name}", "f_in", gi["f_in"], "shaft"))
        out.append(CharFreq(f"Gear {g.name}", "f_out", gi["f_out"], "shaft"))
        for k in range(1, n_gmf + 1):
            lab = "GMF" if k == 1 else f"{k}×GMF"
            out.append(CharFreq(f"Gear {g.name}", lab, k * gi["GMF"], "gear"))
            for m in range(1, n_sidebands + 1):
                for sgn, s in ((-1, "−"), (1, "+")):
                    out.append(CharFreq(f"Gear {g.name}", f"{lab}{s}{m}f_in", k * gi["GMF"] + sgn * m * gi["f_in"], "sideband"))
    return out


def find_bearing(sub: SubcomponentConfig, name: str) -> Optional[BearingConfig]:
    return next((b for b in sub.bearings if b.name == name), None)


def find_gear(sub: SubcomponentConfig, name: str) -> Optional[GearStageConfig]:
    return next((g for g in sub.gears if g.name == name), None)
