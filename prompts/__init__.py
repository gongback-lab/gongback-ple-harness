# Copyright 2026 gongback
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Discipline knowledge packs and the shared engineering verification rules.

Four discipline packs live next to this file as Markdown:

    structural.md    Civil / structural steel, concrete, wind and seismic
    civil.md         geotechnical, site, earthwork, hydrology, estimates
    electrical.md    power systems, cables, protection, solar interconnection
    mechanical.md    HVAC, cooling water, pumping, MEP routing, heat rejection

`common.md` holds the rules every discipline shares: deliverable-first
behaviour, dimensional consistency, boundary conditions, back-calculation,
schema checks and honest partial answers.

`detect_discipline` scores task text against keyword tables so the Plan stage
can load the right pack without spending a model call.
"""

from __future__ import annotations

import pathlib
import re

PROMPT_DIR = pathlib.Path(__file__).resolve().parent
DISCIPLINES = ("structural", "civil", "electrical", "mechanical")

_TITLES = {
    "structural": "Structural engineering",
    "civil": "Civil engineering",
    "electrical": "Electrical engineering",
    "mechanical": "Mechanical engineering",
}

# Words that point at a discipline. Values are weights: a strong, unambiguous
# term (2.0-3.0) outweighs a generic one (0.5-1.0).
_KEYWORDS: dict[str, dict[str, float]] = {
    "structural": {
        "structural": 3.0,
        "steel": 2.0,
        "beam": 2.0,
        "column": 2.0,
        "girder": 2.0,
        "joist": 2.0,
        "roof deck": 2.5,
        "diaphragm": 3.0,
        "shear wall": 3.0,
        "seismic": 2.5,
        "wind load": 2.5,
        "wind": 1.0,
        "moment frame": 3.0,
        "bracing": 2.0,
        "weld": 2.0,
        "bolt": 1.5,
        "aisc": 3.0,
        "aci": 2.5,
        "asce": 2.0,
        "lrfd": 2.5,
        "asd": 1.5,
        "deflection": 2.0,
        "buckling": 2.0,
        "shoring": 2.5,
        "strut": 1.5,
        "excavation support": 3.0,
        "connection": 1.0,
        "load combination": 2.5,
        "frame": 1.0,
        "moment": 1.0,
        "rebar": 2.0,
        "concrete": 1.5,
        "post-tension": 2.5,
        "anchor": 1.5,
        "vibration": 1.5,
        "stiffness": 1.5,
        "sbc": 1.5,
        "ibc": 2.0,
    },
    "civil": {
        "civil": 3.0,
        "geotechnical": 3.0,
        "soil": 2.0,
        "clay": 2.0,
        "sand": 1.5,
        "settlement": 2.5,
        "footing": 2.5,
        "spread footing": 3.0,
        "aggregate pier": 3.0,
        "bearing capacity": 3.0,
        "foundation": 1.5,
        "earthwork": 2.5,
        "grading": 2.0,
        "compaction": 2.5,
        "proctor": 3.0,
        "fill": 1.5,
        "slope stability": 3.0,
        "retaining wall": 2.5,
        "drainage": 2.0,
        "stormwater": 2.5,
        "hydrology": 2.5,
        "spillway": 3.0,
        "dam": 2.0,
        "erosion": 2.0,
        "manning": 2.5,
        "landscape": 3.0,
        "site": 1.5,
        "site design": 2.5,
        "site model": 2.5,
        "street-tree": 2.5,
        "street tree": 2.5,
        "irrigation": 2.0,
        "survey": 1.5,
        "quantity": 1.0,
        "estimate": 1.5,
        "ifc": 0.5,
        "bim": 1.0,
        "pavement": 2.0,
        "asphalt": 2.0,
        "utility": 1.0,
        "trench": 1.5,
        "permit": 1.0,
        "zoning": 1.5,
        "wetland": 2.0,
        "environmental": 1.0,
    },
    "electrical": {
        "electrical": 3.0,
        "electric": 2.5,
        "voltage": 2.5,
        "voltage drop": 3.0,
        "cable": 2.5,
        "conductor": 2.0,
        "ampacity": 3.0,
        "breaker": 2.5,
        "circuit": 1.5,
        "feeder": 2.5,
        "branch circuit": 2.5,
        "panelboard": 3.0,
        "switchgear": 3.0,
        "transformer": 3.0,
        "substation": 3.0,
        "short circuit": 3.0,
        "fault current": 3.0,
        "protection": 1.0,
        "relay": 2.0,
        "coordination": 1.5,
        "arc flash": 3.0,
        "power factor": 2.5,
        "kva": 2.5,
        "kw": 1.0,
        "kwh": 1.0,
        "motor": 1.5,
        "generator": 2.0,
        "backfeed": 3.0,
        "energization": 3.0,
        "solar": 3.0,
        "photovoltaic": 3.0,
        "pv": 1.5,
        "inverter": 2.5,
        "interconnection": 2.5,
        "witness test": 2.0,
        "nec": 2.5,
        "kec": 2.5,
        "lighting": 1.5,
        "lux": 1.5,
        "conduit": 2.0,
        "grounding": 2.5,
        "bonding": 2.0,
        "medium voltage": 3.0,
        "mv": 1.5,
        "lv": 1.5,
        "switchboard": 2.5,
        "load calculation": 2.0,
        "harmonics": 2.0,
        "ups": 2.0,
        "battery": 1.5,
    },
    "mechanical": {
        "mechanical": 3.0,
        "hvac": 3.0,
        "chiller": 3.0,
        "cooling": 2.0,
        "cooling water": 3.0,
        "cooling tower": 3.0,
        "heat rejection": 3.0,
        "heat load": 2.5,
        "pump": 2.5,
        "pumping": 2.5,
        "npsh": 3.0,
        "head": 1.0,
        "flow rate": 1.5,
        "fan": 2.0,
        "airflow": 2.0,
        "cfm": 2.0,
        "duct": 2.5,
        "hvac duct": 3.0,
        "pipe": 1.5,
        "piping": 2.0,
        "pipe stress": 2.5,
        "mep": 3.0,
        "clash": 2.5,
        "clash-free": 3.0,
        "routing": 2.0,
        "flush": 2.0,
        "water treatment": 2.5,
        "chemical": 1.0,
        "steam": 2.0,
        "boiler": 2.5,
        "chilled water": 3.0,
        "condenser water": 3.0,
        "refrigerant": 2.5,
        "thermal": 1.5,
        "insulation": 1.5,
        "ashrae": 2.5,
        "smacna": 2.5,
        "life-cycle cost": 2.0,
        "life cycle cost": 2.0,
        "lcc": 2.0,
        "nvp": 1.0,
        "npv": 1.5,
        "device takeoff": 2.5,
        "takeoff": 1.5,
        "equipment schedule": 2.0,
        "energy": 1.0,
        "efficiency": 1.0,
        "pressure drop": 2.5,
        "valve": 1.5,
        "damper": 2.0,
        "compressor": 2.0,
        "data hall": 1.5,
        "data center": 1.0,
        "heat exchanger": 2.5,
    },
}

_WORD_RE = re.compile(r"[a-z0-9]+(?:[-'][a-z0-9]+)*")


def _read(name: str) -> str:
  path = PROMPT_DIR / name
  try:
    return path.read_text(encoding="utf-8")
  except OSError:
    return ""


def load_common() -> str:
  """Returns the shared engineering verification rules (`common.md`)."""
  return _read("common.md").strip()


def load_discipline(discipline: str | None) -> str:
  """Returns one discipline pack, or "" when the discipline is unknown."""
  if discipline not in DISCIPLINES:
    return ""
  return _read(f"{discipline}.md").strip()


def load(discipline: str | None) -> str:
  """Returns the common rules followed by the discipline pack, if any."""
  parts = [load_common()]
  pack = load_discipline(discipline)
  if pack:
    parts.append(pack)
  return "\n\n---\n\n".join(p for p in parts if p)


def title(discipline: str | None) -> str:
  """Returns the human-readable title of a discipline, or "General"."""
  return _TITLES.get(discipline or "", "General")


def detect_discipline(text: str) -> str | None:
  """Scores `text` against the four keyword tables and returns the best one.

  Multi-word phrases are matched as substrings; single words must match a
  whole token so "steel" does not fire on "steely". Returns `None` when no
  discipline scores above 0.5.
  """
  low = " " + re.sub(r"\s+", " ", (text or "").lower()) + " "
  scores: dict[str, float] = {}
  for name, words in _KEYWORDS.items():
    score = 0.0
    for word, weight in words.items():
      if " " in word or "-" in word:
        hits = low.count(word)
      else:
        hits = sum(1 for tok in _WORD_RE.findall(low) if tok == word)
      if hits:
        score += weight * min(hits, 3)
    scores[name] = score
  best = max(scores, key=lambda k: scores[k])
  return best if scores[best] > 0.5 else None
