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

"""Deliverable extraction and format validation.

Two layers:

1. Pure local validators (`validate_zip_bytes`, `validate_ifc_bytes`,
   `validate_ooxml_bytes`, ...) that inspect bytes already fetched from the
   task container. Easy to unit test without a container.
2. Checklist extraction from the task instruction (`extract_checklist`) and
   the shell probes the harness runs through `Session.exec` to check
   deliverable paths, sizes and schemas inside the task container.
"""

from __future__ import annotations

import dataclasses
import io
import json
import re
import shlex
import zipfile
from typing import Any

# Paths that often hold deliverables in PLE tasks.
_OUTPUT_HINTS = ("/output/", "submission", "/app/output", "/filesystem/",
                 "deliverable", "/out/", "/results/", "/work/output")

_EXT_KINDS: dict[str, str] = {
    ".zip": "zip",
    ".ifc": "ifc",
    ".docx": "docx",
    ".xlsx": "xlsx",
    ".pptx": "pptx",
    ".pdf": "pdf",
    ".md": "text",
    ".txt": "text",
    ".csv": "text",
    ".tsv": "text",
    ".json": "text",
    ".yaml": "text",
    ".yml": "text",
    ".xml": "text",
    ".html": "text",
    ".py": "text",
    ".r": "text",
    ".sql": "text",
    ".ini": "text",
    ".toml": "text",
}

_CONTAINER_ROOTS = ("app", "filesystem", "files", "opt", "mnt", "data",
                    "tmp", "workspace", "home", "srv")

_DELIVERABLE_WORDS = re.compile(
    r"(deliverable|deliver|submit|submission|output|save|write|place|put|"
    r"store|produce|create|generate|upload|export|return|drop|"
    r"제출|저장|산출|작성|생성|출력|내보내)",
    re.I,
)

_DIR_WORD = re.compile(r"(folder|directory|디렉터리|폴더)", re.I)


@dataclasses.dataclass(frozen=True)
class Deliverable:
  """One deliverable item extracted from the task instruction."""

  path: str  # absolute path inside the task container (dirs end with "/")
  kind: str  # zip | ifc | docx | xlsx | pptx | pdf | text | dir | any
  source: str = "explicit"  # explicit | inferred
  note: str = ""

  def to_dict(self) -> dict[str, str]:
    return {
        "path": self.path,
        "kind": self.kind,
        "source": self.source,
        "note": self.note,
    }


def classify_path(path: str) -> str:
  """Returns the deliverable kind for a task-container path."""
  p = path.strip()
  if p.endswith("/"):
    return "dir"
  lower = p.lower()
  for ext, kind in _EXT_KINDS.items():
    if lower.endswith(ext):
      return kind
  return "any"


def _norm_join(workdir: str, rel: str) -> str:
  base = (workdir or "/app").rstrip("/")
  rel = rel.strip()
  if rel.startswith("/"):
    return _clean(rel)
  return _clean(f"{base}/{rel}")


def _clean(path: str) -> str:
  # collapse ".", "..", and duplicate slashes without resolving symlinks
  trailing = path.endswith("/")
  parts: list[str] = []
  for part in path.split("/"):
    if part in ("", "."):
      continue
    if part == "..":
      if parts:
        parts.pop()
      continue
    parts.append(part)
  out = "/" + "/".join(parts)
  return out + "/" if trailing and out != "/" else out


def _is_deliverable_context(instruction: str, start: int, end: int) -> bool:
  """Whether the text around a path marks it as a deliverable."""
  line_start = instruction.rfind("\n", 0, start) + 1
  line_end = instruction.find("\n", end)
  if line_end < 0:
    line_end = len(instruction)
  line = instruction[line_start:line_end]
  if _DELIVERABLE_WORDS.search(line):
    return True
  window = instruction[max(0, start - 140):min(len(instruction), end + 60)]
  return bool(_DELIVERABLE_WORDS.search(window))


def _kind_note(kind: str) -> str:
  return {
      "zip": "valid zip archive, expected internal files present",
      "ifc": "ISO-10303-21 STEP file, IFC4 schema, re-open and count entities",
      "docx": "OOXML document (word/document.xml)",
      "xlsx": "OOXML workbook with formulas recalculated",
      "pptx": "OOXML presentation",
      "pdf": "PDF starting with %PDF-",
      "text": "non-empty UTF-8 text file",
      "dir": "directory containing the requested deliverable files",
      "any": "non-empty file",
  }.get(kind, "non-empty file")


def extract_checklist(instruction: str, workdir: str = "/app") -> list[Deliverable]:
  """Extracts the deliverable paths and formats from the task instruction.

  Looks for absolute container paths (under `/app`, `/filesystem`, ... or the
  workdir), relative paths in a deliverable context (e.g. a line starting
  with "Deliverable:"), and filters to those near deliverable wording or
  under an output folder. When nothing is found, returns inferred defaults
  (`<workdir>/output/`) marked `source="inferred"`.
  """
  text = instruction or ""
  found: dict[str, Deliverable] = {}

  def add(path: str, source: str = "explicit", note: str = "") -> None:
    path = _clean(path)
    if not path.endswith("/"):
      path = path.rstrip(".,;:")
    if path in ("/", "/app", "/filesystem", "/tmp", workdir.rstrip("/")):
      return
    if path in found:
      return
    kind = classify_path(path)
    found[path] = Deliverable(path, kind, source, note or _kind_note(kind))

  # 1) Absolute paths rooted at the workdir or a container root.
  prefixes = []
  if workdir and workdir.startswith("/"):
    prefixes.append(re.escape(workdir.rstrip("/")))
  prefixes += [rf"/{re.escape(root)}" for root in _CONTAINER_ROOTS]
  abs_re = re.compile(
      r"(?<![\w./-])(" + "|".join(prefixes) + r")"
      r"((?:/[A-Za-z0-9_.\-+]+)*/?)"
  )
  for m in abs_re.finditer(text):
    path = m.group(1) + m.group(2)
    end = m.end()
    if not m.group(2):
      continue  # bare root such as /app
    trailing = path.endswith("/")
    # A bare directory such as /app/files/ is only a deliverable when the
    # line talks about delivering into it.
    if trailing and not _is_deliverable_context(text, m.start(), end):
      continue
    if not _is_deliverable_context(text, m.start(), end):
      # Paths under an output/submission folder are deliverables anyway.
      if not any(h in path.lower() for h in _OUTPUT_HINTS):
        continue
    add(path)

  # 2) Relative paths on a deliverable line, e.g. "Deliverable: output/foo.zip"
  rel_file_re = re.compile(
      r"(?<![\w/.-])((?:[A-Za-z0-9_.\-+]+/)*[A-Za-z0-9_.\-+]+"
      r"\.(?:zip|ifc|docx|xlsx|pptx|pdf|md|txt|csv|json|ya?ml|py|html|xml))",
      re.I,
  )
  rel_dir_re = re.compile(
      r"(?<![\w/.-])((?:[A-Za-z0-9_.\-+]+/)+)(?![\w/])"
  )
  for line in text.splitlines():
    if not _DELIVERABLE_WORDS.search(line):
      continue
    # Parenthetical remarks often name example contents (a zip's inner files),
    # not deliverables themselves.
    masked = re.sub(r"\([^)]*\)", " ", line)
    for m in rel_file_re.finditer(masked):
      rel = m.group(1)
      if rel.startswith("/"):
        continue
      add(_norm_join(workdir, rel))
    if _DIR_WORD.search(masked):
      for m in rel_dir_re.finditer(masked):
        rel = m.group(1)
        if rel.startswith("/") or "://" in line:
          continue
        add(_norm_join(workdir, rel.rstrip("/")) + "/")

  items = list(found.values())
  if items:
    return items
  return [
      Deliverable(
          _norm_join(workdir, "output") + "/",
          "dir",
          "inferred",
          "no explicit deliverable path found in the instruction; check the"
          " workdir output folder",
      )
  ]


# ---------------------------------------------------------------------------
# Local byte validators
# ---------------------------------------------------------------------------


def _zip_summary(data: bytes) -> tuple[bool, str, list[str]]:
  try:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
      bad = zf.testzip()
      names = zf.namelist()
  except (zipfile.BadZipFile, OSError, ValueError) as exc:
    return False, f"not a valid zip archive: {exc}", []
  if bad is not None:
    return False, f"corrupt archive member: {bad}", names
  if not names:
    return False, "zip archive is empty", names
  return True, f"{len(names)} entries", names


def validate_zip_bytes(data: bytes) -> tuple[bool, str]:
  """Checks a zip archive: readable, not corrupt, non-empty."""
  ok, detail, names = _zip_summary(data)
  if ok:
    shown = ", ".join(names[:8]) + (" ..." if len(names) > 8 else "")
    return True, f"{detail}: {shown}"
  return False, detail


def validate_ifc_bytes(data: bytes) -> tuple[bool, str]:
  """Checks an IFC STEP file: ISO-10303-21 header, IFC4 schema, entities."""
  if not data:
    return False, "empty IFC file"
  head = data[:16384].decode("latin-1", "replace")
  tail = data[-4096:].decode("latin-1", "replace")
  if "ISO-10303-21;" not in head:
    return False, "missing ISO-10303-21 STEP header"
  if "END-ISO-10303-21;" not in tail and "END-ISO-10303-21;" not in data.decode(
      "latin-1", "replace"
  ):
    return False, "missing END-ISO-10303-21 trailer"
  schema_match = re.search(r"FILE_SCHEMA\s*\(\s*\(\s*'([^']+)'", head)
  schema = schema_match.group(1).upper() if schema_match else ""
  if not schema.startswith("IFC4"):
    return False, f"schema is {schema or 'missing'}, expected IFC4 (IFC4 / IFC4X3)"
  entity_count = len(
      re.findall(rb"#\d+\s*=\s*IFC[A-Z0-9_]+\s*\(", data)
  )
  if entity_count < 1:
    return False, "no IFC entity instances found"
  return True, f"schema {schema}, {entity_count} entities"


def validate_ooxml_bytes(data: bytes, subtype: str) -> tuple[bool, str]:
  """Checks a .docx/.xlsx/.pptx OOXML package and its main part."""
  ok, detail, names = _zip_summary(data)
  if not ok:
    return False, detail
  name_set = set(names)
  if "[Content_Types].xml" not in name_set:
    return False, "missing [Content_Types].xml (not an Office Open XML file)"
  required = {
      "docx": "word/document.xml",
      "xlsx": "xl/workbook.xml",
      "pptx": "ppt/presentation.xml",
  }.get(subtype)
  if required and required not in name_set:
    return False, f"missing {required}"
  return True, f"OOXML {subtype}: {detail}"


def validate_pdf_bytes(data: bytes) -> tuple[bool, str]:
  if not data.startswith(b"%PDF-"):
    return False, "missing %PDF- header"
  if b"%%EOF" not in data[-2048:]:
    return False, "missing %%EOF trailer"
  return True, "PDF header and trailer present"


def validate_text_bytes(data: bytes) -> tuple[bool, str]:
  if not data.strip():
    return False, "empty text file"
  try:
    data.decode("utf-8")
  except UnicodeDecodeError:
    return False, "not valid UTF-8 text"
  return True, f"{len(data)} bytes of UTF-8 text"


def validate_deliverable_bytes(kind: str, data: bytes) -> tuple[bool, str]:
  """Dispatches to the validator for `kind` (see `classify_path`)."""
  if not data:
    return False, "empty file"
  if kind == "zip":
    return validate_zip_bytes(data)
  if kind == "ifc":
    return validate_ifc_bytes(data)
  if kind in ("docx", "xlsx", "pptx"):
    return validate_ooxml_bytes(data, kind)
  if kind == "pdf":
    return validate_pdf_bytes(data)
  if kind == "text":
    return validate_text_bytes(data)
  return True, f"{len(data)} bytes"


# ---------------------------------------------------------------------------
# Shell probes executed inside the task container via Session.exec
# ---------------------------------------------------------------------------


def file_probe_command(deliverable: Deliverable) -> str:
  """Returns the shell command that inspects one deliverable in the container."""
  q = shlex.quote(deliverable.path)
  kind = deliverable.kind
  if kind == "dir":
    return (
        f"if [ ! -d {q} ]; then echo __NO_DIR__; "
        f"elif [ -z \"$(find {q} -type f -print -quit 2>/dev/null)\" ]; then "
        f"echo __EMPTY_DIR__; else "
        f"find {q} -type f -printf '%s %p\\n' 2>/dev/null | head -100; fi"
    )
  size_probe = (
      f"if [ ! -f {q} ]; then echo __NO_FILE__; "
      f"else wc -c < {q}; fi"
  )
  if kind == "any":
    return size_probe
  if kind == "text":
    return (
        f"if [ ! -f {q} ]; then echo __NO_FILE__; else "
        f"wc -c < {q}; python3 -c \"import sys; d=open(sys.argv[1],'rb').read();"
        f" d.decode('utf-8')\" {q} >/dev/null 2>&1 && echo __TEXT_OK__"
        f" || echo __BAD_TEXT__; fi"
    )
  if kind == "pdf":
    return (
        f"if [ ! -f {q} ]; then echo __NO_FILE__; else wc -c < {q}; "
        f"head -c 5 {q}; echo; tail -c 2048 {q} | grep -q '%%EOF' && echo"
        f" __PDF_OK__ || echo __PDF_BAD__; fi"
    )
  # zip / ifc / ooxml need a structural probe with python3 when available.
  probe_kind = "ooxml" if kind in ("docx", "xlsx", "pptx") else kind
  python_script = {
      "zip": (
          "import sys, json, zipfile\n"
          "p=sys.argv[1]\n"
          "try:\n"
          "    z=zipfile.ZipFile(p); bad=z.testzip(); names=z.namelist()\n"
          "    print(json.dumps({'ok': bad is None and len(names)>0,"
          " 'count': len(names), 'bad': bad, 'files': names[:20],"
          " 'error': ''}))\n"
          "except Exception as e:\n"
          "    print(json.dumps({'ok': False, 'error':"
          " f'{type(e).__name__}: {e}'}))\n"
      ),
      "ifc": (
          "import sys, json, re\n"
          "p=sys.argv[1]\n"
          "try:\n"
          "    d=open(p,'rb').read()\n"
          "    head=d[:16384].decode('latin-1','replace')\n"
          "    tail=d[-4096:].decode('latin-1','replace')\n"
          "    m=re.search(r\"FILE_SCHEMA\\s*\\(\\s*\\(\\s*'([^']+)'\", head)\n"
          "    schema=(m.group(1).upper() if m else '')\n"
          "    ents=len(re.findall(rb'#\\d+\\s*=\\s*IFC[A-Z0-9_]+\\s*\\(', d))\n"
          "    ok=('ISO-10303-21;' in head and 'END-ISO-10303-21;' in tail"
          " and schema.startswith('IFC4') and ents>0)\n"
          "    print(json.dumps({'ok': ok, 'schema': schema,"
          " 'entities': ents, 'error': ''}))\n"
          "except Exception as e:\n"
          "    print(json.dumps({'ok': False, 'error':"
          " f'{type(e).__name__}: {e}'}))\n"
      ),
      "ooxml": (
          "import sys, json, zipfile\n"
          "p=sys.argv[1]; sub=sys.argv[2]\n"
          "need={'docx':'word/document.xml','xlsx':'xl/workbook.xml',"
          " 'pptx':'ppt/presentation.xml'}[sub]\n"
          "try:\n"
          "    z=zipfile.ZipFile(p); bad=z.testzip(); names=set(z.namelist())\n"
          "    ok=(bad is None and '[Content_Types].xml' in names"
          " and need in names)\n"
          "    print(json.dumps({'ok': ok, 'count': len(names),"
          " 'error': '' if ok else 'missing OOXML parts'}))\n"
          "except Exception as e:\n"
          "    print(json.dumps({'ok': False, 'error':"
          " f'{type(e).__name__}: {e}'}))\n"
      ),
  }.get(probe_kind)
  if python_script is None:
    return size_probe
  argv_extra = f" {shlex.quote(deliverable.path)}"
  if kind in ("docx", "xlsx", "pptx"):
    argv_extra += f" {shlex.quote(kind)}"
  heredoc = python_script.strip("\n") + "\n"
  return (
      f"if [ ! -f {q} ]; then echo __NO_FILE__; else wc -c < {q}; "
      f"if command -v python3 >/dev/null 2>&1; then "
      f"python3 -{argv_extra} <<'__PLE_PROBE__'\n{heredoc}__PLE_PROBE__\n"
      f"else echo __NO_PYTHON__; fi; fi"
  )


def parse_probe_output(
    deliverable: Deliverable, output: str
) -> tuple[bool, str]:
  """Interprets the output of `file_probe_command` into (passed, detail)."""
  text = (output or "").strip()
  kind = deliverable.kind
  if "__NO_FILE__" in text:
    return False, "file does not exist"
  if "__NO_DIR__" in text:
    return False, "directory does not exist"
  if "__EMPTY_DIR__" in text:
    return False, "directory contains no files"
  if kind == "dir":
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
      return False, "directory listing is empty"
    names = [ln.split(" ", 1)[1] if " " in ln else ln for ln in lines]
    shown = ", ".join(names[:5]) + (" ..." if len(names) > 5 else "")
    return True, f"{len(lines)} file(s): {shown}"

  # first line is the byte size printed by `wc -c`
  size = None
  rest_lines: list[str] = []
  for ln in text.splitlines():
    if size is None and ln.strip().isdigit():
      size = int(ln.strip())
    elif ln.strip():
      rest_lines.append(ln)
  if size is None:
    return False, f"unexpected probe output: {text[:200]}"
  if size == 0:
    return False, "file is empty (0 bytes)"

  if kind == "text":
    if "__BAD_TEXT__" in text:
      return False, "not valid UTF-8 text"
    return True, f"{size} bytes of UTF-8 text"

  if kind == "pdf":
    if "__PDF_BAD__" in text:
      return False, "missing %%EOF trailer"
    return True, f"{size} bytes PDF"

  if kind == "any":
    return True, f"{size} bytes"

  if "__NO_PYTHON__" in text:
    # python3 is unavailable in the task container; fall back to size check
    return True, f"{size} bytes (existence only: python3 unavailable)"

  # find the JSON object printed by the python probe
  payload: dict[str, Any] | None = None
  for ln in reversed(text.splitlines()):
    ln = ln.strip()
    if ln.startswith("{") and ln.endswith("}"):
      try:
        payload = json.loads(ln)
        break
      except ValueError:
        continue
  if payload is None:
    return False, f"probe produced no JSON result: {text[-200:]}"
  if not payload.get("ok"):
    return False, str(payload.get("error") or "format check failed")

  if kind == "zip":
    files = payload.get("files") or []
    shown = ", ".join(files[:8]) + (" ..." if payload.get("count", 0) > 8 else "")
    return True, f"zip ok: {payload.get('count', len(files))} entries: {shown}"
  if kind == "ifc":
    return True, (
        f"IFC ok: schema {payload.get('schema')},"
        f" {payload.get('entities')} entities"
    )
  if kind in ("docx", "xlsx", "pptx"):
    return True, f"OOXML {kind} ok: {payload.get('count', 0)} entries"
  return True, "ok"
