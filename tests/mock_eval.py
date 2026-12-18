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

"""Docker-free mock evaluator for the PLE serve protocol (version 1).

It starts `serve.py` as a real process on a free port, plays the evaluator over
an actual WebSocket connection, and backs:

- the model endpoint with a scripted OpenAI-compatible Chat Completions server,
- the task container with a local sandbox directory (bash / read_file /
  write_file executed for real),
- the task's MCP server with a Streamable-HTTP JSON-RPC server (paginated
  80-tool catalog, JSON and SSE replies) reached only through `http` frames,
- timeout cancellation: a `cancel` frame at a chosen time, in-flight requests
  failed with "cancelled: the time is up", then the protocol's 10-second
  window for `done`.

Run the whole file either way:

    .venv/bin/python tests/mock_eval.py
    uv run python tests/mock_eval.py
    .venv/bin/python -m pytest tests/mock_eval.py -q

The unit tests at the bottom cover `verify/units.py`, `verify/artifacts.py`,
`verify/gates.py` formatting, `prompts/`, `submission.yaml` (through the
official `kit.spec`), the 10/60/30 + 20-minute budget, and taskbridge's 10 MB
write chunking.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import pathlib
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

import taskbridge  # noqa: E402
from verify import artifacts as va  # noqa: E402
from verify import gates as vg  # noqa: E402
from verify import units as vu  # noqa: E402
import harness  # noqa: E402
import prompts  # noqa: E402

MAX_OUTPUT_BYTES = 100_000
MAX_WRITE_BYTES = 10_000_000


# ---------------------------------------------------------------------------
# Scripted OpenAI-compatible Chat Completions server
# ---------------------------------------------------------------------------

_STAGE_RE = __import__("re").compile(r"HARNESS_STAGE=(\w+)")


class FakeModelServer:
  """Serves POST /v1/chat/completions from a per-stage script.

  `work_turns[i]` answers the i-th assistant turn of the worker conversation
  (indexed by the number of assistant messages already in the history, so a
  self-repair continuation picks up where it left off). `verify_turns[k]`
  answers the k-th fresh verifier conversation.

  A turn is `{"text": "..."}` or `{"tool_calls": [{"name": ..., "arguments":
  {...}}], "text": optional}`.
  """

  def __init__(self, scenario: dict[str, Any]):
    self.scenario = scenario
    self.requests: list[dict[str, Any]] = []
    self.lock = threading.Lock()
    self.verify_round = 0
    self.call_counter = 0
    outer = self

    class Handler(BaseHTTPRequestHandler):
      protocol_version = "HTTP/1.1"

      def log_message(self, *args: Any) -> None:  # silence
        return

      def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        if self.path.rstrip("/") != "/v1/chat/completions":
          self._send(404, {"error": {"message": "not found"}})
          return
        try:
          req = json.loads(body)
        except ValueError:
          self._send(400, {"error": {"message": "bad json"}})
          return
        status, payload = outer._respond(req)
        if payload is None:  # client went away while hanging
          return
        self._send(status, payload)

      def _send(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload).encode("utf-8")
        try:
          self.send_response(status)
          self.send_header("Content-Type", "application/json")
          self.send_header("Content-Length", str(len(data)))
          self.end_headers()
          self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, OSError):
          pass

    self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    self.httpd.daemon_threads = True
    self.port = self.httpd.server_address[1]
    self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
    self.thread.start()

  @property
  def base_url(self) -> str:
    return f"http://127.0.0.1:{self.port}/v1"

  def close(self) -> None:
    self.httpd.shutdown()
    self.httpd.server_close()

  def _respond(self, req: dict[str, Any]) -> tuple[int, dict[str, Any] | None]:
    messages = req.get("messages") or []
    system = ""
    for m in messages:
      if m.get("role") == "system":
        content = m.get("content")
        if isinstance(content, list):
          system = "\n".join(
              str(part.get("text", "")) for part in content if isinstance(part, dict)
          )
        else:
          system = str(content or "")
        break
    match = _STAGE_RE.search(system)
    stage = match.group(1) if match else "UNKNOWN"
    tools = [
        str(((t or {}).get("function") or {}).get("name") or "")
        for t in (req.get("tools") or [])
    ]
    assistant_count = sum(1 for m in messages if m.get("role") == "assistant")
    with self.lock:
      record = {
          "stage": stage,
          "tools": tools,
          "tool_choice": req.get("tool_choice"),
          "assistant_count": assistant_count,
          "model": req.get("model"),
          "temperature": req.get("temperature"),
          "messages": messages,
      }
      self.requests.append(record)
      if stage == "VERIFY":
        if assistant_count == 0:
          self.verify_round += 1
        turns = self.scenario.get("verify_turns") or [{"text": "PASS"}]
        pick = turns[min(self.verify_round - 1, len(turns) - 1)]
      else:
        turns = self.scenario.get("work_turns") or []
        pick = turns[assistant_count] if assistant_count < len(turns) else {"text": "Done."}

    if self.scenario.get("hang_model"):
      time.sleep(30)
      return 200, None
    delay = pick.get("delay")
    if delay:
      time.sleep(float(delay))

    message: dict[str, Any] = {"role": "assistant"}
    calls = pick.get("tool_calls")
    if calls:
      message["content"] = pick.get("text")
      message["tool_calls"] = []
      for call in calls:
        with self.lock:
          self.call_counter += 1
          call_id = f"call_{self.call_counter}"
        arguments = call.get("arguments", {})
        if not isinstance(arguments, str):
          arguments = json.dumps(arguments)
        message["tool_calls"].append({
            "id": call_id,
            "type": "function",
            "function": {"name": call["name"], "arguments": arguments},
        })
      finish = "tool_calls"
    else:
      message["content"] = pick.get("text") or ""
      finish = "stop"
    with self.lock:
      self.call_counter += 1
      n = self.call_counter
    payload = {
        "id": f"chatcmpl-{n}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": req.get("model") or "gemini-4-hydrogen",
        "choices": [{
            "index": 0,
            "message": message,
            "finish_reason": finish,
        }],
        "usage": {
            "prompt_tokens": 120,
            "completion_tokens": 30,
            "total_tokens": 150,
            "prompt_tokens_details": {"cached_tokens": 10},
        },
    }
    return 200, payload


# ---------------------------------------------------------------------------
# Mock Streamable-HTTP MCP server (reached through `http` request frames)
# ---------------------------------------------------------------------------

_PAGE_SIZE = 30


def _catalog() -> list[dict[str, Any]]:
  relevant = [
      ("search_documents", "Search the project document library for documents by keyword."),
      ("read_document", "Read one project document from the document library by id."),
      ("list_spreadsheets", "List spreadsheet workbooks in the project workspace."),
      ("read_spreadsheet", "Read cells from a spreadsheet workbook range."),
      ("list_emails", "List emails in the project mailbox."),
      ("read_email", "Read one email message by id."),
      ("get_cad_sheets", "Get the sheet list of a CAD drawing set."),
      ("send_email", "Send an email message from the project mailbox."),
  ]
  tools = [
      {
          "name": name,
          "description": desc,
          "inputSchema": {
              "type": "object",
              "properties": {"query": {"type": "string"}, "id": {"type": "string"}},
              "required": [],
          },
      }
      for name, desc in relevant
  ]
  for i in range(72):
    tools.append({
        "name": f"ledger_entry_{i:02d}",
        "description": f"Post accounting ledger entry {i} to the finance ledger system.",
        "inputSchema": {"type": "object", "properties": {"amount": {"type": "number"}}},
    })
  return tools


class MockMCP:
  """Streamable-HTTP JSON-RPC MCP server: paginated tools/list + SSE tool calls."""

  def __init__(self):
    self.tools = _catalog()
    self.calls: list[dict[str, Any]] = []
    self.http_methods: list[str] = []
    self.lock = threading.Lock()
    outer = self

    class Handler(BaseHTTPRequestHandler):
      protocol_version = "HTTP/1.1"

      def log_message(self, *args: Any) -> None:
        return

      def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        if not self.path.startswith("/mcp"):
          self._reply(404, {}, b"")
          return
        try:
          msg = json.loads(body or b"{}")
        except ValueError:
          self._reply(400, {}, b"invalid json")
          return
        with outer.lock:
          outer.calls.append({"message": msg, "headers": dict(self.headers)})
          outer.http_methods.append(self.command)
        method = msg.get("method")
        rid = msg.get("id")
        if method == "initialize":
          result = {
              "protocolVersion": "2025-06-18",
              "capabilities": {"tools": {"listChanged": False}},
              "serverInfo": {"name": "mock-apps", "version": "1.0"},
          }
          self._reply(
              200,
              {"Content-Type": "application/json", "Mcp-Session-Id": "mock-session-1"},
              json.dumps({"jsonrpc": "2.0", "id": rid, "result": result}).encode(),
          )
        elif method == "notifications/initialized":
          self._reply(202, {"Mcp-Session-Id": "mock-session-1"}, b"")
        elif method == "tools/list":
          params = msg.get("params") or {}
          cursor = params.get("cursor")
          start = int(cursor.split(":")[1]) if isinstance(cursor, str) and cursor.startswith("page:") else 0
          page = outer.tools[start : start + _PAGE_SIZE]
          result: dict[str, Any] = {"tools": page}
          if start + _PAGE_SIZE < len(outer.tools):
            result["nextCursor"] = f"page:{start + _PAGE_SIZE}"
          self._reply(
              200,
              {"Content-Type": "application/json", "Mcp-Session-Id": "mock-session-1"},
              json.dumps({"jsonrpc": "2.0", "id": rid, "result": result}).encode(),
          )
        elif method == "tools/call":
          params = msg.get("params") or {}
          name = str(params.get("name"))
          args = params.get("arguments") or {}
          text = f"MOCK_RESULT:{name}:{json.dumps(args, sort_keys=True)}"
          result = {
              "content": [{"type": "text", "text": text}],
              "isError": False,
          }
          # SSE response to exercise MCPClient's SSE parsing
          payload = (
              "event: message\n"
              f"data: {json.dumps({'jsonrpc': '2.0', 'id': rid, 'result': result})}\n\n"
          ).encode()
          self._reply(
              200,
              {"Content-Type": "text/event-stream", "Mcp-Session-Id": "mock-session-1"},
              payload,
          )
        else:
          self._reply(
              200,
              {"Content-Type": "application/json"},
              json.dumps({"jsonrpc": "2.0", "id": rid,
                          "error": {"code": -32601, "message": "method not found"}}).encode(),
          )

      def _reply(self, status: int, headers: dict[str, str], body: bytes) -> None:
        try:
          self.send_response(status)
          for k, v in headers.items():
            self.send_header(k, v)
          self.send_header("Content-Length", str(len(body)))
          self.end_headers()
          if body:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
          pass

    self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    self.httpd.daemon_threads = True
    self.port = self.httpd.server_address[1]
    self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
    self.thread.start()

  @property
  def url(self) -> str:
    return f"http://127.0.0.1:{self.port}/mcp/"

  def close(self) -> None:
    self.httpd.shutdown()
    self.httpd.server_close()


# ---------------------------------------------------------------------------
# Mock evaluator over a real WebSocket to serve.py
# ---------------------------------------------------------------------------


def _free_port() -> int:
  with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    return sock.getsockname()[1]


class EvalResult:
  def __init__(self) -> None:
    self.done: bool = False
    self.final_message: str | None = None
    self.error: str | None = None
    self.logs: list[str] = []
    self.usages: list[dict[str, Any]] = []
    self.requests: list[dict[str, Any]] = []
    self.write_chunks: list[int] = []
    self.write_appends: list[bool] = []
    self.max_inflight: int = 0
    self.task_sent_at: float = 0.0
    self.cancel_sent_at: float | None = None
    self.done_at: float | None = None
    self.malformed: int = 0
    self.files: dict[str, bytes] = {}
    self.model_requests: list[dict[str, Any]] = []
    self.mcp_calls: list[dict[str, Any]] = []
    self.serve_stderr: str = ""
    self.protocol_errors: list[str] = []

  @property
  def cancel_to_done(self) -> float | None:
    if self.cancel_sent_at is None or self.done_at is None:
      return None
    return self.done_at - self.cancel_sent_at

  def request_kinds(self) -> list[str]:
    return [r["type"] for r in self.requests]


async def run_eval(
    instruction: str,
    *,
    scenario: dict[str, Any] | None = None,
    mcp: bool = False,
    agent_timeout: float | None = 120.0,
    cancel_after: float | None = None,
    latency: float = 0.0,
    input_files: dict[str, str] | None = None,
    serve_env: dict[str, str] | None = None,
    keep_sandbox: bool = False,
) -> EvalResult:
  """Runs one task against serve.py over a real WebSocket and returns frames."""
  scenario = scenario or {}
  sandbox = pathlib.Path(tempfile.mkdtemp(prefix="ple-mock-eval-"))
  workdir = sandbox / "app"
  workdir.mkdir(parents=True)
  for rel, content in (input_files or {}).items():
    target = workdir / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")

  fake_model = FakeModelServer(scenario)
  mcp_server = MockMCP() if mcp else None
  result = EvalResult()
  port = _free_port()
  env = os.environ.copy()
  env.update(
      PORT=str(port),
      OPENAI_BASE_URL=fake_model.base_url,
      OPENAI_API_KEY="mock-key",
      MODEL_BASE_URL=fake_model.base_url,
      MODEL_API_KEY="mock-key",
      MODEL_API="google-cloud/gemini-4-hydrogen",
      MODEL_NAME="gemini-4-hydrogen",
      PYTHONUNBUFFERED="1",
      PYTHONDONTWRITEBYTECODE="1",
  )
  env.pop("ANTHROPIC_BASE_URL", None)
  env.pop("GOOGLE_GEMINI_BASE_URL", None)
  if serve_env:
    env.update(serve_env)

  proc: asyncio.subprocess.Process | None = None
  try:
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        str(ROOT / "serve.py"),
        cwd=str(ROOT),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )

    async def wait_listening() -> None:
      assert proc and proc.stdout
      while True:
        line = await asyncio.wait_for(proc.stdout.readline(), timeout=15)
        if not line:
          err = (await proc.stderr.read()).decode("utf-8", "replace") if proc.stderr else ""
          raise RuntimeError(f"serve.py exited before listening:\n{err[-3000:]}")
        if b"listening on" in line:
          return

    await asyncio.wait_for(wait_listening(), timeout=20)

    async with taskbridge_ws_connect(port) as ws:
      send_lock = asyncio.Lock()
      pending: dict[str, dict[str, Any]] = {}
      inflight = 0
      cancelled = False
      done_event = asyncio.Event()

      async def send_json(obj: dict[str, Any]) -> None:
        async with send_lock:
          await ws.send(json.dumps(obj))

      def remaining_time() -> float | None:
        if agent_timeout is None:
          return None
        return agent_timeout - (time.monotonic() - result.task_sent_at)

      def finish_request(rid: str, payload: dict[str, Any]) -> None:
        entry = pending.get(rid)
        if entry is None or entry.get("replied"):
          return

        async def _send() -> None:
          if entry.get("replied"):
            return
          entry["replied"] = True
          await send_json({"type": "result", "id": rid, **payload})

        asyncio.ensure_future(_send())

      async def handle_exec(rid: str, msg: dict[str, Any]) -> None:
        nonlocal inflight
        try:
          command = msg["command"]
          timeout = float(msg.get("timeout_sec") or 120)
          timeout = max(1.0, min(timeout, 600.0))
          left = remaining_time()
          if left is not None:
            timeout = max(1.0, min(timeout, left - 2 if left > 3 else 1.0))
          if latency:
            await asyncio.sleep(latency)
          sub = await asyncio.create_subprocess_exec(
              "bash",
              "-c",
              command,
              cwd=str(workdir),
              stdout=asyncio.subprocess.PIPE,
              stderr=asyncio.subprocess.STDOUT,
              start_new_session=True,
          )
          pending[rid]["proc"] = sub
          timed_out = False
          try:
            out, _ = await asyncio.wait_for(sub.communicate(), timeout=timeout)
            code = sub.returncode
          except asyncio.TimeoutError:
            timed_out = True
            with _suppress_process_error():
              os.killpg(sub.pid, signal.SIGKILL)
            await sub.wait()
            out, code = b"", 124
          except asyncio.CancelledError:
            with _suppress_process_error():
              os.killpg(sub.pid, signal.SIGKILL)
            raise
          if cancelled or pending[rid].get("replied"):
            return
          text = out.decode("utf-8", "replace")
          truncated = len(out) > MAX_OUTPUT_BYTES
          if truncated:
            half = MAX_OUTPUT_BYTES // 2
            text = (
                out[:half].decode("utf-8", "replace")
                + "\n[... truncated ...]\n"
                + out[-half:].decode("utf-8", "replace")
            )
          finish_request(
              rid,
              {
                  "exit_code": code,
                  "output": text,
                  "truncated": truncated,
                  "timed_out": timed_out,
              },
          )
        finally:
          inflight -= 1

      def resolve_path(raw: str) -> pathlib.Path:
        p = pathlib.Path(raw)
        if not p.is_absolute():
          p = workdir / p
        resolved = p.resolve()
        if sandbox.resolve() not in (resolved, *resolved.parents):
          raise ValueError(f"path outside the mock task container: {raw}")
        return resolved

      async def handle_read(rid: str, msg: dict[str, Any]) -> None:
        nonlocal inflight
        try:
          if latency:
            await asyncio.sleep(latency)
          path = resolve_path(msg["path"])
          if not path.is_file():
            finish_request(rid, {"ok": False, "error": f"no such file: {msg['path']}"})
            return
          data = path.read_bytes()
          size = len(data)
          truncated = size > MAX_WRITE_BYTES
          payload = data[:MAX_WRITE_BYTES]
          finish_request(
              rid,
              {
                  "ok": True,
                  "content_b64": base64.b64encode(payload).decode(),
                  "size": size,
                  "truncated": truncated,
              },
          )
        except Exception as exc:  # noqa: BLE001
          finish_request(rid, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        finally:
          inflight -= 1

      async def handle_write(rid: str, msg: dict[str, Any]) -> None:
        nonlocal inflight
        try:
          if latency:
            await asyncio.sleep(latency)
          encoded = msg.get("content_b64")
          data = base64.b64decode(encoded, validate=True)
          result.write_chunks.append(len(data))
          result.write_appends.append(bool(msg.get("append")))
          if len(data) > MAX_WRITE_BYTES:
            finish_request(rid, {"ok": False, "error": "write_file payload over 10 MB"})
            result.protocol_errors.append("write_file payload over 10 MB")
            return
          path = resolve_path(msg["path"])
          path.parent.mkdir(parents=True, exist_ok=True)
          mode = "ab" if msg.get("append") else "wb"
          with open(path, mode) as fh:
            fh.write(data)
          finish_request(rid, {"ok": True, "size": path.stat().st_size})
        except Exception as exc:  # noqa: BLE001
          finish_request(rid, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        finally:
          inflight -= 1

      def url_allowed(url: str) -> bool:
        if not mcp_server:
          return False
        base = mcp_server.url
        return (
            url == base
            or url.startswith(base.rstrip("/") + "/")
            or url.startswith(base + "?")
        )

      async def handle_http(rid: str, msg: dict[str, Any]) -> None:
        nonlocal inflight
        try:
          url = msg["url"]
          if not url_allowed(url):
            finish_request(rid, {"ok": False, "error": f"url not allowed: {url}"})
            result.protocol_errors.append(f"http url not allowed: {url}")
            return
          method = str(msg.get("method") or "POST").upper()
          headers = msg.get("headers") or {}
          body = base64.b64decode(msg.get("body_b64") or "")
          timeout = float(msg.get("timeout_sec") or 120)
          timeout = max(1.0, min(timeout, 600.0))

          if latency:
            await asyncio.sleep(latency)

          def do_request() -> tuple[int, dict[str, str], bytes]:
            request = urllib.request.Request(
                url,
                data=None if method in ("GET", "HEAD") else body,
                method=method,
            )
            for key, value in headers.items():
              request.add_header(key, value)
            try:
              with urllib.request.urlopen(request, timeout=timeout) as resp:
                return resp.status, dict(resp.headers), resp.read()
            except urllib.error.HTTPError as err:
              return err.code, dict(err.headers), err.read()

          status, resp_headers, resp_body = await asyncio.to_thread(do_request)
          finish_request(
              rid,
              {
                  "ok": True,
                  "status": status,
                  "headers": resp_headers,
                  "body_b64": base64.b64encode(resp_body).decode(),
                  "truncated": False,
              },
          )
        except Exception as exc:  # noqa: BLE001
          finish_request(rid, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        finally:
          inflight -= 1

      handlers = {
          "exec": handle_exec,
          "read_file": handle_read,
          "write_file": handle_write,
          "http": handle_http,
      }
      request_tasks: set[asyncio.Task[Any]] = set()

      async def cancel_timer() -> None:
        nonlocal cancelled
        assert cancel_after is not None
        await asyncio.sleep(cancel_after)
        if done_event.is_set():
          return
        result.cancel_sent_at = time.monotonic()
        cancelled = True
        await send_json({"type": "cancel", "reason": "timeout"})
        for rid, entry in list(pending.items()):
          if entry.get("replied"):
            continue
          proc_inner = entry.get("proc")
          if proc_inner is not None and proc_inner.returncode is None:
            with _suppress_process_error():
              os.killpg(proc_inner.pid, signal.SIGKILL)
          finish_request(rid, {"ok": False, "error": "cancelled: the time is up"})
          entry["replied"] = True
        # close pending reply tasks after a tick
        await asyncio.sleep(0.05)

      task_message: dict[str, Any] = {
          "type": "task",
          "protocol": 1,
          "session": "mock-eval-session",
          "instruction": instruction,
          "workdir": str(workdir),
          "limits": {
              "agent_timeout_sec": int(agent_timeout) if agent_timeout else None,
              "exec_timeout_sec": 600,
              "max_output_bytes": MAX_OUTPUT_BYTES,
              "max_write_bytes": MAX_WRITE_BYTES,
          },
          "mcp_servers": (
              [{"name": "apps", "url": mcp_server.url, "transport": "streamable-http"}]
              if mcp_server
              else []
          ),
      }
      result.task_sent_at = time.monotonic()
      await send_json(task_message)

      timer_task: asyncio.Task[Any] | None = None
      if cancel_after is not None:
        timer_task = asyncio.create_task(cancel_timer())

      try:
        async for raw in ws:
          try:
            msg = json.loads(raw)
          except ValueError:
            result.malformed += 1
            continue
          if not isinstance(msg, dict):
            result.malformed += 1
            continue
          kind = msg.get("type")
          if kind == "log":
            result.logs.append(str(msg.get("text") or ""))
          elif kind == "usage":
            model_val = msg.get("model")
            ok_model = model_val is None or isinstance(model_val, str)
            ok_ints = all(
                isinstance(msg.get(k, 0), int)
                and not isinstance(msg.get(k, 0), bool)
                and 0 <= msg.get(k, 0) <= 2**53 - 1
                for k in ("input_tokens", "output_tokens", "cache_read_tokens")
            )
            if not (ok_model and ok_ints):
              result.protocol_errors.append(f"malformed usage frame: {msg}")
            result.usages.append(msg)
          elif kind == "done":
            result.done = True
            result.final_message = str(msg.get("final_message") or "")
            result.done_at = time.monotonic()
            done_event.set()
            break
          elif kind == "error":
            result.error = str(msg.get("message") or "")
            result.done_at = time.monotonic()
            done_event.set()
            break
          elif kind in handlers:
            rid = msg.get("id")
            if not isinstance(rid, str) or not rid or rid in pending:
              result.malformed += 1
              continue
            pending[rid] = {"type": kind, "replied": False, "proc": None}
            result.requests.append({
                "type": kind,
                "id": rid,
                **{k: v for k, v in msg.items()
                   if k in ("command", "path", "timeout_sec", "method", "url", "append")},
            })
            inflight += 1
            result.max_inflight = max(result.max_inflight, inflight)
            task = asyncio.create_task(handlers[kind](rid, msg))
            request_tasks.add(task)
            task.add_done_callback(request_tasks.discard)
          else:
            result.malformed += 1
      finally:
        done_event.set()
        if timer_task is not None:
          timer_task.cancel()
        for task in list(request_tasks):
          task.cancel()
        if request_tasks:
          await asyncio.gather(*request_tasks, return_exceptions=True)

    # Snapshot the sandbox before cleanup
    for path in sorted(sandbox.rglob("*")):
      if path.is_file():
        rel = str(path.relative_to(sandbox))
        data = path.read_bytes()
        result.files[rel] = data[:2_000_000]
    result.model_requests = list(fake_model.requests)
    result.mcp_calls = list(mcp_server.calls) if mcp_server else []
  finally:
    if proc is not None and proc.returncode is None:
      with _suppress_process_error():
        proc.terminate()
      try:
        await asyncio.wait_for(proc.wait(), timeout=3)
      except asyncio.TimeoutError:
        with _suppress_process_error():
          proc.kill()
        await proc.wait()
      if proc.stderr is not None:
        try:
          result.serve_stderr = (await asyncio.wait_for(proc.stderr.read(), 1)).decode(
              "utf-8", "replace"
          )
        except Exception:  # noqa: BLE001
          pass
    fake_model.close()
    if mcp_server is not None:
      mcp_server.close()
    if keep_sandbox:
      result.files["__sandbox__"] = str(sandbox).encode()
    else:
      shutil.rmtree(sandbox, ignore_errors=True)
  return result


class _suppress_process_error:
  def __enter__(self) -> None:
    return None

  def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
    return exc_type is not None and issubclass(exc_type, (ProcessLookupError, PermissionError, OSError))


class taskbridge_ws_connect:
  """Small wrapper so the import of websockets stays local to the run."""

  def __init__(self, port: int):
    self.port = port
    self._cm: Any = None

  async def __aenter__(self) -> Any:
    import websockets

    self._cm = websockets.connect(
        f"ws://127.0.0.1:{self.port}",
        max_size=16 * 2**20,
        ping_interval=None,
        open_timeout=10,
    )
    return await self._cm.__aenter__()

  async def __aexit__(self, *exc: Any) -> None:
    if self._cm is not None:
      await self._cm.__aexit__(*exc)


# ---------------------------------------------------------------------------
# Unit tests
# ---------------------------------------------------------------------------


def test_units_dimension_and_claims() -> None:
  q = vu.parse_quantity("12.5 kN/m^2")
  assert q.dimension == vu.parse_quantity("12.5 kPa").dimension
  assert abs(q.si_value - 12500.0) < 1e-6
  assert abs(vu.convert(1.0, "ksi", "MPa") - 6.894757) < 1e-4
  assert abs(vu.convert(1.0, "ft", "m") - 0.3048) < 1e-9
  assert abs(vu.convert(1.0, "gpm", "L/s") - 0.0630901964) < 1e-6
  assert abs(vu.convert(1.0, "ton_refrigeration", "kW") - 3.5168528) < 1e-4
  assert abs(vu.convert(36.0, "km/h", "m/s") - 10.0) < 1e-9
  assert vu.same_dimension("kN*m", "kJ")
  assert vu.same_dimension("kN*m", "J")
  assert not vu.same_dimension("kN", "kPa")
  assert vu.same_dimension("psi", "N/mm^2")  # both pressure (MPa)

  ok, _ = vu.check_dimension_equation("N = kg*m/s^2")
  assert ok
  ok, _ = vu.check_dimension_equation("W = V*A")
  assert ok
  ok, _ = vu.check_dimension_equation("V = A*Ω")
  assert ok
  ok, _ = vu.check_dimension_equation("Pa = N/m^2")
  assert ok
  ok, _ = vu.check_dimension_equation("kPa = kN/m^2")
  assert ok
  ok, detail = vu.check_dimension_equation("J = W")
  assert not ok and "mismatch" in detail
  ok, _ = vu.check_dimension_equation("kN = 1000*N")
  assert ok

  results = vu.check_claims([
      {"name": "pressure", "lhs": "12.5 kPa", "rhs": "12.5 kN/m^2"},
      {"name": "bad pressure", "lhs": "12.5 kPa", "rhs": "12.5 kN/m"},
      {"name": "force", "value": 1000, "unit": "lbf", "expected": 4.4482, "expected_unit": "kN", "rel_tol": 0.001},
      {"name": "bad force", "value": 1000, "unit": "lbf", "expected": 5.0, "expected_unit": "kN"},
      {"name": "eq ok", "equation": "V = A*Ω"},
      {"name": "eq bad", "equation": "W = N"},
      {"name": "bounds", "value": 0.92, "unit": "1", "bounds": {"min": 0, "max": 1}},
      {"name": "bounds bad", "value": 1.2, "unit": "1", "bounds": {"min": 0, "max": 1}},
      {"name": "dim", "dimension_of": "kPa", "expected_dimension": "N/m^2"},
      {"name": "sanity negative", "value": -5, "unit": "kPa", "bounds": {"min": 0}},
  ])
  by_name = {r.name: r for r in results}
  assert by_name["pressure"].ok, by_name["pressure"].detail
  assert not by_name["bad pressure"].ok
  assert by_name["force"].ok, by_name["force"].detail
  assert by_name["bad force"].ok is False
  assert by_name["eq ok"].ok, by_name["eq ok"].detail
  assert not by_name["eq bad"].ok
  assert by_name["bounds"].ok
  assert not by_name["bounds bad"].ok
  assert by_name["dim"].ok
  assert not by_name["sanity negative"].ok
  # malformed input never raises
  bad = vu.check_claims("not json")
  assert bad and not bad[0].ok
  assert vu.check_claims([]) == []


def test_artifacts_checklist_and_validators() -> None:
  wd = "/app"
  # 1) relative deliverable on a Deliverable: line; zip contents in parens skipped
  items = va.extract_checklist(
      "Prepare the package.\n\nDeliverable: output/submission.zip  (containing report.md and calc.py)\n",
      wd,
  )
  assert [d.path for d in items] == ["/app/output/submission.zip"], items
  assert items[0].kind == "zip" and items[0].source == "explicit"

  # 2) absolute IFC path + output directory
  items = va.extract_checklist(
      "Write the IFC4 site model to /app/files/frontier__DCBim__p6_002/submission/model.ifc .\n"
      "Save all supporting files in /app/output/ .\n",
      wd,
  )
  paths = {d.path: d.kind for d in items}
  assert paths.get("/app/files/frontier__DCBim__p6_002/submission/model.ifc") == "ifc", paths
  assert paths.get("/app/output/") == "dir", paths

  # 3) /filesystem absolute zip
  items = va.extract_checklist(
      "Submit the archive at /filesystem/struct__roof/output/submission.zip.\n",
      wd,
  )
  assert items[0].path == "/filesystem/struct__roof/output/submission.zip"
  assert items[0].kind == "zip"

  # 4) mock workdir path + relative file
  items = va.extract_checklist(
      "Deliverable: output/report.md (a short Markdown memo).\n",
      "/tmp/ple-mock/app",
  )
  assert items[0].path == "/tmp/ple-mock/app/output/report.md", items

  # 5) nothing stated -> inferred default
  items = va.extract_checklist("Answer the engineering question.", wd)
  assert items and items[0].source == "inferred" and items[0].kind == "dir"

  assert va.classify_path("/x/submission.zip") == "zip"
  assert va.classify_path("/x/model.ifc") == "ifc"
  assert va.classify_path("/x/output/") == "dir"
  assert va.classify_path("/x/report.docx") == "docx"
  assert va.classify_path("/x/notes.md") == "text"

  # zip validation
  buf = io.BytesIO()
  with zipfile.ZipFile(buf, "w") as zf:
    zf.writestr("report.md", "# report")
    zf.writestr("calc.py", "print(1)")
  zip_bytes = buf.getvalue()
  ok, detail = va.validate_zip_bytes(zip_bytes)
  assert ok and "2 entries" in detail
  ok, _ = va.validate_zip_bytes(b"not a zip")
  assert not ok
  empty_buf = io.BytesIO()
  with zipfile.ZipFile(empty_buf, "w"):
    pass
  assert not va.validate_zip_bytes(empty_buf.getvalue())[0]

  # IFC validation
  ifc = (
      "ISO-10303-21;\nHEADER;\n"
      "FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');\n"
      "FILE_NAME('model.ifc','2026-12-18T00:00:00',(''),(''),'','','');\n"
      "FILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\n"
      "#1=IFCPROJECT('0YvctVUKr0kugbFTf53O9L',$,'Data Center',$,$,$,$,$,$);\n"
      "#2=IFCSITE('0YvctVUKr0kugbFTf53O9M',$,'Site',$,$,$,$,$,$,$,$,$,$,$);\n"
      "#3=IFCBUILDING('0YvctVUKr0kugbFTf53O9N',$,'Building',$,$,$,$,$,$,$,$,$);\n"
      "ENDSEC;\nEND-ISO-10303-21;\n"
  ).encode()
  ok, detail = va.validate_ifc_bytes(ifc)
  assert ok and "IFC4" in detail and "3 entities" in detail, detail
  assert not va.validate_ifc_bytes(ifc.replace(b"IFC4", b"IFC2X3"))[0]
  assert not va.validate_ifc_bytes(ifc.replace(b"END-ISO-10303-21;", b""))[0]
  assert not va.validate_ifc_bytes(b"hello world")[0]

  # OOXML validation
  obuf = io.BytesIO()
  with zipfile.ZipFile(obuf, "w") as zf:
    zf.writestr("[Content_Types].xml", "<Types/>")
    zf.writestr("xl/workbook.xml", "<workbook/>")
  assert va.validate_ooxml_bytes(obuf.getvalue(), "xlsx")[0]
  assert not va.validate_ooxml_bytes(obuf.getvalue(), "docx")[0]
  assert not va.validate_ooxml_bytes(zip_bytes, "xlsx")[0]

  assert va.validate_text_bytes(b"hello")[0]
  assert not va.validate_text_bytes(b"\xff\xfe\x00")[0]
  assert not va.validate_text_bytes(b"")[0]
  assert va.validate_pdf_bytes(b"%PDF-1.7\n...\n%%EOF\n")[0]
  assert not va.validate_pdf_bytes(b"not pdf")[0]

  # probe output parsing
  d_zip = va.Deliverable("/app/output/submission.zip", "zip")
  ok, detail = va.parse_probe_output(
      d_zip,
      '5000\n{"ok": true, "count": 2, "bad": null, "files": ["report.md", "calc.py"], "error": ""}\n',
  )
  assert ok and "zip ok: 2 entries" in detail
  assert not va.parse_probe_output(d_zip, "__NO_FILE__")[0]
  ok, _ = va.parse_probe_output(
      d_zip,
      '5000\n{"ok": false, "error": "not a valid zip archive"}\n',
  )
  assert not ok
  d_dir = va.Deliverable("/app/output/", "dir")
  ok, detail = va.parse_probe_output(
      d_dir, "12 /app/output/report.md\n30 /app/output/calc.py\n"
  )
  assert ok and "2 file(s)" in detail
  assert not va.parse_probe_output(d_dir, "__EMPTY_DIR__")[0]
  ok, detail = va.parse_probe_output(
      va.Deliverable("/app/x.zip", "zip"), "100\n__NO_PYTHON__\n"
  )
  assert ok and "existence only" in detail

  # real shell probes against a temp dir (zip, IFC, OOXML, dir, missing)
  with tempfile.TemporaryDirectory() as td:
    root = pathlib.Path(td)
    (root / "submission").mkdir()
    (root / "submission" / "model.ifc").write_bytes(ifc)
    (root / "output").mkdir()
    (root / "output" / "submission.zip").write_bytes(zip_bytes)
    (root / "output" / "book.xlsx").write_bytes(obuf.getvalue())
    (root / "output" / "bad.zip").write_bytes(b"garbage")
    probes = [
        (va.Deliverable(str(root / "output" / "submission.zip"), "zip"), True, "zip ok: 2 entries"),
        (va.Deliverable(str(root / "submission" / "model.ifc"), "ifc"), True, "IFC ok: schema IFC4"),
        (va.Deliverable(str(root / "output" / "book.xlsx"), "xlsx"), True, "OOXML xlsx ok"),
        (va.Deliverable(str(root / "output"), "dir"), True, "3 file(s)"),
        (va.Deliverable(str(root / "output" / "bad.zip"), "zip"), False, "BadZipFile"),
        (va.Deliverable(str(root / "output" / "missing.md"), "text"), False, "does not exist"),
    ]
    for deliverable, expected_ok, needle in probes:
      cmd = va.file_probe_command(deliverable)
      run = subprocess.run(
          ["bash", "-c", cmd], capture_output=True, text=True, timeout=30)
      ok, detail = va.parse_probe_output(deliverable, run.stdout)
      assert ok is expected_ok, (deliverable, detail, run.stderr)
      assert needle in detail, (deliverable, detail)


def test_prompts_and_discipline_detection() -> None:
  for name, keyword in [
      ("structural", "AISC"),
      ("civil", "settlement"),
      ("electrical", "ampacity"),
      ("mechanical", "NPSH"),
  ]:
    pack = prompts.load_discipline(name)
    assert pack and keyword.lower() in pack.lower(), name
  common = prompts.load_common()
  assert "harness_claims" in common and "dimension" in common.lower()
  full = prompts.load("electrical")
  assert "Common engineering verification rules" in full or "Common engineering" in full
  assert "Electrical engineering knowledge pack" in full
  assert prompts.load(None) == prompts.load_common()
  assert prompts.title("civil") == "Civil engineering"
  assert prompts.title(None) == "General"

  cases = {
      "Clash-free MEP routing through a data hall": "mechanical",
      "Clash-free MEP routing through a data hall on an offset structural grid": "mechanical",
      "wind diaphragm shear": "structural",
      "seismic diaphragm shear": "structural",
      "roof deck design": "structural",
      "Method package for a frame extension over an occupied floor": "structural",
      "lv cable sizing with voltage drop": "electrical",
      "Supplemental interconnection review memo for a solar project": "electrical",
      "Witness-test scope and schedule for municipal solar arrays": "electrical",
      "Settlement verification of spread footings on clay": "civil",
      "Street-tree revision worked into a landscape resubmittal": "civil",
      "Emergency spillway check": "civil",
      "Fill compaction acceptance": "civil",
      "Feasible data-center site design as an IFC model": "civil",
      "qwerty uiop": None,
  }
  for text, expected in cases.items():
    got = prompts.detect_discipline(text)
    assert got == expected, f"{text!r}: expected {expected}, got {got}"


def test_submission_yaml_against_official_spec() -> None:
  ple_root = ROOT.parent / "ple"
  if not ple_root.is_dir():
    print("  (skipped kit.spec test: ../ple not present)")
    return
  if str(ple_root) not in sys.path:
    sys.path.insert(0, str(ple_root))
  from kit import spec as kit_spec  # type: ignore

  sub = kit_spec.load(ROOT)
  assert sub.name == "gongback-ple-harness"
  assert sub.model.api == "google-cloud/gemini-4-hydrogen"
  assert sub.model.provider == "google-cloud"
  assert sub.model.name == "gemini-4-hydrogen"
  assert kit_spec.local_only(sub.model) == ""
  assert "{src}" in sub.install and "{src}" in sub.serve
  assert "/opt/harness/venv/bin/python" in sub.serve
  assert kit_spec.validate(kit_spec.yaml.safe_load((ROOT / "submission.yaml").read_text())) == []
  license_text = (ROOT / "LICENSE").read_text()
  assert "Apache License" in license_text and "Version 2.0" in license_text
  reqs = (ROOT / "requirements.txt").read_text()
  assert "websockets" in reqs and "openai" in reqs
  for name in ("serve.py", "harness.py", "taskbridge.py", "LICENSE", "submission.yaml"):
    assert (ROOT / name).is_file(), name


def test_budget_deadline_discipline() -> None:
  b = harness.make_budget(6 * 3600)
  assert b.plan_end == 0.10 * 21600
  assert b.work_end == 0.70 * 21600
  assert abs(b.save_margin - 20 * 60) < 1e-9
  assert b.save_at == 21600 - 1200
  # verify/repair window is the final 30% (including the 20-minute save margin)
  assert abs((b.save_at - b.work_end) - (0.30 * 21600 - 1200)) < 1e-9
  # short tasks scale the save margin down but keep ordering
  for total in (60.0, 120.0, 1800.0):
    s = harness.make_budget(total)
    assert 0 < s.plan_end < s.work_end < s.save_at < total
    assert s.save_margin <= total * 0.10 + 1e-9
  assert harness.prompts.detect_discipline("voltage drop cable") == "electrical"
  # verdict parsing
  assert harness.parse_verifier_verdict("PASS") == []
  assert harness.parse_verifier_verdict("**PASS**.") == []
  assert harness.parse_verifier_verdict("") == []
  gaps = harness.parse_verifier_verdict("1. Missing /app/output/x.zip\n2. Units mismatch: kN vs kPa")
  assert len(gaps) == 2 and gaps[0].startswith("Missing")
  # compose_final reports unresolved items and verified deliverables
  plan = harness.Plan(
      instruction="x", workdir="/app", discipline="civil",
      deliverables=[va.Deliverable("/app/output/report.md", "text")],
      pack="",
  )
  text = harness.compose_final(
      "Summary.", plan,
      [vg.CheckResult("deliverable:/app/output/report.md", True, "5 bytes")],
      [],
  )
  assert "OK deliverable:/app/output/report.md" in text
  assert "All deterministic verification gates passed." in text
  text = harness.compose_final(
      "Summary.", plan,
      [vg.CheckResult("deliverable:/app/output/report.md", False, "missing")],
      [vg.Gap("deliverable:/app/output/report.md", "missing")],
  )
  assert "Unresolved verification items" in text and "missing" in text


def test_taskbridge_write_chunking_over_10mb() -> None:
  async def scenario() -> None:
    class FakeWS:
      def __init__(self) -> None:
        self.queue: asyncio.Queue[Any] = asyncio.Queue()
        self.sent: list[dict[str, Any]] = []
        self.size = 0

      async def send(self, frame: str) -> None:
        msg = json.loads(frame)
        self.sent.append(msg)
        if msg.get("type") == "write_file":
          data = base64.b64decode(msg["content_b64"])
          if msg.get("append"):
            self.size += len(data)
          else:
            self.size = len(data)
          await self.queue.put(json.dumps(
              {"type": "result", "id": msg["id"], "ok": True, "size": self.size}
          ))

      def __aiter__(self):
        return self

      async def __anext__(self):
        item = await self.queue.get()
        if item is None:
          raise StopAsyncIteration
        return item

    ws = FakeWS()
    session = taskbridge.Session(ws, {
        "instruction": "x", "workdir": "/app",
        "limits": {"agent_timeout_sec": 60},
    })
    reader = asyncio.create_task(session._read())
    payload = b"a" * 10_500_000
    size = await session.write_file("/app/big.bin", payload)
    assert size == len(payload)
    ws.queue.put_nowait(None)
    await reader
    frames = [m for m in ws.sent if m.get("type") == "write_file"]
    assert len(frames) == 3, len(frames)
    assert [f["append"] for f in frames] == [False, True, True]
    chunks = [len(base64.b64decode(f["content_b64"])) for f in frames]
    assert all(c <= 10_000_000 for c in chunks)
    assert sum(chunks) == len(payload)

    # MCPClient parses SSE and JSON bodies
    sse = 'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n\n'
    msgs = taskbridge.MCPClient.messages(sse)
    assert msgs and msgs[0]["result"]["ok"] is True
    msgs = taskbridge.MCPClient.messages('{"jsonrpc":"2.0","id":2,"result":{"tools":[]}}')
    assert msgs and msgs[0]["id"] == 2

  asyncio.run(asyncio.wait_for(scenario(), 20))


# ---------------------------------------------------------------------------
# End-to-end mock evaluation scenarios (real WebSocket to serve.py)
# ---------------------------------------------------------------------------


def test_eval_flow_report_mcp_parallel_claims() -> None:
  report = "# Pump room submittal review\n\nPressure check: 12.5 kPa = 12.5 kN/m^2. Verdict: PASS.\n"
  claims = json.dumps([
      {"name": "pressure equivalence", "lhs": "12.5 kPa", "rhs": "12.5 kN/m^2"},
  ])
  instruction = (
      "You are reviewing a pump room submittal.\n\n"
      "Deliverable: output/report.md (a short Markdown memo)\n"
  )
  scenario = {
      "work_turns": [
          {
              "tool_calls": [
                  {"name": "bash", "arguments": {"command": "pwd; ls -la"}},
                  {"name": "mcp__apps__search_documents", "arguments": {"query": "pump"}},
              ]
          },
          {
              "tool_calls": [
                  {"name": "write_file", "arguments": {"path": "output/report.md", "content": report}},
                  {"name": "write_file", "arguments": {"path": ".harness_claims.json", "content": claims}},
              ]
          },
          {"tool_calls": [{"name": "read_file", "arguments": {"path": "output/report.md"}}]},
          {"text": "Wrote output/report.md: pump room review, pressure 12.5 kPa = 12.5 kN/m^2."},
      ],
      "verify_turns": [{"text": "PASS"}],
  }

  async def go() -> EvalResult:
    return await run_eval(
        instruction,
        scenario=scenario,
        mcp=True,
        agent_timeout=120.0,
        latency=0.15,
        input_files={"instructions.md": "Review the pump room submittal."},
    )

  result = asyncio.run(asyncio.wait_for(go(), 60))
  assert result.done, f"no done frame; error={result.error!r}; stderr={result.serve_stderr[-2000:]}"
  assert result.error is None
  assert result.malformed == 0, result.protocol_errors
  assert result.protocol_errors == [], result.protocol_errors

  assert "output/report.md" in (result.final_message or "")
  assert "All deterministic verification gates passed." in (result.final_message or "")
  assert "deliverable:" in (result.final_message or "") and "OK" in (result.final_message or "")

  kinds = result.request_kinds()
  assert kinds.count("exec") >= 3, kinds        # recon + deliverable probe + claims probe
  assert kinds.count("write_file") == 2, kinds  # report + claims
  assert kinds.count("read_file") >= 2, kinds   # model read + claims read
  assert kinds.count("http") >= 5, kinds        # initialize, initialized, 3 list pages, call
  assert result.write_chunks and all(c <= 10_000_000 for c in result.write_chunks)
  assert result.max_inflight >= 2, f"concurrent requests not observed: {result.max_inflight}"
  assert result.usages and all(u["model"] == "gemini-4-hydrogen" for u in result.usages)
  assert any("recon:" in line for line in result.logs)

  # Files really landed in the mock task container
  assert result.files["app/output/report.md"].decode() == report
  assert json.loads(result.files["app/.harness_claims.json"]) == json.loads(claims)

  # MCP catalog: 80 tools paginated in 3 pages, only top 24 exposed; tool call ran
  list_calls = [c for c in result.mcp_calls if c["message"].get("method") == "tools/list"]
  call_calls = [c for c in result.mcp_calls if c["message"].get("method") == "tools/call"]
  assert len(list_calls) == 3, len(list_calls)
  assert len(call_calls) == 1 and call_calls[0]["message"]["params"]["name"] == "search_documents"
  work_reqs = [r for r in result.model_requests if r["stage"] == "WORK"]
  assert len(work_reqs) == 4, len(work_reqs)
  tool_names = work_reqs[0]["tools"]
  assert "bash" in tool_names and "write_file" in tool_names
  assert "mcp__apps__search_documents" in tool_names, tool_names
  assert len(tool_names) == 3 + harness.MCP_DIRECT_TOOLS, len(tool_names)
  relevant = (
      "search_documents", "read_document", "list_spreadsheets",
      "read_spreadsheet", "list_emails", "read_email", "get_cad_sheets",
      "send_email",
  )
  for name in relevant:
    assert f"mcp__apps__{name}" in tool_names, name
  noise = [n for n in tool_names if "ledger_entry" in n]
  assert len(noise) == harness.MCP_DIRECT_TOOLS - len(relevant), len(noise)
  assert work_reqs[0]["temperature"] is None  # never sent (Claude 400 rule)
  assert any("MOCK_RESULT:search_documents" in json.dumps(r["messages"]) for r in work_reqs)
  verify_reqs = [r for r in result.model_requests if r["stage"] == "VERIFY"]
  assert len(verify_reqs) == 1
  assert "read_file" in verify_reqs[0]["tools"] and "write_file" not in verify_reqs[0]["tools"]
  assert any("claim:pressure equivalence" in line for line in result.logs)


def test_eval_flow_zip_self_repair() -> None:
  instruction = (
      "Prepare the structural check package for the roof framing review.\n\n"
      "Deliverable: output/submission.zip  (containing report.md and calc.py)\n"
  )
  scenario = {
      "work_turns": [
          {"tool_calls": [{"name": "bash", "arguments": {"command": "pwd; ls -la"}}]},
          {"text": "Draft summary: the roof framing check package is ready."},
          {"tool_calls": [
              {"name": "write_file", "arguments": {
                  "path": "work/report.md",
                  "content": "# Roof framing check\n\nShear demand 12.5 kN/m <= capacity 18.2 kN/m. OK.\n",
              }},
              {"name": "write_file", "arguments": {
                  "path": "work/calc.py",
                  "content": "demand = 12.5\ncapacity = 18.2\nprint('utilisation', demand / capacity)\n",
              }},
          ]},
          {"tool_calls": [{"name": "bash", "arguments": {"command":
              "mkdir -p output && python3 -c \"import zipfile; z=zipfile.ZipFile('output/submission.zip','w'); "
              "z.write('work/report.md','report.md'); z.write('work/calc.py','calc.py'); z.close()\" "
              "&& python3 -m zipfile -l output/submission.zip"}}]},
          {"text": "Updated summary: wrote output/submission.zip with report.md and calc.py; archive listing verified."},
      ],
      "verify_turns": [
          {"text": "1. Deliverable output/submission.zip is missing; create the zip archive at that exact path."},
          {"text": "PASS"},
      ],
  }

  async def go() -> EvalResult:
    return await run_eval(instruction, scenario=scenario, mcp=False, agent_timeout=120.0)

  result = asyncio.run(asyncio.wait_for(go(), 60))
  assert result.done, f"error={result.error!r} stderr={result.serve_stderr[-2000:]}"
  assert result.error is None
  final = result.final_message or ""
  assert "Updated summary: wrote output/submission.zip" in final
  assert "All deterministic verification gates passed." in final
  assert "Unresolved verification items" not in final

  # self-repair really happened: a failed gate, a gap message, then PASS
  assert any("repair round 1" in line for line in result.logs), result.logs
  assert any("verify round 1" in line and "0/" in line for line in result.logs)
  assert any("verify round 2" in line for line in result.logs)
  verify_reqs = [r for r in result.model_requests if r["stage"] == "VERIFY"]
  assert len(verify_reqs) == 2
  work_reqs = [r for r in result.model_requests if r["stage"] == "WORK"]
  assert len(work_reqs) == 5, len(work_reqs)
  # repair prompt reached the worker conversation
  repair_msg = json.dumps(work_reqs[2]["messages"])
  assert "harness verification gate" in repair_msg and "output/submission.zip" in repair_msg

  # The zip exists, validates, and holds the two expected members
  zip_bytes = result.files.get("app/output/submission.zip")
  assert zip_bytes, sorted(result.files)
  ok, detail = va.validate_zip_bytes(zip_bytes)
  assert ok, detail
  with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
    assert sorted(zf.namelist()) == ["calc.py", "report.md"]


def test_eval_cancel_during_model_call() -> None:
  instruction = "Deliverable: submission/model.ifc (IFC4 site model)\n"
  scenario = {"work_turns": [], "verify_turns": [], "hang_model": True}

  async def go() -> EvalResult:
    return await run_eval(
        instruction,
        scenario=scenario,
        mcp=False,
        agent_timeout=6.0,
        cancel_after=1.5,
    )

  started = time.monotonic()
  result = asyncio.run(asyncio.wait_for(go(), 30))
  wall = time.monotonic() - started
  assert result.done, f"error={result.error!r} stderr={result.serve_stderr[-2000:]}"
  assert result.error is None
  assert result.cancel_sent_at is not None
  assert result.cancel_to_done is not None and result.cancel_to_done < 10.0, result.cancel_to_done
  assert result.cancel_to_done < 2.0, result.cancel_to_done
  assert wall < 8.0, wall
  final = result.final_message or ""
  assert "submission/model.ifc" in final or "stopped" in final.lower()
  assert any(r["stage"] == "WORK" for r in result.model_requests)


def test_eval_cancel_during_exec() -> None:
  instruction = "Deliverable: output/report.md (short memo)\n"
  scenario = {
      "work_turns": [
          {"tool_calls": [{"name": "bash", "arguments": {"command": "sleep 30"}}]},
      ],
      "verify_turns": [],
  }

  async def go() -> EvalResult:
    return await run_eval(
        instruction,
        scenario=scenario,
        mcp=False,
        agent_timeout=6.0,
        cancel_after=1.5,
        latency=0.05,
    )

  started = time.monotonic()
  result = asyncio.run(asyncio.wait_for(go(), 30))
  wall = time.monotonic() - started
  assert result.done, f"error={result.error!r} stderr={result.serve_stderr[-2000:]}"
  assert result.error is None
  assert result.cancel_sent_at is not None
  assert result.cancel_to_done is not None and result.cancel_to_done < 10.0, result.cancel_to_done
  assert result.cancel_to_done < 2.0, result.cancel_to_done
  assert wall < 8.0, wall
  assert any("sleep 30" in str(r.get("command")) for r in result.requests)
  assert "output/report.md" in (result.final_message or "")


# ---------------------------------------------------------------------------
# Standalone runner (also works under pytest)
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
  only = set(argv or [])
  tests = [
      (name, obj)
      for name, obj in sorted(globals().items())
      if name.startswith("test_") and callable(obj)
      and (not only or name in only)
  ]
  failed = 0
  started = time.monotonic()
  for name, fn in tests:
    t0 = time.monotonic()
    try:
      fn()
    except Exception as exc:  # noqa: BLE001
      failed += 1
      import traceback

      print(f"FAIL {name} ({time.monotonic() - t0:.1f}s)")
      traceback.print_exc()
    else:
      print(f"PASS {name} ({time.monotonic() - t0:.1f}s)")
  print(f"\n{len(tests) - failed}/{len(tests)} passed in {time.monotonic() - started:.1f}s")
  return 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
