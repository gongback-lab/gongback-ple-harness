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

"""PLE agent harness: Recon -> Plan -> Work -> Verify -> Self-repair -> Done.

The orchestrator is deterministic around the model calls so that a cheap model
(Gemini 4 Hydrogen) spends its tokens on engineering work and verification,
not on process management:

1. Recon (0-10% of the budget, no model call)
   `exec`s a workdir tree listing and extracts a deliverable checklist
   (paths, formats) from the task instruction using `verify.artifacts`.
2. Plan (part of the same 10%)
   Loads the common rule pack + the discipline knowledge pack
   (structural / civil / electrical / mechanical) chosen by keyword scoring,
   connects to the task's MCP servers, and selects only the relevant MCP
   tools from a possibly huge catalog (~500 KB) to put directly in the tool
   list.
3. Work (next 60% of the budget, one tool-calling conversation)
   Tools: bash, read_file, write_file, plus the selected MCP tools (called
   through `Session.http` by the vendored `taskbridge.MCPClient`). Tool calls
   in one assistant turn run concurrently (up to 8 in flight, the serve
   protocol's limit). Large `write_file` payloads are split into 4 MiB parts
   by `taskbridge` and appended. A wrap-up call with `tool_choice="none"` is
   issued shortly before each phase boundary.
4. Verify (last 30%, with the final 20 minutes reserved for saving)
   a. Deterministic gates in the task container: every deliverable exists
      and parses (zip listing/testzip, IFC4 header + schema + entity count,
      OOXML parts, UTF-8 text, non-empty output dir), and the optional
      `<workdir>/.harness_claims.json` is checked with the dimensional
      analysis module (`verify.units`).
   b. A fresh read-only verifier conversation inspects the actual files for
      units/dimensions, physical sanity, back-calculation and schema gaps and
      answers `PASS` or a numbered gap list.
5. Self-repair (up to 2 rounds)
   Gaps go back into the same worker conversation; the gates and verifier
   are re-run after each repair. Anything still unresolved is reported in
   the final message instead of being hidden.
6. Deadline discipline
   10% / 60% / 30% phase budget, a wrap-up turn before every boundary, and a
   hard save point 20 minutes before `agent_timeout_sec`; the harness always
   returns a final message, and the `cancel` frame from the evaluator is
   observed through `Session.cancelled` so `done` is sent within seconds.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any

import openai

import prompts
import taskbridge
import verify
from verify import artifacts as va
from verify import gates as vg

# ---------------------------------------------------------------------------
# Model configuration (same environment variables the evaluator sets)
# ---------------------------------------------------------------------------

MODEL = os.environ.get("MODEL_NAME") or "gemini-4-hydrogen"
MAX_EFFORT_MODELS = ("claude", "glm", "gpt-6", "deepseek-v4")
EFFORT = os.environ.get("REASONING_EFFORT") or (
    "max" if any(m in MODEL.lower() for m in MAX_EFFORT_MODELS) else "high"
)
MAX_OUTPUT_TOKENS = int(os.environ.get("MAX_OUTPUT_TOKENS", "32000"))
CACHE_MARK = "claude" in MODEL.lower()

# Engineering loop constants
RESULT_CHARS = 20_000
RETRY_WAITS = (5, 15, 30, 60, 120)
CUT_KEEP = 1000
MAX_NUDGES = 3
CONTEXT_FULL = re.compile(
    r"context.?(length|window)|prompt is too long|maximum prompt length"
    r"|exceed[^.]{0,40}(token|context)",
    re.I,
)
WRAP_UP = {
    "role": "user",
    "content": (
        "Time is almost up for this step. Stop working and reply now with your"
        " summary (deliverables, paths, key results, unresolved items). Do not"
        " call a tool."
    ),
}

# Budget shares and repair limits (the brief's 10 / 60 / 30 and 20 min)
PLAN_SHARE = 0.10
WORK_SHARE = 0.60
VERIFY_SHARE = 0.30
SAVE_BEFORE_SEC = 20 * 60
MAX_REPAIR_ROUNDS = 2
DEFAULT_TOTAL_SEC = 6 * 3600
MCP_DIRECT_TOOLS = 24
MCP_DESC_CHARS = 320
MCP_SCHEMA_CHARS = 6000

_client: openai.AsyncOpenAI | None = None


def client() -> openai.AsyncOpenAI:
  """Lazily builds the OpenAI-compatible client from OPENAI_*/MODEL_* env."""
  global _client
  if _client is None:
    kwargs: dict[str, Any] = {
        "max_retries": 2,
        "timeout": 1800,
        "api_key": (
            os.environ.get("OPENAI_API_KEY")
            or os.environ.get("MODEL_API_KEY")
            or "not-set"
        ),
    }
    base = os.environ.get("OPENAI_BASE_URL") or os.environ.get("MODEL_BASE_URL")
    if base:
      kwargs["base_url"] = base
    _client = openai.AsyncOpenAI(**kwargs)
  return _client


# ---------------------------------------------------------------------------
# Budget / clock
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Budget:
  """Phase boundaries in seconds from the start of the task."""

  total: float
  save_margin: float
  plan_end: float
  work_end: float
  save_at: float
  wrap_sec: float


def make_budget(total: float | None) -> Budget:
  """Computes the 10% / 60% / 30% phase marks and the save point.

  For a 6-hour task the save point is exactly 20 minutes before the deadline;
  shorter tasks scale the margin down to 10% of the total so they still keep
  a save window.
  """
  total = float(total) if isinstance(total, (int, float)) and total > 0 else DEFAULT_TOTAL_SEC
  total = max(total, 1.0)
  save_margin = min(float(SAVE_BEFORE_SEC), max(0.5, total * 0.10))
  plan_end = total * PLAN_SHARE
  work_end = total * (PLAN_SHARE + WORK_SHARE)
  save_at = max(work_end + 0.01 * total, total - save_margin)
  wrap_sec = min(240.0, max(0.2, total * 0.02))
  wrap_sec = min(wrap_sec, max(0.1, total * 0.05))
  return Budget(total, save_margin, plan_end, work_end, save_at, wrap_sec)


class Clock:
  """Tracks elapsed time against the task's deadline."""

  def __init__(self, session: Any):
    self.session = session
    self.start = time.monotonic()
    left = session.time_left()
    self.total = float(left) if isinstance(left, (int, float)) and left > 0 else DEFAULT_TOTAL_SEC
    self.budget = make_budget(self.total)

  def elapsed(self) -> float:
    return time.monotonic() - self.start

  def step_left(self, wrap_at: float) -> float:
    return wrap_at - self.elapsed()


# ---------------------------------------------------------------------------
# Tool schemas
# ---------------------------------------------------------------------------


def _fn(
    name: str,
    description: str,
    properties: dict[str, Any] | None = None,
    required: list[str] | None = None,
) -> dict[str, Any]:
  return {
      "type": "function",
      "function": {
          "name": name,
          "description": description,
          "parameters": {
              "type": "object",
              "properties": properties or {},
              "required": required or [],
          },
      },
  }


BASE_TOOLS: list[dict[str, Any]] = [
    _fn(
        "bash",
        "Run a bash command inside the task container. bash starts in the"
        " task workdir. Returns exit code, combined output (head and tail past"
        " 100 KB) and whether it timed out. Default timeout 120 s, max 600 s.",
        {
            "command": {"type": "string", "description": "Shell command (bash -c)."},
            "timeout_sec": {
                "type": "integer",
                "description": "Optional timeout in seconds (default 120, max 600).",
            },
        },
        ["command"],
    ),
    _fn(
        "read_file",
        "Read a file from the task container as UTF-8 text (up to 10 MB).",
        {"path": {"type": "string", "description": "Path in the task container."}},
        ["path"],
    ),
    _fn(
        "write_file",
        "Create or overwrite a text file in the task container. Parent folders"
        " are created. Large content is split into chunks and appended"
        " automatically. Use bash + python3 for binary files and archives.",
        {
            "path": {"type": "string", "description": "Path in the task container."},
            "content": {"type": "string", "description": "UTF-8 text to write."},
        },
        ["path", "content"],
    ),
]
READ_ONLY_TOOLS: list[dict[str, Any]] = BASE_TOOLS[:2]
MCP_TOOL_PREFIX = "mcp__"


# ---------------------------------------------------------------------------
# Recon
# ---------------------------------------------------------------------------


@dataclass
class ReconReport:
  instruction: str
  workdir: str
  deliverables: list[va.Deliverable]
  tree: str
  discipline: str | None
  has_mcp: bool


async def recon(session: Any, clock: Clock) -> ReconReport:
  """Lists the workdir tree and extracts the deliverable checklist."""
  timeout = min(60, max(5, int(clock.budget.plan_end)))
  command = (
      "pwd; echo '---LS---'; ls -la 2>&1 | head -60; "
      "echo '---TREE---'; find . -maxdepth 4 -not -path './.git/*' "
      "-printf '%y %s %p\\n' 2>/dev/null | head -120"
  )
  tree = ""
  try:
    result = await session.exec(command, timeout_sec=timeout)
    tree = str(result.get("output") or "")
  except taskbridge.TaskError as exc:
    tree = f"(recon exec failed: {exc})"
  tree = tree[:8000]
  deliverables = va.extract_checklist(session.instruction, session.workdir)
  discipline = prompts.detect_discipline(session.instruction + "\n" + tree)
  report = ReconReport(
      instruction=session.instruction,
      workdir=session.workdir,
      deliverables=deliverables,
      tree=tree,
      discipline=discipline,
      has_mcp=bool(session.mcp_servers),
  )
  await session.log(
      "recon: discipline="
      + (discipline or "general")
      + "; deliverables="
      + ", ".join(f"{d.path} [{d.kind}]" for d in deliverables)
      + f"; mcp_servers={len(session.mcp_servers)}"
  )
  return report


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------


@dataclass
class McpTool:
  openai_name: str
  server_name: str
  tool_name: str
  description: str
  parameters: dict[str, Any]
  client: Any


@dataclass
class Plan:
  instruction: str
  workdir: str
  discipline: str | None
  deliverables: list[va.Deliverable]
  pack: str
  mcp_tools: list[McpTool] = field(default_factory=list)
  mcp_summary: str = "none"
  tools: list[dict[str, Any]] = field(default_factory=list)
  read_only_tools: list[dict[str, Any]] = field(default_factory=list)

  @property
  def mcp_by_name(self) -> dict[str, McpTool]:
    return {t.openai_name: t for t in self.mcp_tools}


def _tokens(text: str) -> set[str]:
  return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) >= 3}


def _safe_name(text: str) -> str:
  return re.sub(r"[^A-Za-z0-9_-]", "_", text)[:48] or "tool"


def _tool_schema_text(schema: dict[str, Any]) -> str:
  return json.dumps(schema, ensure_ascii=False)


def _select_mcp_tools(
    server_name: str,
    tools: list[dict[str, Any]],
    query_tokens: set[str],
    client_obj: Any,
    taken: set[str],
) -> tuple[list[McpTool], str]:
  """Ranks a server's catalog and builds OpenAI tool defs for the best ones."""
  def score(tool: dict[str, Any]) -> float:
    name = str(tool.get("name") or "")
    desc = str(tool.get("description") or "")
    name_tokens = _tokens(name.replace("_", " "))
    desc_tokens = _tokens(desc)
    overlap_name = len(name_tokens & query_tokens)
    overlap_desc = len(desc_tokens & query_tokens)
    # prefer short, focused tools when scores tie
    return overlap_name * 3.0 + overlap_desc * 1.0 - min(len(desc), 4000) * 1e-5

  ranked = sorted(range(len(tools)), key=lambda i: score(tools[i]), reverse=True)
  chosen: list[McpTool] = []
  for i in ranked[:MCP_DIRECT_TOOLS]:
    tool = tools[i]
    raw_name = str(tool["name"])
    openai_name = f"{MCP_TOOL_PREFIX}{_safe_name(server_name)}__{_safe_name(raw_name)}"
    # keep names unique and <= 64 chars (OpenAI function name limit)
    base = openai_name[:64]
    n = 1
    while openai_name in taken or len(openai_name) > 64:
      suffix = f"_{n}"
      openai_name = base[: 64 - len(suffix)] + suffix
      n += 1
    taken.add(openai_name)
    schema = tool.get("inputSchema")
    if not isinstance(schema, dict) or not schema:
      schema = {"type": "object", "properties": {}}
    if len(_tool_schema_text(schema)) > MCP_SCHEMA_CHARS:
      props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
      schema = {
          "type": "object",
          "properties": {k: {"type": (v or {}).get("type", "string")}
                         for k, v in props.items() if isinstance(v, dict)},
          "required": [r for r in (schema.get("required") or []) if isinstance(r, str)],
      }
    description = (str(tool.get("description") or "") or raw_name)[:MCP_DESC_CHARS]
    chosen.append(
        McpTool(
            openai_name=openai_name,
            server_name=server_name,
            tool_name=raw_name,
            description=description,
            parameters=schema,
            client=client_obj,
        )
    )
  summary = (
      f"{server_name}: {len(tools)} catalog tools, exposing"
      f" {len(chosen)} (top by relevance)"
  )
  return chosen, summary


async def build_plan(session: Any, report: ReconReport, clock: Clock) -> Plan:
  """Loads the knowledge pack and selects MCP tools for the task."""
  pack = prompts.load(report.discipline)
  mcp_tools: list[McpTool] = []
  summaries: list[str] = []
  taken: set[str] = set()
  query_tokens = _tokens(
      report.instruction + " " + prompts.title(report.discipline) + " "
      + " ".join(d.path for d in report.deliverables)
  )
  mcp_timeout = max(1.0, min(60.0, clock.budget.plan_end))
  for idx, spec in enumerate(session.mcp_servers):
    if not isinstance(spec, dict):
      continue
    name = str(spec.get("name") or f"server{idx}")
    url = str(spec.get("url") or "")
    if not url:
      continue
    mcp_client = taskbridge.MCPClient(
        session, url, client="gongback-ple-harness", timeout_sec=120
    )
    try:
      async def connect() -> list[dict[str, Any]]:
        await mcp_client.initialize()
        return await mcp_client.list_tools()

      tools = await asyncio.wait_for(connect(), timeout=mcp_timeout)
    except Exception as exc:  # pylint: disable=broad-exception-caught
      await session.log(f"mcp {name}: unavailable: {type(exc).__name__}: {exc}"[:500])
      continue
    selected, summary = _select_mcp_tools(
        name, tools, query_tokens, mcp_client, taken
    )
    mcp_tools += selected
    summaries.append(summary)
    await session.log(f"mcp {summary}")
  mcp_summary = "; ".join(summaries) if summaries else "none"
  tools = list(BASE_TOOLS) + [mcp_tool_def(t) for t in mcp_tools]
  plan = Plan(
      instruction=report.instruction,
      workdir=report.workdir,
      discipline=report.discipline,
      deliverables=report.deliverables,
      pack=pack,
      mcp_tools=mcp_tools,
      mcp_summary=mcp_summary,
      tools=tools,
      read_only_tools=READ_ONLY_TOOLS
      + [
          t for t in (mcp_tool_def(m) for m in mcp_tools)
          if t["function"]["name"] in _read_only_mcp_names(mcp_tools)
      ],
  )
  await session.log(
      f"plan: pack={prompts.title(report.discipline)}; tools={len(plan.tools)};"
      f" mcp={mcp_summary}"
  )
  return plan


def _read_only_mcp_names(mcp_tools: list[McpTool]) -> set[str]:
  """MCP tools whose name smells read-only (list/get/read/search/find)."""
  out = set()
  for t in mcp_tools:
    low = t.tool_name.lower()
    if any(word in low for word in ("get", "list", "read", "search", "find",
                                    "query", "describe", "view", "show", "status")):
      if not any(word in low for word in ("set", "write", "delete", "create",
                                          "update", "send", "post", "edit")):
        out.add(t.openai_name)
  return out


def mcp_tool_def(tool: McpTool) -> dict[str, Any]:
  return {
      "type": "function",
      "function": {
          "name": tool.openai_name,
          "description": f"[MCP {tool.server_name}] {tool.description}",
          "parameters": tool.parameters,
      },
  }


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------


def format_checklist(deliverables: list[va.Deliverable]) -> str:
  lines = []
  for d in deliverables:
    tag = "explicit" if d.source == "explicit" else "INFERRED — confirm from the task"
    lines.append(f"- {d.path}  (kind: {d.kind}; {tag}) — {d.note}")
  lines.append(
      "- final_message: always include a short summary of each deliverable, its"
      " path, and the key results (rubric graders read it)."
  )
  return "\n".join(lines)


def worker_system(plan: Plan) -> str:
  mcp_lines = (
      "MCP tools exposed to you (call them directly as functions):\n"
      + "\n".join(
          f"- {t.openai_name}: {t.description[:160]}" for t in plan.mcp_tools
      )
      if plan.mcp_tools
      else "No MCP task servers are attached; use bash/read_file/write_file."
  )
  return f"""You are an expert licensed engineer working inside a Linux task container with no internet access.
Your workdir is {plan.workdir}; bash starts there.
HARNESS_STAGE=WORK

## Task deliverable checklist (extracted from the task statement by the harness)
{format_checklist(plan.deliverables)}

## Tools and workflow
- bash: runs `bash -c` in the task container (default 120 s, pass timeout_sec up to 600 for heavy work).
- read_file / write_file: UTF-8 text files up to 10 MB per read; large writes are chunked automatically. Use bash + python3 for binary formats (zip, xlsx, docx, ifc).
- {mcp_lines}
- Compute with code, never by hand. Save scripts under {plan.workdir}/work/ so results are traceable.
- Work cycle: read the instruction and provided files -> calculate -> write the deliverable(s) at the exact paths -> re-open and verify them (zip listing, IFC re-open, spreadsheet totals) -> write the optional unit claims file {plan.workdir}/{vg.CLAIMS_FILENAME}.
- Do NOT read grading scripts, reference solutions, or artifacts; do not access the network or hosted tools; do not hard-code answers or branch on task IDs.
- If the harness later sends you verification gaps, fix exactly those items in place and reply with an updated summary.

## Knowledge pack and common verification rules
{plan.pack}
"""


def worker_user(plan: Plan, clock: Clock) -> str:
  discipline = prompts.title(plan.discipline)
  minutes = max(1, int(clock.budget.work_end / 60))
  return f"""## Task instruction (verbatim)
{plan.instruction}

## Harness plan
- Discipline: {discipline}
- Deliverable checklist:
{format_checklist(plan.deliverables)}
- MCP servers: {plan.mcp_summary}
- Work budget: about {minutes} minutes before the verification phase; keep the last minutes to save deliverables and write your summary.

Start by reading the instruction and inspecting the provided files, then do the engineering work and write every deliverable exactly where asked. When finished, reply (no tool call) with your summary: each deliverable, its path, key results and any caveats."""


VERIFIER_SYSTEM = """You are a senior licensed engineer reviewing another engineer's work on a task in a Linux task container.
Your tools (bash, read_file, and read-only MCP tools) act inside the container; bash starts in the workdir. Do NOT create, modify or delete any file.
HARNESS_STAGE=VERIFY

Check the actual deliverables against the task statement:
1. Every deliverable exists at the exact path and in the requested format (zip opens and has the expected files; IFC is IFC4 with complete entities; xlsx/docx are valid; output folders are non-empty).
2. Units and dimensions are consistent and conversions are correct.
3. Physical sanity and boundary conditions hold (equilibrium, conservation, bounds, code limits, controlling load combination).
4. Key numbers back-calculate: the chosen member/cable/pipe/size satisfies demand <= capacity, totals match the source data.
5. The summary is honest about assumptions and unresolved items.

Reply with the single word PASS and nothing else if everything holds.
Otherwise reply with a numbered list of concrete gaps only: for each, what is wrong, where (file/path), and the correct value or expected form. Do not rewrite the work yourself."""


def verifier_user(
    plan: Plan, summary: str, gate_text: str
) -> str:
  return f"""## Task instruction (verbatim)
{plan.instruction}

## Deliverable checklist
{format_checklist(plan.deliverables)}

## Deterministic gate results (already run by the harness in the container)
{gate_text}

## The engineer's summary
{summary or "(no summary written yet)"}

Open the deliverables with your read-only tools and check them. Reply PASS alone if everything holds; otherwise a numbered list of specific gaps."""


# ---------------------------------------------------------------------------
# Model call, retries and agent loop
# ---------------------------------------------------------------------------


def clip(text: str, limit: int = RESULT_CHARS) -> str:
  if len(text) <= limit:
    return text
  half = limit // 2
  return (
      f"{text[:half]}\n[... {len(text) - limit} characters cut ...]\n"
      f"{text[-half:]}"
  )


def marked(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
  """Marks the system prompt and newest message for Claude prompt caching."""
  if not CACHE_MARK:
    return messages
  out = list(messages)
  for i in {0, len(out) - 1}:
    m, content = out[i], out[i].get("content")
    if isinstance(content, str) and content:
      out[i] = {
          **m,
          "content": [{
              "type": "text",
              "text": content,
              "cache_control": {"type": "ephemeral"},
          }],
      }
    else:
      out[i] = {**m, "cache_control": {"type": "ephemeral"}}
  return out


async def call_model(
    session: Any,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    tool_choice: str,
    timeout: float | None,
) -> Any:
  """One chat completion raced against the evaluator's cancel signal."""
  kwargs: dict[str, Any] = {
      "model": MODEL,
      "messages": marked(messages),
      "reasoning_effort": EFFORT,
      "max_completion_tokens": MAX_OUTPUT_TOKENS,
  }
  if tools:
    kwargs["tools"] = tools
    kwargs["tool_choice"] = tool_choice
  call_task = asyncio.create_task(client().chat.completions.create(**kwargs))
  cancel_task = asyncio.create_task(session.cancelled.wait())
  try:
    done, _ = await asyncio.wait(
        {call_task, cancel_task},
        timeout=timeout,
        return_when=asyncio.FIRST_COMPLETED,
    )
  except asyncio.CancelledError:
    call_task.cancel()
    cancel_task.cancel()
    raise
  if call_task in done:
    cancel_task.cancel()
    with contextlib.suppress(BaseException):
      await cancel_task
    return call_task.result()
  # Cancel task or timeout: stop the HTTP call and report the reason.
  was_cancelled = cancel_task in done
  for task in (call_task, cancel_task):
    task.cancel()
    with contextlib.suppress(BaseException):
      await task
  if was_cancelled:
    raise taskbridge.Cancelled()
  raise asyncio.TimeoutError()


async def shorten(session: Any, messages: list[dict[str, Any]]) -> bool:
  """Truncates the older half of long tool results when the context is full."""
  long = [
      n
      for n, m in enumerate(messages)
      if m.get("role") == "tool" and len(str(m.get("content") or "")) > 2 * CUT_KEEP
  ]
  if not long:
    return False
  cut = long[: max(1, len(long) // 2)]
  for n in cut:
    messages[n]["content"] = (
        str(messages[n]["content"])[:CUT_KEEP]
        + "\n[... cut to save context; run the tool again if needed]"
    )
  await session.log(f"context full: cut {len(cut)} old tool results")
  return True


async def recover(
    session: Any,
    messages: list[dict[str, Any]],
    exc: openai.APIError,
    waits: Any,
) -> bool:
  """Retries transient model errors or shortens the context on overflow."""
  status = getattr(exc, "status_code", None)
  if status == 400 and CONTEXT_FULL.search(str(exc)):
    return await shorten(session, messages)
  wait = next(waits, None)
  if wait is None or not (
      status is None or status in (408, 409, 429) or status >= 500
  ):
    return False
  left = session.time_left()
  if left is not None:
    if left <= 2.0:
      return False
    wait = min(float(wait), max(0.2, left - 1.5))
  await session.log(
      f"model call failed ({str(exc)[:200]}); retrying in {wait:.1f} s"
  )
  await asyncio.sleep(wait)
  return True


def _positive_int(value: Any, default: int, cap: int | None = None) -> int:
  try:
    if isinstance(value, bool) or value is None:
      number = default
    else:
      number = int(float(value))
  except (TypeError, ValueError, OverflowError):
    number = default
  if number <= 0:
    number = default
  return min(number, cap) if cap else number


def format_mcp_result(result: Any) -> str:
  """Flattens an MCP `tools/call` result into text for the model."""
  parts: list[str] = []
  if isinstance(result, dict):
    for item in result.get("content") or []:
      if isinstance(item, dict):
        kind = item.get("type")
        if kind == "text":
          parts.append(str(item.get("text", "")))
        elif kind == "resource":
          res = item.get("resource") or {}
          if isinstance(res, dict) and "text" in res:
            parts.append(str(res["text"]))
          else:
            parts.append(json.dumps(item, ensure_ascii=False)[:4000])
        else:
          parts.append(json.dumps(item, ensure_ascii=False)[:4000])
      else:
        parts.append(str(item))
    if result.get("structuredContent") is not None and not parts:
      parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
    if not parts:
      parts.append(json.dumps(result, ensure_ascii=False))
    text = "\n".join(parts)
    if result.get("isError"):
      text = "MCP tool returned an error:\n" + text
    return clip(text)
  return clip(str(result))


async def run_tool(session: Any, plan: Plan, name: str, args: dict[str, Any]) -> str:
  """Executes one tool call in the task container and returns text."""
  try:
    if name == "bash":
      command = args.get("command")
      if not isinstance(command, str) or not command.strip():
        return "error: bash needs a non-empty 'command' string"
      timeout = _positive_int(args.get("timeout_sec", 120), 120, cap=600)
      result = await session.exec(command, timeout_sec=timeout)
      flags = []
      if result.get("timed_out"):
        flags.append("timed out")
      if result.get("truncated"):
        flags.append("output truncated")
      suffix = f" ({', '.join(flags)})" if flags else ""
      return clip(f"exit code {result.get('exit_code')}{suffix}\n{result.get('output', '')}")

    if name == "read_file":
      path = args.get("path")
      if not isinstance(path, str) or not path:
        return "error: read_file needs a 'path' string"
      data = await session.read_file(path)
      return clip(data.decode("utf-8", "replace"))

    if name == "write_file":
      path = args.get("path")
      content = args.get("content")
      if not isinstance(path, str) or not path:
        return "error: write_file needs a 'path' string"
      if not isinstance(content, str):
        return "error: write_file needs 'content' as a string"
      size = await session.write_file(path, content)
      return f"wrote {size} bytes to {path}"

    mcp = plan.mcp_by_name.get(name)
    if mcp is not None:
      result = await mcp.client.call_tool(mcp.tool_name, args)
      return format_mcp_result(result)

    return f"error: there is no tool named {name!r}"
  except taskbridge.Cancelled:
    raise
  except (taskbridge.TaskError, taskbridge.MCPError, KeyError, TypeError, ValueError) as exc:
    return f"error: {type(exc).__name__}: {exc}"


async def execute_tool_calls(
    session: Any, plan: Plan, calls: list[dict[str, Any]]
) -> list[str]:
  """Runs the tool calls of one assistant turn concurrently (max 8 in flight)."""
  sem = asyncio.Semaphore(8)

  async def one(call: dict[str, Any]) -> str:
    fn = call.get("function") or {}
    name = str(fn.get("name") or "")
    raw = fn.get("arguments") or "{}"
    try:
      args = json.loads(raw) if isinstance(raw, str) else raw
      if not isinstance(args, dict):
        raise TypeError("not a JSON object")
      fn["arguments"] = json.dumps(args, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
      fn["arguments"] = "{}"
      return f"error: arguments are not a JSON object ({exc}); send the call again"
    async with sem:
      await session.log(f"{name} {str(fn.get('arguments'))[:200]}")
      return await run_tool(session, plan, name, args)

  return list(await asyncio.gather(*(one(c) for c in calls)))


async def run_agent(
    session: Any,
    clock: Clock,
    plan: Plan,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    wrap_at: float,
    *,
    final: bool = False,
) -> str:
  """Tool-calling loop until the model answers or the step's wrap-up fires."""
  nudges, head, waits = 0, "", iter(RETRY_WAITS)
  wrap_sec = clock.budget.wrap_sec
  while True:
    if session.cancelled.is_set():
      return head
    remaining = session.time_left()
    if remaining is not None and remaining <= 1.0:
      return head
    step_left = clock.step_left(wrap_at)
    wrap_up = step_left <= wrap_sec or (
        remaining is not None and remaining <= wrap_sec
    )
    if wrap_up and messages[-1:] != [WRAP_UP]:
      messages.append(dict(WRAP_UP))
    if wrap_up:
      # Finish the wrap-up call at the phase boundary (or the task deadline).
      timeout = min(max(0.5, wrap_sec), max(0.5, step_left))
      if remaining is not None:
        timeout = min(timeout, max(0.5, remaining - 0.25))
    else:
      timeout = max(0.5, step_left)
      if remaining is not None:
        timeout = min(timeout, max(0.5, remaining - 0.25))
    try:
      reply = await call_model(
          session,
          messages,
          tools,
          "none" if wrap_up else "auto",
          timeout,
      )
    except taskbridge.Cancelled:
      return head
    except asyncio.TimeoutError:
      if wrap_up or clock.step_left(wrap_at) <= 0:
        return head
      continue
    except openai.APIError as exc:
      if await recover(session, messages, exc, waits):
        continue
      raise
    except asyncio.CancelledError:
      raise
    except Exception as exc:  # pylint: disable=broad-exception-caught
      # Unexpected client errors (e.g. parsing) should not kill the task.
      await session.log(f"model call error: {type(exc).__name__}: {exc}"[:500])
      return head

    waits = iter(RETRY_WAITS)
    if getattr(reply, "usage", None):
      usage = reply.usage
      details = getattr(usage, "prompt_tokens_details", None)
      await session.usage(
          MODEL,
          int(getattr(usage, "prompt_tokens", 0) or 0),
          int(getattr(usage, "completion_tokens", 0) or 0),
          int(getattr(details, "cached_tokens", 0) or 0) if details else 0,
      )
    choice = reply.choices[0]
    message = choice.message
    cut = choice.finish_reason == "length"
    text = head + (message.content or "")
    if text.strip():
      if final:
        session.final_message = text.strip()
      else:
        session.final_message = session.final_message or text.strip()
    turn = message.model_dump(exclude_none=True)
    if wrap_up or not message.tool_calls:
      turn.pop("tool_calls", None)
      if message.content:
        messages.append(turn)
      if wrap_up or (message.content and not cut) or nudges == MAX_NUDGES:
        return text
      nudges, head = nudges + 1, text
      messages.append({
          "role": "user",
          "content": (
              "Your reply was cut off; continue where it stopped."
              if cut
              else "Continue the task, and finish with your answer."
          ),
      })
      continue
    nudges, head = 0, ""
    messages.append(turn)
    try:
      results = await execute_tool_calls(session, plan, turn["tool_calls"])
    except taskbridge.Cancelled:
      return head
    for call, content in zip(turn["tool_calls"], results):
      messages.append({
          "role": "tool",
          "tool_call_id": call["id"],
          "content": content,
      })
    if messages and messages[-1].get("role") == "tool":
      left_min = max(0, int(clock.step_left(wrap_at) // 60))
      messages[-1]["content"] += f"\n[{left_min} minutes left in this step]"


# ---------------------------------------------------------------------------
# Verification and self-repair
# ---------------------------------------------------------------------------


def parse_verifier_verdict(verdict: str) -> list[str]:
  """Returns an empty list for PASS, otherwise the gap lines."""
  cleaned = (verdict or "").strip().strip("*_.`\'\" \r\n\t")
  if not cleaned or cleaned.upper() == "PASS":
    return []
  gaps: list[str] = []
  for raw in (verdict or "").splitlines():
    line = raw.strip()
    if not line:
      continue
    stripped = line.strip("*_.` \r\n\t")
    if stripped.upper() == "PASS":
      continue
    if re.match(r"^(#+\s*)?(verdict|status|result|gaps?)\s*[:：]\s*PASS\b", line, re.I):
      continue
    if re.fullmatch(r"[-=*_]{3,}", line):
      continue
    gaps.append(re.sub(r"^\s*(?:[-*•]|\d+\s*[.)]|[a-z][.)])\s*", "", line))
  return gaps or [cleaned[:500]]


async def run_verifier(
    session: Any,
    clock: Clock,
    plan: Plan,
    summary: str,
    gate_results: list[vg.CheckResult],
    wrap_at: float,
) -> tuple[list[str], str]:
  """Runs one read-only verifier conversation; returns (gaps, raw_verdict)."""
  gate_text = vg.format_results(gate_results)
  messages = [
      {"role": "system", "content": VERIFIER_SYSTEM},
      {"role": "user", "content": verifier_user(plan, summary, gate_text)},
  ]
  verdict = await run_agent(
      session,
      clock,
      plan,
      messages,
      plan.read_only_tools,
      wrap_at,
      final=False,
  )
  return parse_verifier_verdict(verdict), verdict


def repair_prompt(gaps: list[vg.Gap]) -> str:
  numbered = "\n".join(f"{i + 1}. [{g.source}] {g.name}: {g.detail}"
                       for i, g in enumerate(gaps))
  return (
      "The harness verification gate checked your deliverables and found these"
      f" gaps:\n{numbered}\n\nFix exactly these items in the task container"
      " (repair files in place), re-run your checks, and then reply with your"
      " updated summary of every deliverable and its path."
  )


async def verify_and_repair(
    session: Any,
    clock: Clock,
    plan: Plan,
    work_messages: list[dict[str, Any]],
    summary: str,
) -> tuple[str, list[vg.CheckResult], list[vg.Gap]]:
  """Deterministic gates + read-only verifier + up to 2 repair rounds."""
  budget = clock.budget
  verify_cut = budget.save_at - min(budget.wrap_sec, 5.0)
  results: list[vg.CheckResult] = []
  unresolved: list[vg.Gap] = []

  for round_no in range(MAX_REPAIR_ROUNDS + 1):
    if session.cancelled.is_set() or clock.elapsed() >= verify_cut:
      break
    try:
      results, gate_gaps = await vg.run_gates(session, plan.deliverables)
    except taskbridge.Cancelled:
      return summary, results, unresolved
    passed = sum(1 for r in results if r.passed)
    await session.log(
        f"verify round {round_no + 1}: deterministic gates {passed}/{len(results)} pass\n"
        + vg.format_results(results)[:2000]
    )
    gaps: list[vg.Gap] = list(gate_gaps)

    repairs_left = MAX_REPAIR_ROUNDS - round_no
    remaining = verify_cut - clock.elapsed()
    min_verifier = min(60.0, max(1.5, budget.total * 0.02))
    if remaining >= min_verifier:
      share = remaining / (repairs_left + 1)
      verifier_wrap = min(verify_cut, clock.elapsed() + max(min_verifier, share))
      try:
        verdict_gaps, raw = await run_verifier(
            session, clock, plan, summary, results, verifier_wrap
        )
      except taskbridge.Cancelled:
        return summary, results, unresolved
      except Exception as exc:  # pylint: disable=broad-exception-caught
        await session.log(f"verifier failed: {type(exc).__name__}: {exc}"[:400])
        verdict_gaps, raw = [], ""
      await session.log(f"verifier round {round_no + 1}: {str(raw)[:1000]}")
      for i, line in enumerate(verdict_gaps):
        gaps.append(vg.Gap(f"verifier:{i + 1}", line, source="verifier"))
    else:
      await session.log("verifier skipped: not enough time")

    if not gaps:
      unresolved = []
      return summary, results, unresolved

    if round_no >= MAX_REPAIR_ROUNDS or clock.elapsed() >= verify_cut - 1.0:
      unresolved = gaps
      await session.log(
          "unresolved after repair rounds: "
          + "; ".join(f"{g.name} ({g.detail[:120]})" for g in gaps)[:1500]
      )
      return summary, results, unresolved

    # Repair: continue the worker conversation with the exact gap list.
    remaining = max(0.0, verify_cut - clock.elapsed())
    repair_wrap = clock.elapsed() + remaining / repairs_left
    prompt_text = repair_prompt(gaps)
    if work_messages and work_messages[-1].get("role") == "user" and isinstance(
        work_messages[-1].get("content"), str
    ):
      # Avoid two consecutive user messages when the work step ended on a
      # wrap-up/nudge prompt with no assistant text.
      work_messages[-1] = {
          **work_messages[-1],
          "content": work_messages[-1]["content"] + "\n\n" + prompt_text,
      }
    else:
      work_messages.append({"role": "user", "content": prompt_text})
    await session.log(
        f"repair round {round_no + 1}: {len(gaps)} gap(s) sent back to the worker"
    )
    try:
      new_summary = await run_agent(
          session,
          clock,
          plan,
          work_messages,
          plan.tools,
          repair_wrap,
          final=True,
      )
    except taskbridge.Cancelled:
      return summary, results, unresolved
    if new_summary.strip():
      summary = new_summary.strip()
      session.final_message = summary

  # Ran out of time before a clean result: keep the last gaps as unresolved.
  if not unresolved and results:
    unresolved = [
        vg.Gap(r.name, r.detail, source="artifact")
        for r in results
        if not r.passed
    ]
  return summary, results, unresolved


def compose_final(
    summary: str,
    plan: Plan,
    results: list[vg.CheckResult],
    unresolved: list[vg.Gap],
) -> str:
  """Builds the final_message: the model's summary + verification report."""
  text = (summary or "").strip() or (
      "Work stopped before a model summary was written; see the deliverables"
      f" listed below and in {plan.workdir}."
  )
  lines = [text, "", "## Deliverables (harness verification)"]
  if results:
    for r in results:
      mark = "OK" if r.passed else "GAP"
      lines.append(f"- {mark} {r.name} — {r.detail}")
  else:
    for d in plan.deliverables:
      lines.append(f"- {d.path} ({d.kind}) — not verified (verification did not run)")
  if unresolved:
    lines.append("")
    lines.append("## Unresolved verification items")
    for g in unresolved:
      lines.append(f"- [{g.source}] {g.name}: {g.detail}")
  elif results:
    lines.append("")
    lines.append("## Verification status")
    lines.append("All deterministic verification gates passed.")
  else:
    lines.append("")
    lines.append("## Verification status")
    lines.append(
        "Verification gates did not run before the save point; check the"
        " deliverables listed above manually."
    )
  return "\n".join(lines).strip()[:200_000]


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


async def solve(session: Any) -> str:
  """Runs Recon -> Plan -> Work -> Verify -> Self-repair and returns the summary."""
  clock = Clock(session)
  plan: Plan | None = None
  summary = ""
  results: list[vg.CheckResult] = []
  unresolved: list[vg.Gap] = []
  try:
    report = await recon(session, clock)
    # A minimal fallback summary so a cancel before the model answers still
    # tells the grader what was requested.
    session.final_message = (
        "Work stopped before a final summary was written. Requested"
        " deliverables: "
        + ", ".join(d.path for d in report.deliverables)
        + f". Workdir: {session.workdir}"
    )
    plan = await build_plan(session, report, clock)
    if session.cancelled.is_set():
      return session.final_message

    work_messages: list[dict[str, Any]] = [
        {"role": "system", "content": worker_system(plan)},
        {"role": "user", "content": worker_user(plan, clock)},
    ]
    await session.log(
        f"work: start, {max(0, int(clock.step_left(clock.budget.work_end)))} s"
        " until verification phase"
    )
    summary = await run_agent(
        session,
        clock,
        plan,
        work_messages,
        plan.tools,
        clock.budget.work_end,
        final=True,
    )
    if session.cancelled.is_set():
      return session.final_message or summary
    summary = (summary or session.final_message or "").strip()

    summary, results, unresolved = await verify_and_repair(
        session, clock, plan, work_messages, summary
    )
    if session.cancelled.is_set():
      return session.final_message or summary
    final = compose_final(summary, plan, results, unresolved)
    session.final_message = final
    await session.log(
        f"done: {len(results)} gate(s), {len(unresolved)} unresolved item(s)"
    )
    return final
  except taskbridge.Cancelled:
    if session.final_message:
      return session.final_message
    if plan is not None:
      return compose_final(summary, plan, results, unresolved)
    return "(stopped: time is up)"
  except Exception as exc:  # pylint: disable=broad-exception-caught
    # If a summary exists, taskbridge sends it as `done`; otherwise `error`.
    if session.final_message:
      await session.log(f"harness error after summary: {type(exc).__name__}: {exc}"[:1000])
      return session.final_message
    raise
