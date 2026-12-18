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

"""Unit and dimensional-analysis checker for engineering claims.

The checker parses quantities such as ``"12.5 kN/m^2"`` into a value in SI
base units and a dimension vector over (M, L, T, I, Θ, N, J). It can:

- compare the dimensions of two quantities or expressions,
- convert between compatible units,
- verify dimension equations such as ``"N = kg*m/s^2"`` or ``"W = V*A"``,
- verify a list of JSON claims written by the agent to
  ``<workdir>/.harness_claims.json`` (dimension equality, numeric
  equivalence within a relative tolerance, and optional bounds).

Pure standard library; no third-party dependency.
"""

from __future__ import annotations

import dataclasses
import json
import math
import re
from typing import Any, Iterable

# Base dimensions in order: mass, length, time, current, temperature,
# amount of substance, luminous intensity.
NAMES = ("M", "L", "T", "I", "Θ", "N", "J")


class UnitError(ValueError):
  """Raised when a unit string cannot be parsed or dimensions disagree."""


@dataclasses.dataclass(frozen=True)
class Dimension:
  """Exponent vector over the seven SI base dimensions."""

  exps: tuple[float, ...] = (0.0,) * 7

  def __mul__(self, other: "Dimension") -> "Dimension":
    return Dimension(tuple(a + b for a, b in zip(self.exps, other.exps)))

  def __truediv__(self, other: "Dimension") -> "Dimension":
    return Dimension(tuple(a - b for a, b in zip(self.exps, other.exps)))

  def __pow__(self, power: float) -> "Dimension":
    return Dimension(tuple(a * power for a in self.exps))

  def __eq__(self, other: object) -> bool:
    if not isinstance(other, Dimension):
      return NotImplemented
    return all(abs(a - b) < 1e-9 for a, b in zip(self.exps, other.exps))

  def __hash__(self) -> int:
    return hash(tuple(round(a, 9) for a in self.exps))

  def dimensionless(self) -> bool:
    """True when every exponent is zero."""
    return all(abs(a) < 1e-9 for a in self.exps)

  def __str__(self) -> str:
    parts = [
        f"{name}^{round(exp):g}" if abs(exp - round(exp)) < 1e-9
        else f"{name}^{exp:g}"
        for name, exp in zip(NAMES, self.exps)
        if abs(exp) > 1e-9
    ]
    return " ".join(parts) if parts else "1 (dimensionless)"


def dim(**kw: float) -> Dimension:
  """Builds a Dimension from keyword exponents, e.g. ``dim(M=1, L=1, T=-2)``."""
  values = [0.0] * 7
  for key, value in kw.items():
    values[NAMES.index(key)] = float(value)
  return Dimension(tuple(values))


ZERO = Dimension()

# ---------------------------------------------------------------------------
# Unit registry: name -> (factor to SI base units, Dimension)
# ---------------------------------------------------------------------------

_UNITS: dict[str, tuple[float, Dimension]] = {}


def _add(names: Iterable[str], factor: float, dimension: Dimension) -> None:
  for name in names:
    _UNITS[name] = (factor, dimension)


# SI base and derived
_add(["1", "ea", "each", "pcs", "unitless", "rad"], 1.0, ZERO)
_add(["%", "percent", "pct"], 0.01, ZERO)
_add(["ppm"], 1e-6, ZERO)
_add(["m", "meter", "metre"], 1.0, dim(L=1))
_add(["in", "inch"], 0.0254, dim(L=1))
_add(["ft", "foot", "feet"], 0.3048, dim(L=1))
_add(["yd", "yard"], 0.9144, dim(L=1))
_add(["mi", "mile"], 1609.344, dim(L=1))
_add(["nmi"], 1852.0, dim(L=1))
_add(["kg", "kilogram"], 1.0, dim(M=1))
_add(["g", "gram"], 1e-3, dim(M=1))
_add(["lb", "lbm", "pound"], 0.45359237, dim(M=1))
_add(["slug"], 14.5939029372, dim(M=1))
_add(["ton", "short_ton"], 907.18474, dim(M=1))
_add(["tonne", "metric_ton", "t"], 1000.0, dim(M=1))
_add(["s", "sec", "second"], 1.0, dim(T=1))
_add(["min", "minute"], 60.0, dim(T=1))
_add(["h", "hr", "hour"], 3600.0, dim(T=1))
_add(["d", "day"], 86400.0, dim(T=1))
_add(["A", "amp", "ampere"], 1.0, dim(I=1))
_add(["K", "kelvin"], 1.0, dim(Θ=1))
_add(["°C", "degC"], 1.0, dim(Θ=1))
_add(["°F", "degF"], 5.0 / 9.0, dim(Θ=1))
_add(["mol"], 1.0, dim(N=1))
_add(["cd"], 1.0, dim(J=1))

# Force (N = kg*m/s^2)
_add(["N", "newton"], 1.0, dim(M=1, L=1, T=-2))
_add(["lbf", "lb_f"], 4.4482216152605, dim(M=1, L=1, T=-2))
_add(["kip"], 4448.2216152605, dim(M=1, L=1, T=-2))
_add(["dyn"], 1e-5, dim(M=1, L=1, T=-2))
_add(["kgf"], 9.80665, dim(M=1, L=1, T=-2))
_add(["tonf"], 8896.443230521, dim(M=1, L=1, T=-2))

# Pressure / stress (Pa = N/m^2 = kg/(m*s^2))
_add(["Pa", "pascal"], 1.0, dim(M=1, L=-1, T=-2))
_add(["bar"], 1e5, dim(M=1, L=-1, T=-2))
_add(["atm"], 101325.0, dim(M=1, L=-1, T=-2))
_add(["psi"], 6894.757293168, dim(M=1, L=-1, T=-2))
_add(["ksi"], 6.894757293168e6, dim(M=1, L=-1, T=-2))
_add(["psf"], 47.88025898033584, dim(M=1, L=-1, T=-2))
_add(["ksf"], 47880.25898033584, dim(M=1, L=-1, T=-2))
_add(["mmHg"], 133.322387415, dim(M=1, L=-1, T=-2))
_add(["inHg"], 3386.388640341, dim(M=1, L=-1, T=-2))
_add(["torr"], 133.32236842105263, dim(M=1, L=-1, T=-2))

# Energy (J = N*m = kg*m^2/s^2)
_add(["J", "joule"], 1.0, dim(M=1, L=2, T=-2))
_add(["kJ"], 1000.0, dim(M=1, L=2, T=-2))
_add(["cal"], 4.184, dim(M=1, L=2, T=-2))
_add(["kcal"], 4184.0, dim(M=1, L=2, T=-2))
_add(["BTU", "Btu", "btu"], 1055.05585262, dim(M=1, L=2, T=-2))
_add(["Wh"], 3600.0, dim(M=1, L=2, T=-2))
_add(["kWh"], 3.6e6, dim(M=1, L=2, T=-2))
_add(["MWh"], 3.6e9, dim(M=1, L=2, T=-2))
_add(["therm"], 1.05505585262e8, dim(M=1, L=2, T=-2))
_add(["eV"], 1.602176634e-19, dim(M=1, L=2, T=-2))

# Power (W = J/s = kg*m^2/s^3)
_add(["W", "watt"], 1.0, dim(M=1, L=2, T=-3))
_add(["hp", "horsepower"], 745.6998715822702, dim(M=1, L=2, T=-3))
_add(["RT", "ton_refrigeration", "ton_refrig"], 3516.8528420667,
     dim(M=1, L=2, T=-3))
_add(["VA"], 1.0, dim(M=1, L=2, T=-3, I=-1))
_add(["var"], 1.0, dim(M=1, L=2, T=-3, I=-1))

# Electrical
_add(["C", "coulomb"], 1.0, dim(I=1, T=1))
_add(["V", "volt"], 1.0, dim(M=1, L=2, T=-3, I=-1))
_add(["Ω", "ohm", "Ohm"], 1.0, dim(M=1, L=2, T=-3, I=-2))
_add(["S", "siemens"], 1.0, dim(M=-1, L=-2, T=3, I=2))
_add(["F", "farad"], 1.0, dim(M=-1, L=-2, T=4, I=2))
_add(["H", "henry"], 1.0, dim(M=1, L=2, T=-2, I=-2))
_add(["Wb", "weber"], 1.0, dim(M=1, L=2, T=-2, I=-1))
_add(["T", "tesla"], 1.0, dim(M=1, T=-2, I=-1))
_add(["Hz", "hertz"], 1.0, dim(T=-1))

# Volume / flow helpers
_add(["L", "l", "liter", "litre"], 1e-3, dim(L=3))
_add(["gal", "gallon", "galUS"], 0.003785411784, dim(L=3))
_add(["cf"], 0.028316846592, dim(L=3))
_add(["gpm"], 0.003785411784 / 60.0, dim(L=3, T=-1))
_add(["lpm"], 1e-3 / 60.0, dim(L=3, T=-1))
_add(["cfm"], 0.028316846592 / 60.0, dim(L=3, T=-1))
_add(["cfs"], 0.028316846592, dim(L=3, T=-1))
_add(["rpm"], 1.0 / 60.0, dim(T=-1))
_add(["deg", "degree"], math.pi / 180.0, ZERO)

PREFIXES: tuple[tuple[str, float], ...] = (
    ("da", 1e1),
    ("M", 1e6),
    ("G", 1e9),
    ("k", 1e3),
    ("h", 1e2),
    ("d", 1e-1),
    ("c", 1e-2),
    ("m", 1e-3),
    ("u", 1e-6),
    ("µ", 1e-6),
    ("μ", 1e-6),
    ("n", 1e-9),
    ("p", 1e-12),
)

_UNIT_NAME_RE = re.compile(r"^[A-Za-z°µμΩ%][A-Za-z0-9_°µμΩ%]*$")


def unit_info(name: str) -> tuple[float, Dimension]:
  """Returns ``(factor_to_SI, Dimension)`` for a single unit token."""
  if name in _UNITS:
    return _UNITS[name]
  for prefix, scale in PREFIXES:
    if name.startswith(prefix) and name[len(prefix):] in _UNITS:
      base_factor, base_dim = _UNITS[name[len(prefix):]]
      # Do not let a prefix stack onto a unit that is itself prefixed
      # (e.g. "kkg"); the registry only holds base names here.
      return base_factor * scale, base_dim
  raise UnitError(f"unknown unit {name!r}")


# ---------------------------------------------------------------------------
# Expression parser for unit products / quotients / powers
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(
    r"\s*(?:"
    r"(?P<num>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)"
    r"|(?P<name>[A-Za-z°µμΩ%][A-Za-z0-9_°µμΩ%]*)"
    r"|(?P<op>[*/·^()])"
    r"|(?P<minus>-)(?=\d)"
    r")"
)

# "m2" / "cm3" -> "m^2" / "cm^3" (shorthand exponent after a unit symbol)
_SHORTHAND_EXP = re.compile(r"(?<![0-9.])([A-Za-z°µμΩ])([2-4])(?![0-9.])")


def _preprocess(text: str) -> str:
  text = text.replace("·", "*").replace("−", "-")
  text = _SHORTHAND_EXP.sub(r"\1^\2", text)
  return text


class _Parser:
  """Recursive-descent evaluator returning (factor, Dimension)."""

  def __init__(self, text: str):
    self.tokens: list[tuple[str, str]] = []
    pos = 0
    text = _preprocess(text.strip())
    if not text:
      raise UnitError("empty unit expression")
    while pos < len(text):
      m = _TOKEN_RE.match(text, pos)
      if not m or m.end() == pos:
        raise UnitError(f"cannot parse unit expression near {text[pos:]!r}")
      pos = m.end()
      kind = m.lastgroup or ""
      if kind == "op" and m.group("op") == "·":
        kind, value = "op", "*"
      else:
        value = m.group(kind)
      self.tokens.append((kind, value))
    self.i = 0

  def _peek(self) -> tuple[str, str] | None:
    return self.tokens[self.i] if self.i < len(self.tokens) else None

  def _take(self) -> tuple[str, str]:
    tok = self._peek()
    if tok is None:
      raise UnitError("unexpected end of unit expression")
    self.i += 1
    return tok

  def parse(self) -> tuple[float, Dimension]:
    factor, dimension = self._expr()
    if self._peek() is not None:
      raise UnitError(f"unexpected token {self._peek()[1]!r}")
    return factor, dimension

  def _expr(self) -> tuple[float, Dimension]:
    factor, dimension = self._term()
    while True:
      tok = self._peek()
      if tok and tok[0] == "op" and tok[1] in ("*", "/"):
        self._take()
        f2, d2 = self._term()
        if tok[1] == "*":
          factor, dimension = factor * f2, dimension * d2
        else:
          factor, dimension = factor / f2, dimension / d2
      elif tok and (tok[0] in ("name", "num") or tok == ("op", "(")):
        # Juxtaposition means multiplication: "kg m / s^2".
        f2, d2 = self._term()
        factor, dimension = factor * f2, dimension * d2
      else:
        return factor, dimension

  def _term(self) -> tuple[float, Dimension]:
    factor, dimension = self._factor()
    tok = self._peek()
    if tok and tok[0] == "op" and tok[1] == "^":
      self._take()
      sign = 1.0
      nxt = self._peek()
      if nxt and nxt[0] == "minus":
        self._take()
        sign = -1.0
        nxt = self._peek()
      if not nxt or nxt[0] != "num":
        raise UnitError("exponent must be a number")
      self._take()
      exponent = sign * float(nxt[1])
      factor = factor ** exponent
      dimension = dimension ** exponent
    return factor, dimension

  def _factor(self) -> tuple[float, Dimension]:
    kind, value = self._take()
    if kind == "num":
      return float(value), ZERO
    if kind == "name":
      return unit_info(value)
    if kind == "op" and value == "(":
      factor, dimension = self._expr()
      close = self._take()
      if close != ("op", ")"):
        raise UnitError("missing closing parenthesis")
      return factor, dimension
    raise UnitError(f"unexpected token {value!r}")


def parse_unit_expression(expr: str) -> tuple[float, Dimension]:
  """Parses a unit expression like ``"kN/m^2"`` into (factor, Dimension)."""
  return _Parser(expr).parse()


@dataclasses.dataclass(frozen=True)
class Quantity:
  """A numeric value with its original unit text."""

  value: float  # value in the original unit
  unit: str  # original unit expression
  si_value: float  # value converted to SI base units
  dimension: Dimension

  def to(self, target_unit: str) -> float:
    """Converts this quantity to `target_unit` (dimensions must match)."""
    factor, dimension = parse_unit_expression(target_unit)
    if dimension != self.dimension:
      raise UnitError(
          f"{self.unit!r} ({self.dimension}) is not compatible with"
          f" {target_unit!r} ({dimension})"
      )
    return self.si_value / factor

  def __str__(self) -> str:
    return f"{self.value:g} {self.unit}"


_QUANTITY_RE = re.compile(
    r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(.*?)\s*$"
)


def parse_quantity(text: str) -> Quantity:
  """Parses ``"12.5 kN/m^2"`` into a Quantity (value + SI value + dimension)."""
  if not isinstance(text, str):
    raise UnitError("quantity must be text such as '12.5 kPa'")
  m = _QUANTITY_RE.match(text)
  if not m:
    raise UnitError(f"cannot parse quantity {text!r}")
  value = float(m.group(1))
  unit = m.group(2).strip() or "1"
  factor, dimension = parse_unit_expression(unit)
  return Quantity(value, unit, value * factor, dimension)


def convert(value: float, from_unit: str, to_unit: str) -> float:
  """Converts `value` between compatible units."""
  q = parse_quantity(f"{value!r} {from_unit}")
  return q.to(to_unit)


def same_dimension(a: str, b: str) -> bool:
  """True when two unit expressions have the same dimension."""
  try:
    return parse_unit_expression(a)[1] == parse_unit_expression(b)[1]
  except UnitError:
    return False


def check_dimension_equation(equation: str) -> tuple[bool, str]:
  """Checks a dimension equation like ``"N = kg*m/s^2"`` or ``"W = V*A"``.

  Both sides must have equal dimension; numeric factors must agree within
  1% when both sides carry a numeric coefficient (e.g. ``"kN = 1000*N"``).
  """
  if "=" not in equation:
    return False, "no '=' in equation"
  left, right = equation.split("=", 1)
  try:
    f1, d1 = parse_unit_expression(left)
    f2, d2 = parse_unit_expression(right)
  except UnitError as exc:
    return False, str(exc)
  if d1 != d2:
    return False, f"dimension mismatch: {left.strip()} is [{d1}], {right.strip()} is [{d2}]"
  if f1 > 0 and f2 > 0 and abs(f1 - f2) / max(f1, f2) > 0.01:
    return False, f"unit scale mismatch: factor {f1:g} vs {f2:g}"
  return True, f"ok [{d1}]"


# ---------------------------------------------------------------------------
# Claim list checker (used on <workdir>/.harness_claims.json)
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class ClaimResult:
  """Outcome of checking one claim."""

  name: str
  ok: bool
  detail: str = ""


def _rel_close(a: float, b: float, rel_tol: float, abs_tol: float = 1e-9) -> bool:
  if math.isclose(a, b, rel_tol=rel_tol, abs_tol=abs_tol):
    return True
  scale = max(abs(a), abs(b), 1e-30)
  return abs(a - b) / scale <= rel_tol


def _check_one_claim(claim: Any, index: int) -> ClaimResult:
  if not isinstance(claim, dict):
    return ClaimResult(f"claim[{index}]", False, "claim must be a JSON object")
  name = str(claim.get("name") or f"claim[{index}]")
  try:
    rel_tol = float(claim.get("rel_tol", 1e-3))
    if not (0 < rel_tol <= 1):
      raise ValueError("rel_tol must be in (0, 1]")
  except (TypeError, ValueError) as exc:
    return ClaimResult(name, False, f"bad rel_tol: {exc}")

  try:
    if "equation" in claim:
      ok, detail = check_dimension_equation(str(claim["equation"]))
      return ClaimResult(name, ok, detail)

    if "dimension_of" in claim and "expected_dimension" in claim:
      _, d1 = parse_unit_expression(str(claim["dimension_of"]))
      _, d2 = parse_unit_expression(str(claim["expected_dimension"]))
      ok = d1 == d2
      return ClaimResult(
          name, ok,
          f"[{d1}] vs [{d2}]" if ok else f"dimension mismatch: [{d1}] vs [{d2}]",
      )

    if "lhs" in claim and "rhs" in claim:
      q1 = parse_quantity(str(claim["lhs"]))
      q2 = parse_quantity(str(claim["rhs"]))
      if q1.dimension != q2.dimension:
        return ClaimResult(
            name, False,
            f"dimension mismatch: {q1.unit} [{q1.dimension}] vs"
            f" {q2.unit} [{q2.dimension}]",
        )
      if not _rel_close(q1.si_value, q2.si_value, rel_tol):
        return ClaimResult(
            name, False,
            f"numeric mismatch: {q1.value:g} {q1.unit} = {q1.si_value:g} SI vs"
            f" {q2.value:g} {q2.unit} = {q2.si_value:g} SI",
        )
      return ClaimResult(
          name, True,
          f"{q1.value:g} {q1.unit} == {q2.value:g} {q2.unit} [{q1.dimension}]"
          f" (SI {q1.si_value:.6g})",
      )

    if "value" in claim and "unit" in claim:
      unit = str(claim["unit"])
      factor, dimension = parse_unit_expression(unit)
      value = float(claim["value"])
      si_value = value * factor
      detail_bits = []
      ok = True
      if "expected" in claim or "expected_unit" in claim:
        if isinstance(claim.get("expected"), str):
          expected = parse_quantity(str(claim["expected"]))
          if expected.dimension != dimension:
            return ClaimResult(
                name, False,
                f"dimension mismatch: {unit} [{dimension}] vs"
                f" {expected.unit} [{expected.dimension}]",
            )
          exp_si = expected.si_value
        else:
          exp_unit = str(claim.get("expected_unit") or unit)
          exp_factor, exp_dim = parse_unit_expression(exp_unit)
          if exp_dim != dimension:
            return ClaimResult(
                name, False,
                f"dimension mismatch: {unit} [{dimension}] vs"
                f" {exp_unit} [{exp_dim}]",
            )
          exp_si = float(claim["expected"]) * exp_factor
        if not _rel_close(si_value, exp_si, rel_tol):
          return ClaimResult(
              name, False,
              f"value mismatch: {value:g} {unit} = {si_value:.6g} SI,"
              f" expected {exp_si:.6g} SI",
          )
        detail_bits.append(f"value ok ({si_value:.6g} SI) [{dimension}]")
      else:
        detail_bits.append(f"parsed {value:g} {unit} = {si_value:.6g} SI [{dimension}]")

      bounds = claim.get("bounds")
      if isinstance(bounds, dict):
        low, high = bounds.get("min"), bounds.get("max")
        if low is not None and value < float(low):
          return ClaimResult(name, False, f"{value:g} {unit} below min {low}")
        if high is not None and value > float(high):
          return ClaimResult(name, False, f"{value:g} {unit} above max {high}")
        if low is not None or high is not None:
          detail_bits.append(f"bounds ok [{low}, {high}] in {unit}")
      return ClaimResult(name, ok, "; ".join(detail_bits))

    return ClaimResult(name, False, "unrecognised claim shape")
  except (UnitError, ValueError, TypeError, OverflowError) as exc:
    return ClaimResult(name, False, f"{type(exc).__name__}: {exc}")


def check_claims(claims: Any) -> list[ClaimResult]:
  """Checks a list of claim dicts (or a JSON string / {"claims": [...]})."""
  if isinstance(claims, (str, bytes)):
    try:
      claims = json.loads(claims)
    except ValueError as exc:
      return [ClaimResult("claims", False, f"invalid JSON: {exc}")]
  if isinstance(claims, dict) and isinstance(claims.get("claims"), list):
    claims = claims["claims"]
  if not isinstance(claims, list):
    return [ClaimResult("claims", False,
                        "claims file must hold a JSON list of objects")]
  if not claims:
    return []
  return [_check_one_claim(claim, i) for i, claim in enumerate(claims)]
