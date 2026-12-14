"""Markdown for descriptions and comments: parsing, safety, live task and user references, limits, and the endpoint."""

import json
import random
import sqlite3
import time
import unittest

from helpers import ApiTestCase

from zylker_pm.app import ROUTES
from zylker_pm.services import markdown as md

BLOCK_TYPES = {"p", "h", "quote", "ul", "ol", "table", "code", "hr"}
INLINE_TYPES = {"text", "code", "b", "i", "s", "a", "br", "ref", "mention"}


def blocks(text):
    return md.render_one(text)


def inline(text):
    return blocks(text)[0]["c"]


def kinds(nodes):
    return [n["t"] for n in nodes]


def plain(nodes):
    return "".join(n["s"] if "s" in n else "@" + n["username"] if n["t"] == "mention" else n["key"] if n["t"] == "ref" else "\n" if n["t"] == "br" else plain(n["c"]) for n in nodes)


def walk_inlines(bs):
    """Every inline node in a block tree, depth first."""

    def nodes(lst):
        for n in lst:
            yield n
            if "c" in n and n["t"] in ("b", "i", "s", "a"):
                yield from nodes(n["c"])

    for b in bs:
        t = b["t"]
        if t in ("p", "h"):
            yield from nodes(b["c"])
        elif t == "quote":
            yield from walk_inlines(b["blocks"])
        elif t in ("ul", "ol"):
            for item in b["items"]:
                yield from walk_inlines(item["blocks"])
        elif t == "table":
            for cell in b["head"] + [c for row in b["rows"] for c in row]:
                yield from nodes(cell)


def walk_blocks(bs):
    for b in bs:
        yield b
        if b["t"] == "quote":
            yield from walk_blocks(b["blocks"])
        elif b["t"] in ("ul", "ol"):
            for item in b["items"]:
                yield from walk_blocks(item["blocks"])


def depth_of(bs):
    best = 0
    for b in bs:
        if b["t"] == "quote":
            best = max(best, 1 + depth_of(b["blocks"]))
        elif b["t"] in ("ul", "ol"):
            best = max(best, 1 + max([depth_of(i["blocks"]) for i in b["items"]] or [0]))
    return best


class InlineTests(unittest.TestCase):
    def test_every_inline_construct(self):
        n = inline("a **b** *c* _d_ ~~e~~ `f` [g](https://x.example/p) https://y.example/q")
        self.assertEqual(kinds(n), ["text", "b", "text", "i", "text", "i", "text", "s", "text", "code", "text", "a", "text", "a"])
        self.assertEqual([x["href"] for x in n if x["t"] == "a"], ["https://x.example/p", "https://y.example/q"])

    def test_nesting_is_allowed_a_few_levels_deep_and_then_stops(self):
        n = inline("**bold with *italic* and `code`**")
        self.assertEqual(kinds(n[0]["c"]), ["text", "i", "text", "code"])
        deep = inline("**a *b ~~c **d** c~~ b* a**")
        self.assertIn("b", kinds(deep))
        self.assertEqual(plain(deep).replace("*", "").replace("~", ""), "a b c d c b a")

    def test_formatting_that_is_not_closed_or_is_just_punctuation_stays_text(self):
        for raw in ("**not closed", "2 * 3 * 4", "a*b*c", "snake_case_name and _x_y", "price is 5*", "~~ nope", "a * b", "__init__"):
            self.assertEqual(plain(inline(raw)), raw, raw)
            self.assertEqual(set(kinds(inline(raw))), {"text"}, raw)

    def test_backslash_escapes(self):
        n = inline(r"\*not italic\* and \`not code\` and \[x\](here) 5\.")
        self.assertEqual(kinds(n), ["text"])
        self.assertEqual(plain(n), "*not italic* and `not code` and [x](here) 5.")

    def test_code_spans_protect_what_is_inside(self):
        n = inline("see `WEB-1 @carol **x** [a](https://b.example)` ok")
        self.assertEqual(kinds(n), ["text", "code", "text"])
        self.assertEqual(n[1]["s"], "WEB-1 @carol **x** [a](https://b.example)")

    def test_only_http_and_https_links_are_ever_made(self):
        for bad in ("javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,<script>1</script>", "//evil.example/x", "ftp://x.example", "file:///etc/passwd",
                    "relative/path", "mailto:a@b.example", "vbscript:x", "https://", "http:/x", "#/team"):
            n = inline("[click](%s)" % bad)
            self.assertNotIn("a", kinds(n), bad)
            self.assertEqual(plain(n), "[click](%s)" % bad, bad)

    def test_images_become_links_never_images(self):
        n = inline("![the logo](https://cdn.example/logo.png)")
        self.assertEqual(kinds(n), ["a"])
        self.assertEqual(plain(n[0]["c"]), "the logo")
        self.assertEqual(plain(inline("![x](javascript:alert(1))")), "![x](javascript:alert(1))")

    def test_a_link_cannot_contain_another_link_a_mention_or_a_reference(self):
        n = inline("[see WEB-1 and @carol and https://in.example](https://out.example)")
        self.assertEqual(kinds(n), ["a"])
        self.assertEqual(kinds(n[0]["c"]), ["text"])
        self.assertEqual(plain(n[0]["c"]), "see WEB-1 and @carol and https://in.example")

    def test_bare_urls_drop_trailing_punctuation_but_keep_balanced_brackets(self):
        for raw, url, tail in (("see https://a.example/x.", "https://a.example/x", "."), ("(https://a.example/x)", "https://a.example/x", ")"), ("https://a.example/w/Foo_(bar)", "https://a.example/w/Foo_(bar)", None),
                               ("https://a.example/?q=1&r=2, then", "https://a.example/?q=1&r=2", ", then"), ("https://a.example/a?!", "https://a.example/a", "?!")):
            n = inline(raw)
            link = next(x for x in n if x["t"] == "a")
            self.assertEqual(link["href"], url, raw)
            if tail:
                self.assertTrue(plain(n).endswith(tail), raw)

    def test_mentions(self):
        n = inline("hi @carol, @Bob.Smith and @dave-x. Mail a@b.example or @ or @x")
        self.assertEqual([x["username"] for x in n if x["t"] == "mention"], ["carol", "bob.smith", "dave-x"])
        self.assertEqual(plain(n), "hi @carol, @bob.smith and @dave-x. Mail a@b.example or @ or @x")

    def test_task_references(self):
        n = inline("WEB-12 and APP2-7, but not web-12, A-1, WEB-12abc, WEB-, (WEB-3) or UTF-8x")
        self.assertEqual([x["key"] for x in n if x["t"] == "ref"], ["WEB-12", "APP2-7", "WEB-3"])

    def test_raw_html_is_just_text(self):
        for raw in ("<script>alert(1)</script>", "<img src=x onerror=alert(1)>", "<a href='javascript:x'>y</a>", "&lt;b&gt;", "<!-- c -->", "<style>*{}</style>"):
            n = inline(raw)
            self.assertEqual(plain(n), raw)
            self.assertEqual(set(kinds(n)) - {"text", "i", "b", "s", "code"}, set())


class BlockTests(unittest.TestCase):
    def test_headings_paragraphs_and_breaks(self):
        b = blocks("# One\n###### Six\n####### Seven\n#hashtag\nline one\nline two\n\nnext paragraph")
        self.assertEqual([(x["t"], x.get("level")) for x in b], [("h", 1), ("h", 6), ("p", None), ("p", None)])
        self.assertEqual(plain(b[2]["c"]), "####### Seven\n#hashtag\nline one\nline two")  # a single newline is a line break
        self.assertIn("br", kinds(b[2]["c"]))

    def test_rules_and_quotes(self):
        b = blocks("---\n***\n_ _ _\n\n> quote **one**\n> line two\n>\n> > nested\n\nafter")
        self.assertEqual([x["t"] for x in b], ["hr", "hr", "hr", "quote", "p"])
        quote = b[3]["blocks"]
        self.assertEqual([x["t"] for x in quote], ["p", "quote"])
        self.assertEqual(plain(quote[0]["c"]), "quote one\nline two")

    def test_code_fences(self):
        b = blocks("```python\nx = 1  # **not bold** WEB-1\n```\n~~~\ntilde\n~~~\n```js\"onload=x\nstill code\n")
        self.assertEqual([(x["t"], x["lang"]) for x in b], [("code", "python"), ("code", ""), ("code", "js")])
        self.assertEqual(b[0]["text"], "x = 1  # **not bold** WEB-1")
        self.assertEqual(b[2]["text"], "still code")  # a fence that is never closed runs to the end; the language stops at the first odd character

    def test_lists(self):
        b = blocks("- a\n- b\n\n1. x\n2. y\n\n7) seven\n8) eight\n\n* star\n+ plus")
        self.assertEqual([(x["t"], len(x["items"])) for x in b], [("ul", 2), ("ol", 2), ("ol", 2), ("ul", 2)])
        self.assertEqual((b[1]["start"], b[2]["start"]), (1, 7))

    def test_nested_lists_continuations_and_blocks_inside_items(self):
        b = blocks("- parent\n  - child\n    - grandchild\n  - child two\n- second\n\n  continued paragraph\n\n  ```\n  code in item\n  ```\n1. one\n   - nested under number")
        top = b[0]["items"]
        self.assertEqual(len(top), 2)
        self.assertEqual([x["t"] for x in top[0]["blocks"]], ["p", "ul"])
        self.assertEqual(len(top[0]["blocks"][1]["items"]), 2)
        self.assertEqual(top[0]["blocks"][1]["items"][0]["blocks"][1]["t"], "ul")
        self.assertEqual([x["t"] for x in top[1]["blocks"]], ["p", "p", "code"])
        self.assertEqual(top[1]["blocks"][2]["text"], "code in item")
        self.assertEqual(b[1]["items"][0]["blocks"][1]["t"], "ul")

    def test_task_lists_record_state_and_the_source_line(self):
        text = "intro\n\n- [ ] one\n- [x] two\n  - [X] nested\n  - plain\n1. [ ] numbered\n- [ ]\n- [x]not a task\n- text [ ] later"
        b = blocks(text)
        lines = text.split("\n")
        items = [(i["task"], i["line"], plain(i["blocks"][0]["c"]) if i["blocks"] else "") for blk in walk_blocks(b) if blk["t"] in ("ul", "ol") for i in blk["items"]]
        by_line = {line: (task, content) for task, line, content in items}
        self.assertEqual(by_line[2], (False, "one"))
        self.assertEqual(by_line[3], (True, "two"))
        self.assertEqual(by_line[4], (True, "nested"))
        self.assertEqual(by_line[5][0], None)
        self.assertEqual(by_line[6], (False, "numbered"))
        self.assertEqual(by_line[7][0], False)  # "- [ ]" with nothing after it is still an item you can tick
        self.assertEqual(by_line[8][0], None)  # no space after the bracket: ordinary text
        self.assertEqual(by_line[9][0], None)
        for task, line, _ in items:
            if task is not None:
                self.assertRegex(lines[line], r"^\s*([-*+]|\d+[.)])\s+\[[ xX]\]", "the recorded line must be the item's own line")

    def test_lines_inside_quotes_and_after_crlf_still_point_at_the_item(self):
        text = "> - [ ] quoted\r\n> - [x] again\r\n\r\ncode:\r\n```\r\n- [ ] not a task\r\n```\r\n- [ ] real\r\n"
        b = blocks(text)
        lines = text.replace("\r\n", "\n").split("\n")
        found = [(i["line"], i["task"]) for blk in walk_blocks(b) if blk["t"] in ("ul", "ol") for i in blk["items"]]
        self.assertEqual(found, [(0, False), (1, True), (7, False)])
        self.assertTrue(lines[7].startswith("- [ ] real"))

    def test_tables(self):
        b = blocks("| Name | Qty | Note |\n|:--|--:|:-:|\n| a | 1 | x \\| y |\n| b | 2 |\n| c | 3 | n | extra |\n\nafter")
        t = b[0]
        self.assertEqual((t["t"], t["align"]), ("table", ["left", "right", "center"]))
        self.assertEqual([plain(c) for c in t["head"]], ["Name", "Qty", "Note"])
        self.assertEqual([plain(c) for c in t["rows"][0]], ["a", "1", "x | y"])
        self.assertEqual([plain(c) for c in t["rows"][1]], ["b", "2", ""])  # short rows are padded
        self.assertEqual(len(t["rows"][2]), 3)  # long rows are cut to the header
        self.assertEqual(b[1]["t"], "p")

    def test_a_pipe_without_a_separator_row_is_not_a_table(self):
        b = blocks("a | b\nc | d\n\n| x | y |\n| z | w |")
        self.assertEqual([x["t"] for x in b], ["p", "p"])

    def test_the_hard_cases_never_raise(self):
        for raw in ("", "\n\n", "   ", "-", "- ", "1.", ">", "```", "|", "| |\n|-|", "[ ]", "- [ ]", "####", "\\", "`", "**", "[](", "[a](", "![", "@", "WEB-", "\t\t- x", "> > > > > > > > x"):
            blocks(raw)

    def test_nesting_is_capped(self):
        deep_quote = blocks("> " * 40 + "deep")
        self.assertLessEqual(depth_of(deep_quote), md.MAX_DEPTH + 1)
        deep_list = blocks("\n".join("  " * i + "- level %d" % i for i in range(40)))
        self.assertLessEqual(depth_of(deep_list), md.MAX_DEPTH + 1)
        self.assertIn("level 39", json.dumps(deep_list))  # what is too deep is shown as text, not lost

    def test_lines_normalise_the_way_the_browser_does(self):
        self.assertEqual(blocks("a\r\nb\rc"), blocks("a\nb\nc"))
        self.assertEqual(blocks("-\ta"), blocks("-    a"))


class SafetyTests(unittest.TestCase):
    def check_tree(self, bs, source=""):
        for b in walk_blocks(bs):
            self.assertIn(b["t"], BLOCK_TYPES)
        for n in walk_inlines(bs):
            self.assertIn(n["t"], INLINE_TYPES)
            if n["t"] == "a":
                self.assertRegex(n["href"], r"^https?://[^\s<>\"']+$", source[:80])
            if n["t"] == "text":
                self.assertIsInstance(n["s"], str)
        json.dumps(bs)

    def test_random_markdownish_garbage_never_raises_and_never_yields_an_unsafe_node(self):
        rng = random.Random(20260101)
        alphabet = ["*", "**", "_", "~~", "`", "```", "[", "]", "(", ")", "![", "](", "http://", "https://a.b/", "javascript:", ">", "- ", "1. ", "- [ ] ", "- [x] ", "# ", "|", "|---|", "\n", "\n\n", "  ", "\t",
                    "WEB-1", "@carol", "\\", "<b>", "&amp;", "a", "b c", "é", "😀"]
        for _ in range(1500):
            text = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 60)))
            tree = blocks(text)
            self.check_tree(tree, text)
            lines = text.replace("\r", "\n").split("\n")
            for blk in walk_blocks(tree):
                for item in blk.get("items", []):
                    self.assertTrue(0 <= item["line"] < len(lines), (text, item["line"]))
                    if item["task"] is not None:
                        self.assertRegex(lines[item["line"]], r"\[[ xX]\]", text)

    def test_hostile_inputs_finish_quickly(self):
        evil = {
            "stars": "*" * 50000, "open brackets": "[" * 50000, "ticks": "`" * 50000, "bold openers": "**a" * 16000, "underscores": "_" * 50000, "half links": "[a](" * 12000,
            "quotes": "> " * 25000, "list markers": "- " * 25000, "pipes": "|" * 50000, "indented lists": ("- " * 5 + "x\n") * 5000, "tildes": "~~a" * 16000, "mentions": "@a" * 25000,
            "refs": "AB-1 " * 10000, "urls": "https://a.b/" * 4000, "deep indent": "\n".join(" " * i + "- x" for i in range(300)), "table rows": "|a|b|\n|-|-|\n" + "|1|2|\n" * 10000,
            "escapes": "\\*" * 25000, "mixed": "*_~`[(<>|-\n " * 4000,
        }
        for name, text in evil.items():
            started = time.perf_counter()
            self.check_tree(blocks(text[: md.MAX_TEXT]))
            self.assertLess(time.perf_counter() - started, 3.0, name)


class ServedTests(ApiTestCase):
    def render(self, texts, user="vera"):
        return self.client(user).post("/api/markdown/render", {"texts": texts})

    def blocks(self, text, user="vera"):
        return self.ok(self.render([text], user))["items"][0]["blocks"]

    def setUp(self):
        super().setUp()
        self.make_project("WEB", members=("bob", "carol"))
        self.make_project("APP", members=("bob",))
        self.t1 = self.make_task("WEB", "Fix the login redirect")
        self.t2 = self.make_task("APP", "Ship the mobile build")
        self.set_status(self.t2["key"], "in_progress")

    def test_needs_a_token_and_any_role_may_render(self):
        self.assertEqual(self.client().post("/api/markdown/render", {"texts": ["x"]}).status, 401)
        for user in ("vera", "bob", "alice", "admin"):
            self.assertEqual(self.render(["x"], user).status, 200, user)

    def test_task_references_get_their_real_title_and_status(self):
        n = self.blocks("See WEB-1 and APP-1, but WEB-99, ZZZ-1 and UTF-8 do not exist.")[0]["c"]
        refs = [x for x in n if x["t"] == "ref"]
        self.assertEqual([(r["key"], r["title"], r["status"]) for r in refs], [("WEB-1", "Fix the login redirect", "todo"), ("APP-1", "Ship the mobile build", "in_progress")])
        self.assertEqual(plain(n).split(", but ")[1], "WEB-99, ZZZ-1 and UTF-8 do not exist.")  # unknown keys stay plain text
        self.assertTrue(all(x["t"] in ("text", "ref") for x in n))

    def test_a_reference_follows_the_task_when_it_changes(self):
        self.ok(self.client("alice").patch("/api/tasks/WEB-1", {"title": "Renamed", "status": "in_progress"}))
        self.set_status("WEB-1", "done")
        ref = next(x for x in self.blocks("WEB-1")[0]["c"] if x["t"] == "ref")
        self.assertEqual((ref["title"], ref["status"]), ("Renamed", "done"))
        self.assertEqual(self.client("alice").delete("/api/tasks/WEB-1").status, 204)
        self.assertEqual(kinds(self.blocks("WEB-1")[0]["c"]), ["text"])  # deleted: just text again

    def test_long_titles_are_shortened(self):
        self.ok(self.client("alice").patch("/api/tasks/WEB-1", {"title": "x" * 200}))
        ref = next(x for x in self.blocks("WEB-1")[0]["c"] if x["t"] == "ref")
        self.assertEqual(len(ref["title"]), 120)

    def test_mentions_resolve_to_active_people_only(self):
        n = self.blocks("@carol @Bob @vera @nobody and @carol again")[0]["c"]
        self.assertEqual([(x["username"], x["name"]) for x in n if x["t"] == "mention"], [("carol", "Carol"), ("bob", "Bob"), ("vera", "Vera"), ("carol", "Carol")])
        self.assertIn("@nobody", plain(n))
        uid = next(u["id"] for u in self.ok(self.admin.get("/api/users"))["items"] if u["username"] == "carol")
        self.ok(self.admin.patch("/api/users/%d" % uid, {"active": False}))
        n = self.blocks("@carol")[0]["c"]
        self.assertEqual((kinds(n), plain(n)), (["text"], "@carol"))  # a deactivated person is not presented as someone to talk to

    def test_nothing_resolves_inside_code_links_or_fences(self):
        b = self.blocks("`WEB-1 @carol` [WEB-1 @carol](https://a.example)\n\n```\nWEB-1 @carol\n```")
        self.assertEqual([x["t"] for x in walk_inlines(b)].count("ref"), 0)
        self.assertEqual([x["t"] for x in walk_inlines(b)].count("mention"), 0)

    def test_references_work_in_every_kind_of_block(self):
        b = self.blocks("# WEB-1\n\n> APP-1\n\n- [ ] WEB-1\n  - @bob\n\n| a |\n|---|\n| APP-1 |")
        found = [(n["t"]) for n in walk_inlines(b) if n["t"] in ("ref", "mention")]
        self.assertEqual(found, ["ref", "ref", "ref", "mention", "ref"])

    def test_many_texts_are_rendered_in_order_in_one_call(self):
        texts = ["**a**", "", "WEB-1", "- [ ] t", "@bob"]
        items = self.ok(self.render(texts))["items"]
        self.assertEqual(len(items), 5)
        self.assertEqual(items[1]["blocks"], [])
        self.assertEqual(items[0]["blocks"][0]["c"][0]["t"], "b")
        self.assertEqual(items[3]["blocks"][0]["items"][0]["task"], False)

    def test_too_many_distinct_references_do_not_fail_the_request(self):
        text = " ".join("WEB-%d" % i for i in range(1, 400))
        n = self.blocks(text)[0]["c"]
        self.assertEqual(len([x for x in n if x["t"] == "ref"]), 1)  # only WEB-1 exists; the rest are text

    def test_validation(self):
        c = self.client("vera")
        cases = [
            ({}, "texts"), ({"texts": []}, "texts"), ({"texts": "x"}, "texts"), ({"texts": ["x"] * 51}, "texts"), ({"texts": [1]}, "texts[0]"), ({"texts": ["ok", None]}, "texts[1]"),
            ({"texts": ["x" * (md.MAX_TEXT + 1)]}, "texts[0]"), ({"texts": ["x" * 40000] * 6}, "texts"), ({"texts": ["x"], "extra": 1}, "body"),
        ]
        for body, where in cases:
            r = c.post("/api/markdown/render", body)
            self.assertEqual(r.status, 422, body if len(str(body)) < 80 else where)
            self.assertIn(where, r.json["error"]["details"], where)
        self.assertEqual(c.post("/api/markdown/render", ["x"]).status, 422)
        self.assertEqual(c.request("POST", "/api/markdown/render", raw=b"{bad", content_type="application/json").status, 400)
        self.assertEqual(self.ok(c.post("/api/markdown/render", {"texts": ["x" * md.MAX_TEXT]}))["items"][0]["blocks"][0]["t"], "p")  # the limit itself is allowed

    def test_it_changes_nothing_and_does_not_need_the_write_lock(self):
        route = next(r for r in ROUTES if r.pattern == "/api/markdown/render")
        self.assertIs(route.write, False)
        self.assertTrue(all(r.write is True for r in ROUTES if r.method in ("POST", "PATCH", "DELETE") and r.pattern != "/api/markdown/render"))
        self.assertTrue(all(r.write is False for r in ROUTES if r.method == "GET"))
        before = self.ok(self.admin.get("/api/activity"))["items"]
        locker = sqlite3.connect(self.config.db_path, isolation_level=None)
        locker.execute("BEGIN IMMEDIATE")  # somebody else is in the middle of a write
        try:
            started = time.perf_counter()
            r = self.render(["WEB-1 @bob"])
            self.assertEqual(r.status, 200)
            self.assertLess(time.perf_counter() - started, 3.0)  # a write-locking request would wait here for the busy timeout
        finally:
            locker.execute("ROLLBACK")
            locker.close()
        self.assertEqual(self.ok(self.admin.get("/api/activity"))["items"], before)

    def test_stored_text_stays_exactly_what_was_typed(self):
        source = "# Plan\r\n- [ ] one\r\n- [x] **two** WEB-1 @bob"  # (the API trims the ends of a description, as it always did)
        self.ok(self.client("alice").patch("/api/tasks/WEB-1", {"description": source}))
        c = self.ok(self.client("bob").post("/api/tasks/WEB-1/comments", {"body": "**hi** @carol"}), 201)
        self.assertEqual(self.ok(self.client("vera").get("/api/tasks/WEB-1"))["description"], source)
        self.assertEqual(self.ok(self.client("vera").get("/api/tasks/WEB-1/comments"))["items"][0]["body"], "**hi** @carol")
        csv = self.client("alice").get("/api/projects/WEB/export.csv").text
        self.assertIn("**two**", csv)
        self.assertEqual(c["body"], "**hi** @carol")

    def test_the_whole_response_is_json_and_small(self):
        r = self.render(["# t\n" + "- [ ] item\n" * 500])
        self.assertEqual(r.status, 200)
        self.assertLess(len(r.body), 200_000)


class TemplateTests(ApiTestCase):
    def items(self, user="vera"):
        return self.ok(self.client(user).get("/api/markdown/templates"))["items"]

    def test_needs_a_token_and_every_role_may_read_them(self):
        self.assertEqual(self.client().get("/api/markdown/templates").status, 401)
        for user in ("vera", "bob", "alice", "admin"):
            self.assertEqual(self.client(user).get("/api/markdown/templates").status, 200, user)

    def test_shape_order_and_uniqueness(self):
        items = self.items()
        self.assertEqual([t["id"] for t in items], ["bug-report", "user-story", "definition-of-done", "meeting-notes", "decision-record", "risk-register"])
        self.assertEqual(len({t["title"].lower() for t in items}), len(items))
        for t in items:
            self.assertEqual(sorted(t), ["body", "description", "id", "title"])
            self.assertRegex(t["id"], r"^[a-z0-9-]+$")
            self.assertTrue(t["title"] and 0 < len(t["description"]) <= 80, t["id"])
            self.assertTrue(t["body"].endswith("\n"), t["id"])
            self.assertLess(len(t["body"]), 3000, t["id"])

    def test_every_template_renders_cleanly_and_has_blanks_to_fill_in(self):
        for t in self.items():
            self.assertGreaterEqual(t["body"].count(md.PLACEHOLDER), 1, t["id"] + " has no blank to fill in")
            self.assertNotRegex(t["body"], r"[{}]", t["id"] + " has an unfilled {placeholder}")
            tree = self.ok(self.client("vera").post("/api/markdown/render", {"texts": [t["body"]]}))["items"][0]["blocks"]
            self.assertTrue(tree, t["id"])
            nodes = [n["t"] for n in walk_inlines(tree)]
            self.assertNotIn("ref", nodes, t["id"] + " links a real task")  # a template must never point at somebody's task
            self.assertNotIn("mention", nodes, t["id"] + " mentions a real person")
            self.assertNotIn("a", nodes, t["id"])

    def test_the_blank_is_the_single_character_the_editor_looks_for(self):
        self.assertEqual(md.PLACEHOLDER, "\u2026")
        self.assertEqual(md.PLACEHOLDER, "\N{HORIZONTAL ELLIPSIS}")
        for t in md.TEMPLATES:
            self.assertNotIn("...", t["body"], t["id"])  # three dots would not be found by the Tab key

    def test_the_date_is_todays_date_in_the_organisation(self):
        notes = next(t for t in self.items() if t["id"] == "meeting-notes")
        self.assertIn("**Date:** 2026-10-16", notes["body"])  # the fixed clock of these tests
        self.assertEqual([t["id"] for t in md.TEMPLATES if "{today}" in t["body"]], ["meeting-notes"])
        from datetime import date

        self.assertIn("2031-01-02", next(t for t in md.templates(date(2031, 1, 2)) if t["id"] == "meeting-notes")["body"])
        self.assertIn("{today}", next(t for t in md.TEMPLATES if t["id"] == "meeting-notes")["body"])  # the constants themselves are never changed

    def test_the_structure_of_each_template(self):
        by_id = {t["id"]: md.render_one(t["body"]) for t in self.items()}
        headings = lambda tree: [b for b in tree if b["t"] == "h"]  # noqa: E731
        self.assertEqual(len(headings(by_id["bug-report"])), 5)
        self.assertIn("ol", [b["t"] for b in by_id["bug-report"]])
        story = by_id["user-story"]
        self.assertEqual(story[0]["t"], "p")
        self.assertEqual([n["t"] for n in story[0]["c"] if n["t"] == "b"], ["b", "b", "b"])
        done = next(b for b in by_id["definition-of-done"] if b["t"] == "ul")
        self.assertTrue(all(i["task"] is False for i in done["items"]))  # a checklist to tick, nothing pre-ticked
        decision = next(b for b in by_id["decision-record"] if b["t"] == "table")
        self.assertEqual((len(decision["head"]), len(decision["rows"])), (3, 2))
        risk = by_id["risk-register"][0]
        self.assertEqual((risk["t"], len(risk["head"]), len(risk["rows"])), ("table", 5, 1))

    def test_a_template_fits_in_a_description_and_a_comment(self):
        self.make_project("WEB", members=("bob",))
        for t in self.items():
            task = self.ok(self.client("alice").post("/api/projects/WEB/tasks", {"title": "T " + t["id"], "description": t["body"]}), 201)
            self.assertEqual(task["description"], t["body"].strip())
            self.ok(self.client("alice").post("/api/tasks/%s/comments" % task["key"], {"body": t["body"]}), 201)



def kinds(nodes):  # noqa: F811 - the module-level helper again, for the served tests above
    return [n["t"] for n in nodes]


if __name__ == "__main__":
    unittest.main()
