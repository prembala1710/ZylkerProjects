"""The API reference as data: a catalogue of every endpoint and an OpenAPI 3 document.

The facts that can be wrong - which endpoints exist, their method, path and minimum role - come from the live route
table, so they can never drift from the code. The prose (what an endpoint does, its parameters) comes from the tables
in ``docs/API.md``, which a test already forces to cover every route. If that file is not available (an installed
package without the repository next to it) the catalogue still lists every endpoint, just without descriptions.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

DOC_PATH = Path(__file__).resolve().parents[2] / "docs" / "API.md"

BODY_METHODS = ("POST", "PATCH", "PUT")
OTHER_GROUP = "Other"

_ROW_SPLIT = re.compile(r"(?<!\\)\|")
_ENDPOINT = re.compile(r"^(GET|POST|PATCH|PUT|DELETE) (/api/\S+)$")
_ENDPOINT_IN_HEADING = re.compile(r"`(GET|POST|PATCH|PUT|DELETE) (/api/[^`\s]+)`")
_CODE_SPAN = re.compile(r"`([^`]+)`")
_PATH_PARAM = re.compile(r"\{(\w+)\}")
_FIELD = re.compile(r"""^\s*"?([A-Za-z_][A-Za-z0-9_]*)"?\s*(\?)?""")


# ------------------------------------------------------------------------------ reading docs/API.md


def _cells(line):
    parts = _ROW_SPLIT.split(line.strip())
    return [p.strip().replace("\\|", "|") for p in parts[1:-1]] if len(parts) >= 3 else []


def parse_doc(text):
    """Turn the markdown into ``{intro, errors, entries, groups}``.

    ``entries`` maps ``"GET /api/x"`` to ``{group, role, notes, details}``; ``details`` are the ``###`` sections
    that belong to the endpoint (named after it, or mentioned in its notes as ``*Section title*``)."""
    intro, errors, entries, groups = [], [], {}, []
    group, section = None, None  # section: {"title", "endpoint", "lines"}
    sections = []  # (group, section)
    para = []

    def flush_para():
        if para:
            intro.append(" ".join(para))
            para.clear()

    def close_section():
        nonlocal section
        if section is not None:
            sections.append((group, section))
            section = None

    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("## "):
            flush_para()
            close_section()
            group = line[3:].strip()
            groups.append(group)
            continue
        if line.startswith("### "):
            close_section()
            heading = line[4:].strip()
            m = _ENDPOINT_IN_HEADING.search(heading)
            section = {"title": _CODE_SPAN.sub(r"\1", heading), "endpoint": "%s %s" % m.groups() if m else None, "lines": []}
            continue
        if group is None:  # the introduction before the first section
            if line.startswith("# "):
                continue
            if line.startswith("|"):
                cells = _cells(line)
                if len(cells) == 2 and re.match(r"^\d{3}( / \d{3})?$", cells[0]):
                    errors.append({"status": cells[0], "meaning": cells[1]})
                continue
            if line.strip():
                para.append(line.strip())
            else:
                flush_para()
            continue
        if section is not None:
            section["lines"].append(line)
        if line.startswith("|"):
            cells = _cells(line)
            if len(cells) >= 3:
                m = _ENDPOINT.match(cells[0].strip("`"))
                if m:
                    entries["%s %s" % m.groups()] = {"group": group, "role": cells[1], "notes": " | ".join(cells[2:]).strip(), "details": []}
    flush_para()
    close_section()

    for _, sec in sections:
        body = "\n".join(sec["lines"]).strip()
        body = "\n".join(row for row in body.splitlines() if not row.startswith("|---") and not row.startswith("| Endpoint"))
        if not body:
            continue
        detail = {"title": sec["title"], "text": body}
        if sec["endpoint"] in entries:
            entries[sec["endpoint"]]["details"].append(detail)
        elif sec["endpoint"] is None:
            for entry in entries.values():  # e.g. POST /api/projects/{key}/tasks says "See *Task fields*", which lives under Tasks
                if "*%s*" % sec["title"] in entry["notes"]:
                    entry["details"].append(detail)
    return {"intro": intro, "errors": errors, "entries": entries, "groups": groups}


def _spans(*texts):
    for text in texts:
        yield from _CODE_SPAN.findall(text)


def query_params(notes, details):
    """Names written as ``?name=...`` / ``name=...`` inside backticks. ``required`` when the notes say "Requires ?name"."""
    found = {}
    for span in _spans(notes, *[d["text"] for d in details]):
        for name in re.findall(r"(?:^|[?&])([a-z][a-z_]{0,30})=", span):
            found.setdefault(name, {"name": name, "required": False})
    for name, item in found.items():
        if re.search(r"[Rr]equires\s+`\?%s=" % re.escape(name), notes):
            item["required"] = True
    return list(found.values())


def _split_top_level(text):
    depth, current, out = 0, "", []
    for ch in text:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(current)
            current = ""
        else:
            current += ch
    if current.strip():
        out.append(current)
    return out


def _placeholder(name):
    if name.endswith("hours") or name.endswith("_id") or name in ("id", "limit", "offset"):
        return 1
    return ""


def body_hint(method, notes):
    """What a request body looks like, read from the first ``{...}`` in the notes. ``None`` if the notes show none.

    Returns ``{"fields": [{"name", "required"}], "example": {...}}``. A literal JSON example is used as it is; a
    shorthand like ``{name, due_date?}`` lists its fields, and the example fills in only the required ones."""
    if method not in BODY_METHODS:
        return None
    candidates = [s for s in _spans(notes) if s.startswith("{") and s.endswith("}")]
    if not candidates:
        return None
    literal = []
    for span in candidates:
        try:
            value = json.loads(span)
        except ValueError:
            continue
        if isinstance(value, dict):
            literal.append(value)
    if literal:
        names = []
        for value in literal:
            names += [k for k in value if k not in names]
        if not names:
            return None
        return {"fields": [{"name": n, "required": len(literal) == 1} for n in names], "example": literal[0]}
    fields = []
    for item in _split_top_level(candidates[0][1:-1]):
        m = _FIELD.match(item)
        if m and m.group(1) not in [f["name"] for f in fields]:
            fields.append({"name": m.group(1), "required": not m.group(2)})
    if not fields:
        return None
    return {"fields": fields, "example": {f["name"]: _placeholder(f["name"]) for f in fields if f["required"]}}


def _summary(notes):
    """One line for list views: the first sentence of the notes, without a leading schema / parameter list."""
    rest = notes.strip()
    if rest.startswith("`"):
        while True:  # notes like "`{name, due_date}`. Key: 2-10 chars" or "`?from=` `?to=` (max 367 days). Daily totals"
            m = re.match(r"\s*(`[^`]+`|\([^)]*\))[\s;,.:\-]*", rest)
            if not m:
                break
            rest = rest[m.end():]
    if not rest or re.match(r"(or|and)\s", rest):
        return ""
    first = re.split(r"(?<=[.!?])\s", rest, maxsplit=1)[0].strip().rstrip(".")
    first = first[:1].upper() + first[1:]
    return first if len(first) <= 160 else first[:157].rstrip() + "..."


# ------------------------------------------------------------------------------ the catalogue

_cache = {}


def load_doc():
    """``(text, mtime)`` of docs/API.md, or ``(None, None)`` when it is not there."""
    try:
        return DOC_PATH.read_text(encoding="utf-8"), DOC_PATH.stat().st_mtime_ns
    except OSError:
        return None, None


def catalogue(routes, version, doc=None):
    """Everything the API reference page and the OpenAPI export need. ``doc`` overrides the file (tests)."""
    if doc is None:
        text, stamp = load_doc()
        key = (stamp, len(routes), version)
        if key not in _cache:
            _cache.clear()
            _cache[key] = _build(routes, version, text)
        return _cache[key]
    return _build(routes, version, doc)


def _build(routes, version, text):
    parsed = parse_doc(text) if text else {"intro": [], "errors": [], "entries": {}, "groups": []}
    entries = parsed["entries"]
    order = {eid: i for i, eid in enumerate(entries)}
    by_group = {name: [] for name in parsed["groups"]}
    for r in routes:
        eid = "%s %s" % (r.method, r.pattern)
        entry = entries.get(eid, {"group": OTHER_GROUP, "notes": "", "details": []})
        notes, details = entry["notes"], entry["details"]
        csv_body = r.method in BODY_METHODS and "text/csv" in notes
        body = body_hint(r.method, notes)
        item = {
            "id": eid,
            "method": r.method,
            "path": r.pattern,
            "role": None if r.public else r.role,
            "public": bool(r.public),
            "summary": _summary(notes),
            "notes": notes,
            "details": details,
            "path_params": [{"name": n} for n in _PATH_PARAM.findall(r.pattern)],
            "query_params": query_params(notes, details),
            "accepts_body": r.method in BODY_METHODS,
            "content_type": "text/csv" if csv_body else "application/json",
            "body": body,
        }
        by_group.setdefault(entry["group"], []).append((order.get(eid, len(order)), item))
    groups = []
    for name, items in by_group.items():
        if items:
            groups.append({"name": name, "endpoints": [i for _, i in sorted(items, key=lambda p: p[0])]})
    return {
        "version": version,
        "base_path": "/api",
        "auth": "Authorization: Bearer <token>",
        "docs_available": bool(text),
        "intro": parsed["intro"],
        "errors": parsed["errors"],
        "endpoint_count": len(routes),
        "groups": groups,
    }


# ------------------------------------------------------------------------------ OpenAPI 3


def _operation_id(method, path):
    return re.sub(r"[^a-zA-Z0-9]+", "_", "%s %s" % (method.lower(), path[len("/api/"):])).strip("_")


def openapi(cat, server_url=""):
    """An OpenAPI 3.0.3 document describing the same endpoints. Import it into Postman, Insomnia or Swagger UI."""
    paths = {}
    for group in cat["groups"]:
        for ep in group["endpoints"]:
            params = [{"name": p["name"], "in": "path", "required": True, "schema": {"type": "string"}} for p in ep["path_params"]]
            params += [
                {"name": q["name"], "in": "query", "required": q["required"], "schema": {"type": "string"}} for q in ep["query_params"]
            ]
            op = {
                "operationId": _operation_id(ep["method"], ep["path"]),
                "tags": [group["name"]],
                "summary": ep["summary"] or ep["id"],
                "responses": {"2XX": {"description": "Success"}, "default": {"$ref": "#/components/responses/Error"}},
            }
            description = "\n\n".join([t for t in [ep["notes"]] + ["**%s**\n\n%s" % (d["title"], d["text"]) for d in ep["details"]] if t])
            if description:
                op["description"] = description
            if params:
                op["parameters"] = params
            if ep["public"]:
                op["security"] = []
            else:
                op["x-required-role"] = ep["role"]
            if ep["accepts_body"]:
                if ep["content_type"] == "text/csv":
                    content = {"text/csv": {"schema": {"type": "string"}}}
                else:
                    schema = {"type": "object"}
                    if ep["body"]:
                        schema["properties"] = {f["name"]: {} for f in ep["body"]["fields"]}
                        required = [f["name"] for f in ep["body"]["fields"] if f["required"]]
                        if required:
                            schema["required"] = required
                    content = {"application/json": {"schema": schema}}
                    if ep["body"] and ep["body"]["example"]:
                        content["application/json"]["example"] = ep["body"]["example"]
                op["requestBody"] = {"required": bool(ep["body"] and ep["body"]["example"]), "content": content}
            paths.setdefault(ep["path"], {})[ep["method"].lower()] = op
    return {
        "openapi": "3.0.3",
        "info": {
            "title": "Zylker Projects API",
            "version": cat["version"],
            "description": "\n\n".join(cat["intro"]) or "Project and task management API.",
        },
        "servers": [{"url": server_url or "/"}],
        "security": [{"bearerAuth": []}],
        "tags": [{"name": g["name"]} for g in cat["groups"]],
        "paths": paths,
        "components": {
            "securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer", "description": "A personal API token (rotate it under your profile or ask an admin)."}},
            "schemas": {
                "Error": {
                    "type": "object",
                    "properties": {
                        "error": {
                            "type": "object",
                            "properties": {"code": {"type": "string"}, "message": {"type": "string"}, "details": {"type": "object", "additionalProperties": True}},
                            "required": ["code", "message"],
                        }
                    },
                    "required": ["error"],
                }
            },
            "responses": {
                "Error": {"description": "Every error has this shape", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}}
            },
        },
    }
