"""The in-app help center: articles written in a small Markdown subset, parsed into a block tree the browser draws.

Why a block tree and not HTML: the browser builds elements from it (never innerHTML), so help content can never become
markup, and every link is checked here, once, against a short list of allowed kinds.

Why variables: numbers that come from the code (the nesting limit, the health thresholds, the import limits) are written
as ``[[name]]`` and filled in from the real constants, so the help cannot quote an old value. The live widgets
(``{{workflow}}``, ``{{health-check}}``) are drawn from the running server's rules for the same reason.

Articles live in ``zylker_pm/help/*.md`` and ship with the package. Anything wrong in them (an unknown variable, a link to a
missing article, a bad table) raises when they are loaded, and a test loads them all.
"""

from __future__ import annotations

import math
import re
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from ..domain import ROLE_RANK, ROLES
from ..errors import ValidationError

HELP_DIR = Path(__file__).resolve().parents[1] / "help"

# Where in the app help can be asked for. The UI maps the page being looked at to one of these.
CONTEXTS = ("dashboard", "mine", "team", "users", "board", "list", "timeline", "milestones", "reports", "activity", "settings")
WIDGETS = ("workflow", "health-check")
CALLOUTS = ("tip", "note", "warning")
REQUIRED_KEYS = ("title", "summary", "topic", "audience", "order")
KNOWN_KEYS = REQUIRED_KEYS + ("contexts", "related")

_VAR = re.compile(r"\[\[(\w+)\]\]")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_WIDGET = re.compile(r"^\{\{([a-z-]+)\}\}$")
_LIST_ITEM = re.compile(r"^(\s*)(-|\*|\d+\.)\s+(.*)$")
_INLINE = re.compile(r"`([^`]+)`|\*\*(.+?)\*\*|(?<![\w*])\*([^*\s][^*]*?)\*(?![\w*])|\[([^\]]+)\]\(([^)\s]+)\)")
_CELL_SPLIT = re.compile(r"(?<!\\)\|")
_APP_LINK = re.compile(r"^#/[A-Za-z0-9/_\-]*$")
_EXT_LINK = re.compile(r"^https?://[^\s<>\"']+$")
_WORD = re.compile(r"[a-z0-9_]+")


# ------------------------------------------------------------------------------ variables


def variables():
    """Values the articles may quote, read from the code that enforces them."""
    from ..config import Config
    from ..domain import MAX_TASK_DEPTH
    from . import csvio, reports

    pct = lambda share: "%d%%" % round(share * 100)  # noqa: E731
    return {
        "max_task_depth": str(MAX_TASK_DEPTH),
        "import_row_limit": "{:,}".format(csvio.MAX_IMPORT_ROWS),
        "import_megabytes": "%g" % (Config.max_import_bytes / 1_000_000),
        "default_task_hours": "%g" % Config.default_task_hours,
        "overdue_share": pct(reports.OVERDUE_SHARE),
        "blocked_share": pct(reports.BLOCKED_SHARE),
        "behind_points": str(reports.BEHIND_POINTS),
        "due_soon_days": str(reports.DUE_SOON_DAYS),
        "due_soon_progress": "%d%%" % reports.DUE_SOON_PROGRESS,
    }


def substitute(text, values):
    def fill(m):
        if m.group(1) not in values:
            raise ValueError("unknown help variable [[%s]]" % m.group(1))
        return values[m.group(1)]

    return _VAR.sub(fill, text)


# ------------------------------------------------------------------------------ inline text


def classify_link(href):
    """``("help", "slug#anchor")``, ``("app", "#/route")`` or ``("ext", "https://...")``; anything else is refused."""
    if href.startswith("help:") and re.match(r"^help:[a-z0-9-]+(#[a-z0-9-]+)?$", href):
        return "help", href[len("help:"):]
    if _APP_LINK.match(href):
        return "app", href
    if _EXT_LINK.match(href):
        return "ext", href
    raise ValueError("link target not allowed (use help:slug, #/route or https://...): %r" % href)


def parse_inline(text):
    nodes, pos = [], 0
    for m in _INLINE.finditer(text):
        if m.start() > pos:
            nodes.append({"t": "text", "s": text[pos : m.start()]})
        code, bold, italic, label, href = m.groups()
        if code is not None:
            nodes.append({"t": "code", "s": code})
        elif bold is not None:
            nodes.append({"t": "b", "c": parse_inline(bold)})
        elif italic is not None:
            nodes.append({"t": "i", "c": parse_inline(italic)})
        else:
            kind, target = classify_link(href)
            nodes.append({"t": "a", "kind": kind, "href": target, "c": parse_inline(label)})
        pos = m.end()
    if pos < len(text):
        nodes.append({"t": "text", "s": text[pos:]})
    return nodes


def plain(nodes):
    out = []
    for n in nodes:
        out.append(n["s"] if "s" in n else plain(n["c"]))
    return "".join(out)


# ------------------------------------------------------------------------------ blocks


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "section"


def _is_block_start(line):
    s = line.strip()
    return bool(s.startswith(("```", ">", "|", "#")) or _LIST_ITEM.match(line) or _WIDGET.match(s))


def _split_row(line):
    parts = _CELL_SPLIT.split(line.strip())
    if parts and parts[0] == "":
        parts = parts[1:]
    if parts and parts[-1] == "":
        parts = parts[:-1]
    return [p.strip().replace("\\|", "|") for p in parts]


def parse_blocks(text):
    """``(blocks, toc)``. Supports ## / ### headings, paragraphs, flat lists, tables, code fences, > callouts, {{widgets}}."""
    lines, i, blocks, toc, used = text.split("\n"), 0, [], [], set()
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("```"):
            lang, buf = stripped[3:].strip(), []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            if i >= len(lines):
                raise ValueError("unterminated code fence")
            i += 1
            blocks.append({"t": "code", "lang": lang, "text": "\n".join(buf)})
            continue
        m = _HEADING.match(stripped)
        if m:
            level = len(m.group(1))
            if level not in (2, 3):
                raise ValueError("only ## and ### headings are allowed: %r" % stripped)
            heading = parse_inline(m.group(2))
            base = slugify(plain(heading))
            hid, n = base, 2
            while hid in used:
                hid, n = "%s-%d" % (base, n), n + 1
            used.add(hid)
            toc.append({"id": hid, "text": plain(heading), "level": level})
            blocks.append({"t": "h", "level": level, "id": hid, "c": heading})
            i += 1
            continue
        w = _WIDGET.match(stripped)
        if w:
            if w.group(1) not in WIDGETS:
                raise ValueError("unknown widget {{%s}}" % w.group(1))
            blocks.append({"t": "widget", "name": w.group(1)})
            i += 1
            continue
        if stripped.startswith(">"):
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:].strip())
                i += 1
            body = " ".join(q for q in quote if q)
            lm = re.match(r"^\*\*(Tip|Note|Warning):\*\*\s*", body)
            kind = lm.group(1).lower() if lm else "note"
            blocks.append({"t": "callout", "kind": kind, "c": parse_inline(body[lm.end():] if lm else body)})
            continue
        if stripped.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(_split_row(lines[i]))
                i += 1
            if len(rows) < 2 or not all(re.match(r"^:?-{3,}:?$", c) for c in rows[1]):
                raise ValueError("a table needs a header row and a |---| separator row: %r" % rows[0])
            width = len(rows[0])
            if any(len(r) != width for r in rows):
                raise ValueError("every table row needs %d cells: %r" % (width, rows[0]))
            blocks.append({"t": "table", "head": [parse_inline(c) for c in rows[0]], "rows": [[parse_inline(c) for c in r] for r in rows[2:]]})
            continue
        lm = _LIST_ITEM.match(line)
        if lm:
            ordered = lm.group(2)[0].isdigit()
            items = []
            while i < len(lines) and lines[i].strip():
                cm = _LIST_ITEM.match(lines[i])
                if cm:
                    if cm.group(2)[0].isdigit() != ordered:
                        raise ValueError("do not mix bullets and numbers in one list: %r" % lines[i])
                    items.append([cm.group(3).strip()])
                elif lines[i].startswith("  ") and items:
                    items[-1].append(lines[i].strip())
                else:
                    break
                i += 1
            blocks.append({"t": "ol" if ordered else "ul", "items": [parse_inline(" ".join(parts)) for parts in items]})
            continue
        para = [stripped]
        i += 1
        while i < len(lines) and lines[i].strip() and not _is_block_start(lines[i]):
            para.append(lines[i].strip())
            i += 1
        blocks.append({"t": "p", "c": parse_inline(" ".join(para))})
    return blocks, toc


def block_text(block):
    """The words of a block, for reading time and search."""
    t = block["t"]
    if t in ("p", "callout", "h"):
        return plain(block["c"])
    if t in ("ul", "ol"):
        return " ".join(plain(item) for item in block["items"])
    if t == "table":
        return " ".join(plain(c) for row in [block["head"]] + block["rows"] for c in row)
    return ""


def iter_inlines(blocks):
    """Every inline node list in the blocks (for link checking)."""
    for b in blocks:
        t = b["t"]
        if t in ("p", "callout", "h"):
            yield b["c"]
        elif t in ("ul", "ol"):
            yield from b["items"]
        elif t == "table":
            yield from b["head"]  # a cell is a list of inline nodes
            for row in b["rows"]:
                yield from row


def iter_links(blocks):
    def walk(nodes):
        for n in nodes:
            if n["t"] == "a":
                yield n
            if "c" in n:
                yield from walk(n["c"])

    for nodes in iter_inlines(blocks):
        yield from walk(nodes)


# ------------------------------------------------------------------------------ articles


def split_front_matter(raw):
    if not raw.startswith("---\n"):
        raise ValueError("an article must start with a --- front matter block")
    end = raw.find("\n---\n", 4)
    if end < 0:
        raise ValueError("the front matter block is never closed with ---")
    meta = {}
    for line in raw[4:end].split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep or key.strip() not in KNOWN_KEYS:
            raise ValueError("bad front matter line: %r" % line)
        meta[key.strip()] = value.strip()
    return meta, raw[end + 5 :]


def parse_article(slug, raw, values):
    meta, body = split_front_matter(raw)
    missing = [k for k in REQUIRED_KEYS if not meta.get(k)]
    if missing:
        raise ValueError("%s: missing front matter %s" % (slug, ", ".join(missing)))
    if meta["audience"] not in ROLES:
        raise ValueError("%s: audience must be one of %s" % (slug, ", ".join(ROLES)))
    try:
        order = int(meta["order"])
    except ValueError:
        raise ValueError("%s: order must be a whole number" % slug) from None
    contexts = [c.strip() for c in meta.get("contexts", "").split(",") if c.strip()]
    bad = [c for c in contexts if c not in CONTEXTS]
    if bad:
        raise ValueError("%s: unknown context(s) %s (known: %s)" % (slug, ", ".join(bad), ", ".join(CONTEXTS)))
    if len(meta["summary"]) > 160:
        raise ValueError("%s: the summary must fit in 160 characters" % slug)
    blocks, toc = parse_blocks(substitute(body, values))
    words = sum(len(block_text(b).split()) for b in blocks)
    return {
        "slug": slug,
        "title": meta["title"],
        "summary": substitute(meta["summary"], values),
        "topic": meta["topic"],
        "audience": meta["audience"],
        "order": order,
        "contexts": contexts,
        "related": [r.strip() for r in meta.get("related", "").split(",") if r.strip()],
        "blocks": blocks,
        "toc": toc,
        "minutes": max(1, math.ceil(words / 200)),
        "words": words,
    }


def load_articles(directory=HELP_DIR, values=None):
    """Every article in ``directory``, ordered; raises ``ValueError`` naming the file and problem."""
    values = variables() if values is None else values
    found = {}
    for path in sorted(Path(directory).glob("*.md")):
        slug = path.stem
        if not re.match(r"^[a-z0-9-]+$", slug):
            raise ValueError("%s: file names must be lower-case letters, digits and hyphens" % path.name)
        try:
            found[slug] = parse_article(slug, path.read_text(encoding="utf-8"), values)
        except ValueError as exc:
            raise ValueError("%s: %s" % (path.name, exc)) from None
    ordered = sorted(found.values(), key=lambda a: (a["order"], a["slug"]))
    titles = [a["title"].lower() for a in ordered]
    if len(set(titles)) != len(titles):
        raise ValueError("two articles have the same title")
    for a in ordered:
        for r in a["related"]:
            if r not in found or r == a["slug"]:
                raise ValueError("%s: related article %r does not exist" % (a["slug"], r))
        for link in iter_links(a["blocks"]):
            if link["kind"] == "help":
                slug, _, anchor = link["href"].partition("#")
                if slug not in found:
                    raise ValueError("%s: link to missing article %r" % (a["slug"], slug))
                if anchor and anchor not in {t["id"] for t in found[slug]["toc"]}:
                    raise ValueError("%s: link to missing section %r of %r" % (a["slug"], anchor, slug))
    return ordered


@lru_cache(maxsize=1)
def articles():
    return tuple(load_articles())


def get(slug, pool=None):
    for a in pool if pool is not None else articles():
        if a["slug"] == slug:
            return a
    return None


def summary(a):
    return {k: a[k] for k in ("slug", "title", "summary", "topic", "audience", "minutes", "contexts")}


def detail(a, pool=None):
    pool = list(pool if pool is not None else articles())
    i = pool.index(a)
    ref = lambda x: {"slug": x["slug"], "title": x["title"]}  # noqa: E731
    return {
        **summary(a),
        "blocks": a["blocks"],
        "toc": a["toc"],
        "related": [ref(get(r, pool)) for r in a["related"]],
        "prev": ref(pool[i - 1]) if i > 0 else None,
        "next": ref(pool[i + 1]) if i + 1 < len(pool) else None,
    }


def listing(role=None, context=None, only_mine=False, pool=None):
    """Summaries in reading order. ``context`` keeps the articles written for that page; ``only_mine`` those the role may use."""
    pool = list(pool if pool is not None else articles())
    if context is not None:
        if context not in CONTEXTS:
            raise ValidationError({"context": "must be one of: " + ", ".join(CONTEXTS)})
        pool = [a for a in pool if context in a["contexts"]]
    if only_mine and role:
        pool = [a for a in pool if ROLE_RANK[a["audience"]] <= ROLE_RANK[role]]
    return pool


# ------------------------------------------------------------------------------ search

MAX_QUERY = 200
MAX_WORDS = 8


def stem(word):
    """Just enough to let a plural find its singular: ``milestones`` -> ``milestone``, ``dependencies`` -> ``dependenc``."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def words_of(query):
    return [stem(w) for w in _WORD.findall(query.lower())[:MAX_WORDS]]


def _matches(tokens, word):
    return any(t.startswith(word) for t in tokens)


def _snippet(text, words):
    """A ~170 character window around the first hit, as ``[{s, hit}]`` segments."""
    hit = re.compile(r"\b(?:%s)\w*" % "|".join(re.escape(w) for w in words), re.I)
    m = hit.search(text)
    start = 0
    if m and m.start() > 60:
        start = text.rfind(" ", 0, m.start() - 40) + 1
    end = min(len(text), start + 170)
    if end < len(text):
        end = text.rfind(" ", start, end) if text.rfind(" ", start, end) > start else end
    window = text[start:end].strip()
    parts, pos = [], 0
    if start > 0:
        parts.append({"s": "\u2026", "hit": False})
    for h in hit.finditer(window):
        if h.start() > pos:
            parts.append({"s": window[pos : h.start()], "hit": False})
        parts.append({"s": h.group(0), "hit": True})
        pos = h.end()
    if pos < len(window):
        parts.append({"s": window[pos:], "hit": False})
    if end < len(text):
        parts.append({"s": "\u2026", "hit": False})
    return parts


def search(query, pool):
    """Articles that match every word (a word matches the start of any word), best first, each with a highlighted snippet.

    A hit in the title counts most, then a heading, then the summary, then the body."""
    words = words_of(query)
    if not words:
        return []
    results = []
    for a in pool:
        title_tokens = _WORD.findall(a["title"].lower())
        summary_tokens = _WORD.findall(a["summary"].lower())
        sections, section = [], None  # (heading id, heading tokens), body paragraphs with their section
        paragraphs = []
        for b in a["blocks"]:
            if b["t"] == "h":
                section = b["id"]
                sections.append((b["id"], _WORD.findall(plain(b["c"]).lower())))
            else:
                text = block_text(b)
                if text:
                    paragraphs.append((section, text, _WORD.findall(text.lower())))
        score, ok = 0, True
        for w in words:
            in_body = sum(1 for _, _, toks in paragraphs if _matches(toks, w))
            gained = (
                (10 if _matches(title_tokens, w) else 0)
                + (5 if any(_matches(t, w) for _, t in sections) else 0)
                + (3 if _matches(summary_tokens, w) else 0)
                + min(in_body, 3)
            )
            if not gained:
                ok = False
                break
            score += gained
        if not ok:
            continue
        best, best_hits = None, 0
        for sec, text, toks in paragraphs:
            hits = sum(1 for w in words if _matches(toks, w))
            if hits > best_hits:
                best, best_hits = (sec, text), hits
        heading_hit = next((hid for hid, toks in sections if any(_matches(toks, w) for w in words)), None)
        if best:
            snippet, section = _snippet(best[1], words), best[0]
        else:
            snippet, section = _snippet(a["summary"], words), None
        results.append((score, a, snippet, section or heading_hit))
    results.sort(key=lambda r: (-r[0], r[1]["order"]))
    return [{**summary(a), "score": s, "snippet": snip, "section": sec} for s, a, snip, sec in results]


# ------------------------------------------------------------------------------ the health calculator widget

HEALTH_INPUTS = (
    # name, default, minimum, maximum
    ("open", 20, 1, 100000),
    ("overdue", 0, 0, 100000),
    ("critical_overdue", 0, 0, 100000),
    ("flagged_blocked", 0, 0, 100000),
    ("waiting_late", 0, 0, 100000),
    ("progress", 40, 0, 100),
    ("length_days", 100, 1, 3650),
    ("days_left", 60, -3650, 3650),
)


def health_check(values, today):
    """Run the real health rules on made-up numbers, so people can see what tips a project over."""
    from . import reports

    errors = {}
    for name, limit in (("overdue", "open"), ("flagged_blocked", "open"), ("waiting_late", "open"), ("critical_overdue", "overdue")):
        if values[name] > values[limit]:
            errors[name] = "cannot be more than the %s tasks (%d)" % (limit.replace("_", " "), values[limit])
    if errors:
        raise ValidationError(errors)
    due = today + timedelta(days=values["days_left"])
    start = due - timedelta(days=values["length_days"])
    metrics = {
        "leaf_tasks": values["open"], "open": values["open"], "overdue": values["overdue"], "overdue_critical": values["critical_overdue"],
        "flagged_blocked": values["flagged_blocked"], "delayed_by_blockers": values["waiting_late"], "tasks_pct": values["progress"],
    }  # fmt: skip
    project = {"status": "active", "start_date": start.isoformat(), "due_date": due.isoformat()}
    result = reports.health(project, metrics, today)
    elapsed = round(100.0 * (today - start).days / values["length_days"]) if start <= today <= due else None
    return {**result, "elapsed_pct": elapsed, "inputs": values}
