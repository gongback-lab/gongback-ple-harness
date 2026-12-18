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

"""Deterministic verification gates run against the task container.

Each gate returns `CheckResult(name, passed, detail)`. Failed checks become
`Gap`s that the harness feeds back to the worker during self-repair:

- `check_deliverables`: path exists, non-empty, and format/schema probe
  (zip integrity and listing, IFC header/schema/entity count, OOXML parts,
  text UTF-8, directory non-empty).
- `check_claims`: reads `<workdir>/.harness_claims.json` if the agent wrote
  one, and runs the unit/dimension checker on every claim.
"""

from __future__ import annotations

import dataclasses
import json
import shlex
from typing import Any

import taskbridge

from . import artifacts as va

CLAIMS_FILENAME = ".harness_claims.json"


@dataclasses.dataclass
class CheckResult:
  """Outcome of one deterministic check."""

  name: str
  passed: bool
  detail: str = ""


@dataclasses.dataclass
class Gap:
  """One failed check (or verifier complaint) to repair."""

  name: str
  detail: str
  source: str = "artifact"

  def line(self) -> str:
    return f"- [{self.source}] {self.name}: {self.detail}"


async def _exec(session: Any, command: str, timeout: int = 60) -> dict[str, Any]:
  try:
    return await session.exec(command, timeout_sec=timeout)
  except taskbridge.TaskError as exc:
    return {
        "exit_code": 1,
        "output": f"__EXEC_ERROR__ {exc}",
        "timed_out": False,
        "truncated": False,
    }


async def check_one(session: Any, deliverable: va.Deliverable) -> CheckResult:
  """Runs the existence and format probe for one deliverable."""
  name = f"deliverable:{deliverable.path}"
  command = va.file_probe_command(deliverable)
  result = await _exec(session, command, timeout=90)
  output = str(result.get("output") or "")
  if result.get("timed_out"):
    return CheckResult(name, False, "probe timed out")
  if "__EXEC_ERROR__" in output:
    return CheckResult(name, False, output.strip()[:300])
  passed, detail = va.parse_probe_output(deliverable, output)
  if deliverable.source == "inferred" and not passed:
    detail = f"(inferred path) {detail}"
  return CheckResult(name, passed, detail)


async def check_deliverables(
    session: Any, deliverables: list[va.Deliverable]
) -> list[CheckResult]:
  """Checks every deliverable in order."""
  results = []
  for d in deliverables:
    results.append(await check_one(session, d))
  return results


async def read_claims(session: Any) -> tuple[bool, Any, str]:
  """Reads `<workdir>/.harness_claims.json` if present.

  Returns `(present, parsed_data_or_None, error_message)`.
  """
  path = session.workdir.rstrip("/") + "/" + CLAIMS_FILENAME
  q = shlex.quote(path)
  probe = await _exec(
      session, f"if [ -f {q} ]; then echo __HAS__; else echo __NONE__; fi", 20
  )
  if "__HAS__" not in str(probe.get("output") or ""):
    return False, None, ""
  try:
    raw = await session.read_file(path)
  except (taskbridge.TaskError, ValueError) as exc:
    return True, None, f"cannot read {CLAIMS_FILENAME}: {exc}"
  try:
    return True, json.loads(raw.decode("utf-8", "replace")), ""
  except ValueError as exc:
    return True, None, f"{CLAIMS_FILENAME} is not valid JSON: {exc}"


async def check_claims(session: Any) -> list[CheckResult]:
  """Runs the unit/dimension checker on the agent's claims file, if any."""
  from . import units as vu

  present, data, error = await read_claims(session)
  if not present:
    return []
  if error:
    return [CheckResult("claims", False, error)]
  results = []
  for item in vu.check_claims(data):
    results.append(CheckResult(f"claim:{item.name}", item.ok, item.detail))
  return results


async def run_gates(
    session: Any, deliverables: list[va.Deliverable]
) -> tuple[list[CheckResult], list[Gap]]:
  """Runs all deterministic gates and returns `(results, gaps)`."""
  results = await check_deliverables(session, deliverables)
  results += await check_claims(session)
  gaps = [
      Gap(name=r.name, detail=r.detail, source="artifact")
      for r in results
      if not r.passed
  ]
  return results, gaps


def format_results(results: list[CheckResult]) -> str:
  """Formats gate results for logs and prompts."""
  lines = []
  for r in results:
    mark = "PASS" if r.passed else "FAIL"
    lines.append(f"[{mark}] {r.name} — {r.detail}")
  return "\n".join(lines) if lines else "(no deterministic checks ran)"
