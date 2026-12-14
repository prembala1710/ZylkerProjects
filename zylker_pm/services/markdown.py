"""Markdown for task descriptions and comments, turned into a block tree the browser draws.

Why a tree and not HTML: the browser builds elements from the tree (never innerHTML), so user text can never become markup.
Raw HTML in the source is just text; links must be ``http(s)``; images are shown as links; nothing here can raise on bad input,
because people type half-finished Markdown all the time and a preview must never break while they do.

What it understands: paragraphs (a single newline is a line break, as in a chat), ``#`` headings, **bold**, *italic* /
_italic_, ~~strike~~, `code`, fenced code blocks, links and bare URLs, quotes, bullet / numbered / task lists (nested), tables,
horizontal rules and backslash escapes.

What makes it more than Markdown: ``WEB-12`` becomes a reference to that task, with its real title and status, and
``@carol`` a mention of that person, but only when the task or the (active) user exists. Anything that does not resolve stays
plain text, so ``UTF-8`` is never a broken link. A task-list item records its source line, so ticking the box in the browser
can edit exactly that line of the text.
"""

from __future__ import annotations

import re

MAX_TEXT = 50_000  # characters per text
MAX_TEXTS = 50  # texts per request
MAX_TOTAL = 200_000  # characters per request
MAX_REFS = 200  # distinct task references resolved per request
MAX_DEPTH = 5  # nesting of quotes and lists
MAX_INLINE_DEPTH = 3  # emphasis inside emphasis inside a link ...
MAX_TABLE_COLUMNS = 20
MAX_TABLE_ROWS = 200

_FENCE = re.compile(r"^\s{0,3}(```+|~~~+)\s*([A-Za-z0-9_+#.-]{0,20})[^\n]*$")
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)(?:\s+#+)?\s*$")
_RULE = re.compile(r"^\s{0,3}([-*_])(?:\s*\1){2,}\s*$")
_QUOTE = re.compile(r"^\s{0,3}>\s?")
_LIST = re.compile(r"^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$")
_TASK = re.compile(r"^\[([ xX])\](?:\s+(.*))?$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$")
_CELL_SPLIT = re.compile(r"(?<!\\)\|")

# Every quantifier below is bounded, so a hostile string cannot make matching quadratic.
_INLINE = re.compile(
    r"(?P<esc>\\[\\`*_~\[\]()#+.!|>-])"
    r"|(?P<code>`(?P<codetext>[^`\n]{1,500})`)"
    r"|(?P<link>!?\[(?P<label>[^\]\n]{1,300})\]\((?P<url>[^)\s]{1,2000})\))"
    r"|(?P<bold>\*\*(?=[^\s*])(?P<boldtext>[^\n]{1,500}?)(?<=[^\s*])\*\*)"
    r"|(?P<strike>~~(?=[^\s~])(?P<striketext>[^\n]{1,500}?)(?<=[^\s~])~~)"
    r"|(?P<star>(?<![\w*])\*(?=[^\s*])(?P<startext>[^\n*]{1,500}?)(?<=[^\s*])\*(?![\w*]))"
    r"|(?P<under>(?<!\w)_(?=[^\s_])(?P<undertext>[^\n_]{1,500}?)(?<=[^\s_])_(?!\w))"
)
_PLAIN = re.compile(
    r"(?P<url>https?://[^\s<>\"'\]]{1,2000})"
    r"|(?P<mention>(?<![\w@/.])@[A-Za-z0-9][A-Za-z0-9._-]{1,31})"
    r"|(?P<ref>(?<![\w/#-])[A-Z][A-Z0-9]{1,9}-\d{1,9}(?![\w-]))"
)
_SAFE_URL = re.compile(r"^https?://[^\s<>\"']{1,2000}$")
_REF = re.compile(r"^([A-Z][A-Z0-9]{1,9})-(\d{1,9})$")


# ------------------------------------------------------------------------------ inline


def _text(s):
    return {"t": "text", "s": s}


def _safe_url(url):
    return url if _SAFE_URL.match(url) else None


def _plain(text, rich):
    """Bare URLs, mentions and task references inside text that has no other formatting."""
    nodes, pos = [], 0
    for m in _PLAIN.finditer(text):
        if m.start() > pos:
            nodes.append(_text(text[pos : m.start()]))
        if m.group("url") is not None:
            url, tail = m.group("url"), ""
            while url and url[-1] in ".,;:!?)" and (url[-1] != ")" or url.count("(") < url.count(")")):
                url, tail = url[:-1], url[-1] + tail
            if rich and _safe_url(url):
                nodes.append({"t": "a", "href": url, "c": [_text(url)]})
            else:
                nodes.append(_text(url))
            if tail:
                nodes.append(_text(tail))
        elif m.group("mention") is not None and rich:
            raw = m.group("mention")
            name = raw[1:].rstrip(".-_")
            nodes.append({"t": "mention", "username": name.lower()})
            if len(name) + 1 < len(raw):
                nodes.append(_text(raw[len(name) + 1 :]))
        elif m.group("ref") is not None and rich:
            nodes.append({"t": "ref", "key": m.group("ref")})
        else:
            nodes.append(_text(m.group(0)))
        pos = m.end()
    if pos < len(text):
        nodes.append(_text(text[pos:]))
    return nodes


def parse_inline(text, depth=0, rich=True):
    """``rich=False`` (inside a link's text) switches off links, mentions and references so anchors never nest."""
    if not text:
        return []
    nodes, pos = [], 0
    for m in _INLINE.finditer(text):
        if m.start() > pos:
            nodes += _plain(text[pos : m.start()], rich)
        pos = m.end()
        kind = m.lastgroup
        if m.group("esc"):
            nodes.append(_text(m.group("esc")[1]))
        elif m.group("code"):
            nodes.append({"t": "code", "s": m.group("codetext")})
        elif m.group("link"):
            url = _safe_url(m.group("url"))
            if url and rich and depth < MAX_INLINE_DEPTH:
                nodes.append({"t": "a", "href": url, "c": parse_inline(m.group("label"), depth + 1, False)})
            else:
                nodes.append(_text(m.group(0)))
        else:
            tag = {"bold": "b", "strike": "s", "star": "i", "under": "i"}[[g for g in ("bold", "strike", "star", "under") if m.group(g)][0]]
            inner = m.group({"b": "boldtext", "s": "striketext", "i": "startext" if m.group("star") else "undertext"}[tag])
            if depth < MAX_INLINE_DEPTH:
                nodes.append({"t": tag, "c": parse_inline(inner, depth + 1, rich)})
            else:
                nodes.append(_text(m.group(0)))
        del kind
    if pos < len(text):
        nodes += _plain(text[pos:], rich)
    return _merge_text(nodes)


# ------------------------------------------------------------------------------ blocks


def _cells(line):
    parts = _CELL_SPLIT.split(line.strip())
    if parts and parts[0] == "":
        parts = parts[1:]
    if parts and parts[-1] == "":
        parts = parts[:-1]
    return [p.strip().replace("\\|", "|") for p in parts]


def _is_table_start(lines, i):
    return i + 1 < len(lines) and "|" in lines[i][1] and bool(_TABLE_SEP.match(lines[i + 1][1])) and "-" in lines[i + 1][1] and len(_cells(lines[i][1])) >= 1


def _starts_block(lines, i, depth):
    line = lines[i][1]
    return bool(
        _FENCE.match(line) or _HEADING.match(line) or _RULE.match(line) or _QUOTE.match(line)
        or (depth < MAX_DEPTH and _LIST.match(line)) or _is_table_start(lines, i)
    )  # fmt: skip


def _paragraph(texts):
    nodes = []
    for idx, t in enumerate(texts):
        if idx:
            nodes.append({"t": "br"})
        nodes += parse_inline(t.strip())
    return {"t": "p", "c": nodes}


def _parse_list(lines, i, depth):
    first = _LIST.match(lines[i][1])
    base = len(first.group(1))
    ordered = first.group(2)[0].isdigit()
    items = []
    while i < len(lines):
        line_no, line = lines[i]
        m = _LIST.match(line)
        if not m or len(m.group(1)) < base or len(m.group(1)) >= base + 2 or m.group(2)[0].isdigit() != ordered:
            break
        content_indent = m.start(3)
        chunk = [(line_no, m.group(3))]
        j = i + 1
        while j < len(lines):
            n2, l2 = lines[j]
            if not l2.strip():
                k = j
                while k < len(lines) and not lines[k][1].strip():
                    k += 1
                if k >= len(lines) or len(lines[k][1]) - len(lines[k][1].lstrip()) < base + 2:
                    break
                chunk.append((n2, ""))
                j += 1
                continue
            indent = len(l2) - len(l2.lstrip())
            if indent < base + 2:
                break
            chunk.append((n2, l2[min(indent, content_indent) :]))
            j += 1
        task = None
        t = _TASK.match(chunk[0][1])
        if t:
            task = t.group(1) in "xX"
            chunk[0] = (chunk[0][0], t.group(2) or "")
        items.append({"blocks": _blocks(chunk, depth + 1), "task": task, "line": line_no})
        i = j
    if ordered:
        return {"t": "ol", "start": int(re.match(r"\d+", first.group(2)).group()), "items": items}, i
    return {"t": "ul", "items": items}, i


def _blocks(lines, depth):
    out, i = [], 0
    while i < len(lines):
        raw = lines[i][1]
        line = raw.rstrip()
        if not line.strip():
            i += 1
            continue
        m = _FENCE.match(line)
        if m:
            fence, lang, body = m.group(1), m.group(2), []
            i += 1
            while i < len(lines) and not lines[i][1].strip().startswith(fence[0] * len(fence)):
                body.append(lines[i][1])
                i += 1
            if i >= len(lines):  # never closed: it runs to the end, minus the blank lines the text happened to end with
                while body and not body[-1].strip():
                    body.pop()
            i += 1  # the closing fence
            out.append({"t": "code", "lang": lang, "text": "\n".join(body)})
            continue
        m = _HEADING.match(line)
        if m:
            out.append({"t": "h", "level": len(m.group(1)), "c": parse_inline(m.group(2))})
            i += 1
            continue
        if _RULE.match(line):
            out.append({"t": "hr"})
            i += 1
            continue
        if _QUOTE.match(line):
            inner = []
            while i < len(lines) and _QUOTE.match(lines[i][1]):
                inner.append((lines[i][0], _QUOTE.sub("", lines[i][1], count=1)))
                i += 1
            out.append({"t": "quote", "blocks": _blocks(inner, depth + 1)} if depth < MAX_DEPTH else _paragraph([t for _, t in inner]))
            continue
        if _is_table_start(lines, i):
            head = _cells(line)[:MAX_TABLE_COLUMNS]
            align = []
            for c in _cells(lines[i + 1][1])[: len(head)]:
                align.append("center" if c.startswith(":") and c.endswith(":") else "right" if c.endswith(":") else "left" if c.startswith(":") else None)
            align += [None] * (len(head) - len(align))
            i += 2
            rows = []
            while i < len(lines) and lines[i][1].strip() and "|" in lines[i][1] and len(rows) < MAX_TABLE_ROWS:
                cells = _cells(lines[i][1])[: len(head)]
                cells += [""] * (len(head) - len(cells))
                rows.append([parse_inline(c) for c in cells])
                i += 1
            out.append({"t": "table", "align": align, "head": [parse_inline(c) for c in head], "rows": rows})
            continue
        if depth < MAX_DEPTH and _LIST.match(line):
            block, i = _parse_list(lines, i, depth)
            out.append(block)
            continue
        para = [raw]
        i += 1
        while i < len(lines) and lines[i][1].strip() and not _starts_block(lines, i, depth):
            para.append(lines[i][1])
            i += 1
        out.append(_paragraph(para))
    return out


# ------------------------------------------------------------------------------ references


def _transform(blocks, f):
    """Rebuild a block tree, passing every inline node list through ``f``."""
    out = []
    for b in blocks:
        t = b["t"]
        if t in ("p", "h"):
            out.append({**b, "c": f(b["c"])})
        elif t == "quote":
            out.append({**b, "blocks": _transform(b["blocks"], f)})
        elif t in ("ul", "ol"):
            out.append({**b, "items": [{**item, "blocks": _transform(item["blocks"], f)} for item in b["items"]]})
        elif t == "table":
            out.append({**b, "head": [f(c) for c in b["head"]], "rows": [[f(c) for c in row] for row in b["rows"]]})
        else:
            out.append(b)
    return out


def _merge_text(nodes):
    """Neighbouring text nodes (a reference that turned out not to exist) become one."""
    out = []
    for n in nodes:
        if out and n["t"] == "text" and out[-1]["t"] == "text":
            out[-1] = _text(out[-1]["s"] + n["s"])
        else:
            out.append(n)
    return out


def _each_node(nodes, visit):
    for n in nodes:
        visit(n)
        if "c" in n and n["t"] in ("b", "i", "s", "a"):
            _each_node(n["c"], visit)


def _resolve(conn, trees):
    refs, names = set(), set()

    def collect(nodes):
        def visit(n):
            if n["t"] == "ref":
                refs.add(n["key"])
            elif n["t"] == "mention":
                names.add(n["username"])

        _each_node(nodes, visit)
        return nodes

    for tree in trees:
        _transform(tree, collect)
    found_tasks, found_users = {}, {}
    if refs:
        by_project = {}
        for key in sorted(refs)[:MAX_REFS]:
            project, number = _REF.match(key).groups()
            by_project.setdefault(project, []).append(int(number))
        for project, numbers in by_project.items():
            marks = ",".join("?" * len(numbers))
            for r in conn.execute(
                "SELECT t.number, t.title, t.status FROM tasks t JOIN projects p ON p.id = t.project_id WHERE p.key = ? AND t.number IN (%s)" % marks,
                [project] + numbers,
            ):
                found_tasks["%s-%d" % (project, r["number"])] = {"title": r["title"][:120], "status": r["status"]}
    if names:
        marks = ",".join("?" * len(names))
        for r in conn.execute("SELECT username, display_name FROM users WHERE active = 1 AND username IN (%s)" % marks, sorted(names)):
            found_users[r["username"].lower()] = r["display_name"]

    def rewrite(nodes):
        out = []
        for n in _merge_text(nodes):
            t = n["t"]
            if t == "ref":
                info = found_tasks.get(n["key"])
                out.append({"t": "ref", "key": n["key"], **info} if info else _text(n["key"]))
            elif t == "mention":
                name = found_users.get(n["username"])
                out.append({"t": "mention", "username": n["username"], "name": name} if name else _text("@" + n["username"]))
            elif t in ("b", "i", "s", "a"):
                out.append({**n, "c": rewrite(n["c"])})
            else:
                out.append(n)
        return _merge_text(out)

    return [_transform(tree, rewrite) for tree in trees]


def render_one(text):
    """Parse without resolving references (they stay as placeholders). Used by tests and by ``render``."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").expandtabs(4)
    return _blocks(list(enumerate(text.split("\n"))), 0)


def render(conn, texts):
    """``[{"blocks": [...]}, ...]`` for each text, with task references and mentions looked up in one pass."""
    trees = _resolve(conn, [render_one(t) for t in texts])
    return [{"blocks": tree} for tree in trees]


# ------------------------------------------------------------------------------ templates

PLACEHOLDER = "\u2026"  # the "..." character: the editor selects the first one after inserting a template, and Tab moves to the next

# Starting points for the editor's "/" menu. ``{today}`` becomes the organisation's date. They are ordinary Markdown, so they render
# like anything else, and a test checks that each one does.
TEMPLATES = (
    {
        "id": "bug-report",
        "title": "Bug report",
        "description": "Summary, steps to reproduce, expected and actual",
        "body": (
            "## Summary\n\u2026\n\n## Steps to reproduce\n1. \u2026\n2. \u2026\n3. \u2026\n\n## Expected\n\u2026\n\n## Actual\n\u2026\n\n"
            "## Environment\n- Browser or device: \u2026\n- Version: \u2026\n"
        ),
    },
    {
        "id": "user-story",
        "title": "User story",
        "description": "As a ... I want ... so that ..., with acceptance criteria",
        "body": "As a **\u2026**, I want **\u2026** so that **\u2026**.\n\n## Acceptance criteria\n- [ ] \u2026\n- [ ] \u2026\n- [ ] \u2026\n\n## Out of scope\n- \u2026\n",
    },
    {
        "id": "definition-of-done",
        "title": "Definition of done",
        "description": "A checklist to tick before closing the task",
        "body": (
            "## Definition of done\n- [ ] Code reviewed\n- [ ] Tests added or updated\n- [ ] Documentation updated\n- [ ] Checked on staging\n"
            "- [ ] Accepted by \u2026\n"
        ),
    },
    {
        "id": "meeting-notes",
        "title": "Meeting notes",
        "description": "Date, attendees, agenda, decisions and actions",
        "body": (
            "**Date:** {today}\n**Attendees:** @\u2026\n\n## Agenda\n1. \u2026\n\n## Decisions\n- \u2026\n\n## Actions\n"
            "- [ ] @\u2026 to \u2026, by \u2026\n"
        ),
    },
    {
        "id": "decision-record",
        "title": "Decision record",
        "description": "The decision, why, and the options considered",
        "body": (
            "## Decision\n\u2026\n\n## Context\n\u2026\n\n## Options considered\n| Option | Pros | Cons |\n|---|---|---|\n| \u2026 | \u2026 | \u2026 |\n"
            "| \u2026 | \u2026 | \u2026 |\n\n## Consequences\n- \u2026\n"
        ),
    },
    {
        "id": "risk-register",
        "title": "Risk register",
        "description": "A table of risks with impact, likelihood and mitigation",
        "body": "| Risk | Impact | Likelihood | Mitigation | Owner |\n|---|---|---|---|---|\n| \u2026 | \u2026 | \u2026 | \u2026 | @\u2026 |\n",
    },
)


def templates(today):
    """The templates with ``{today}`` filled in (``today`` is the organisation's current date)."""
    return [{**t, "body": t["body"].replace("{today}", today.isoformat())} for t in TEMPLATES]

