"""The help center: article parsing, safe links, live variables, search, the health calculator, and the shipped content."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ApiTestCase

from zylker_pm.domain import MAX_TASK_DEPTH, PROJECT_STATUSES, ROLES, STATUSES
from zylker_pm.errors import ValidationError
from zylker_pm.services import csvio, helpdocs, reports

FRONT = "---\ntitle: %(title)s\nsummary: A summary\ntopic: Test\naudience: viewer\norder: %(order)s\n%(extra)s---\n"


def article(title="One", body="## Heading\n\nText.\n", order=1, extra=""):
    return FRONT % {"title": title, "order": order, "extra": extra} + body


def write_dir(files):
    tmp = tempfile.TemporaryDirectory()
    for name, text in files.items():
        (Path(tmp.name) / name).write_text(text, encoding="utf-8")
    return tmp


def kinds(nodes):
    return [n["t"] for n in nodes]


class InlineTests(unittest.TestCase):
    def test_code_bold_italic_and_links(self):
        nodes = helpdocs.parse_inline("a `code` and **bold `x`** and *it* and [t](help:slug#sec) [u](#/team) [v](https://example.com/a?b=1)")
        self.assertEqual(kinds(nodes), ["text", "code", "text", "b", "text", "i", "text", "a", "text", "a", "text", "a"])
        self.assertEqual(kinds(nodes[3]["c"]), ["text", "code"])  # bold may hold code
        self.assertEqual([(n["kind"], n["href"]) for n in nodes if n["t"] == "a"], [("help", "slug#sec"), ("app", "#/team"), ("ext", "https://example.com/a?b=1")])

    def test_markup_and_scripts_stay_text(self):
        for raw in ('<script>alert(1)</script>', '<img src=x onerror=alert(1)>', '&lt;b&gt;', '<a href="javascript:x">y</a>'):
            nodes = helpdocs.parse_inline(raw)
            self.assertEqual(nodes, [{"t": "text", "s": raw}])

    def test_only_three_kinds_of_link_are_allowed(self):
        for bad in ("javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,x", "//evil.example/x", "/relative", "relative.html", "ftp://x.example/y",
                    "http://", "https://x.example/<b>", "help:Bad_Slug", "help:", "mailto:a@b.c", "#plain"):
            with self.assertRaises(ValueError, msg=bad):
                helpdocs.parse_inline("[x](%s)" % bad)

    def test_a_target_with_a_space_is_not_a_link_at_all(self):
        self.assertEqual(helpdocs.parse_inline("[x](#/a b)"), [{"t": "text", "s": "[x](#/a b)"}])

    def test_a_lone_asterisk_or_a_sum_is_not_italic(self):
        for raw in ("2 * 3 * 4", "a*b*c", "price: *", "**"):
            self.assertNotIn("i", kinds(helpdocs.parse_inline(raw)), raw)

    def test_plain_text_of_nested_nodes(self):
        self.assertEqual(helpdocs.plain(helpdocs.parse_inline("a **b `c`** [d](#/x)")), "a b c d")


class BlockTests(unittest.TestCase):
    def test_every_block_kind(self):
        blocks, toc = helpdocs.parse_blocks(
            "## Top\n\nPara line one\nline two\n\n- a\n  more\n- b\n\n1. x\n2. y\n\n| A | B |\n|---|---|\n| 1 | `x\\|y` |\n\n"
            "> **Warning:** careful\n> second line\n\n> plain quote\n\n{{workflow}}\n\n```bash\n## not a heading | not a table\n- not a list\n```\n\n### Sub\n"
        )
        self.assertEqual([b["t"] for b in blocks], ["h", "p", "ul", "ol", "table", "callout", "callout", "widget", "code", "h"])
        self.assertEqual(helpdocs.plain(blocks[1]["c"]), "Para line one line two")
        self.assertEqual(len(blocks[2]["items"]), 2)
        self.assertEqual(helpdocs.plain(blocks[2]["items"][0]), "a more")  # an indented line continues the item
        self.assertEqual(helpdocs.plain(blocks[4]["rows"][0][1]), "x|y")  # an escaped pipe stays in the cell
        self.assertEqual((blocks[5]["kind"], helpdocs.plain(blocks[5]["c"])), ("warning", "careful second line"))
        self.assertEqual(blocks[6]["kind"], "note")  # an unlabelled quote is a note
        self.assertEqual(blocks[8]["text"], "## not a heading | not a table\n- not a list")  # fenced code is verbatim
        self.assertEqual(toc, [{"id": "top", "text": "Top", "level": 2}, {"id": "sub", "text": "Sub", "level": 3}])

    def test_heading_ids_are_unique_and_url_safe(self):
        _, toc = helpdocs.parse_blocks("## Same\n\n## Same\n\n## Same!\n\n## ***\n")
        self.assertEqual([t["id"] for t in toc], ["same", "same-2", "same-3", "section"])
        for t in toc:
            self.assertRegex(t["id"], r"^[a-z0-9-]+$")

    def test_things_the_subset_does_not_allow_are_errors_not_surprises(self):
        for bad, why in (
            ("# Title\n", "h1"),
            ("#### Deep\n", "h4"),
            ("```\nnever closed\n", "fence"),
            ("{{nope}}\n", "widget"),
            ("| A | B |\n| 1 | 2 |\n", "table without separator"),
            ("| A | B |\n|---|---|\n| 1 |\n", "ragged table"),
            ("- a\n1. b\n", "mixed list"),
        ):
            with self.assertRaises(ValueError, msg=why):
                helpdocs.parse_blocks(bad)

    def test_empty_input(self):
        self.assertEqual(helpdocs.parse_blocks("\n\n  \n"), ([], []))


class VariableTests(unittest.TestCase):
    def test_known_and_unknown(self):
        self.assertEqual(helpdocs.substitute("a [[x]] b [[x]]", {"x": "1"}), "a 1 b 1")
        with self.assertRaisesRegex(ValueError, "unknown help variable"):
            helpdocs.substitute("[[nope]]", {})

    def test_values_come_from_the_code(self):
        v = helpdocs.variables()
        self.assertEqual(v["max_task_depth"], str(MAX_TASK_DEPTH))
        self.assertEqual(v["import_row_limit"], "{:,}".format(csvio.MAX_IMPORT_ROWS))
        with mock.patch.object(reports, "OVERDUE_SHARE", 0.4), mock.patch.object(reports, "BEHIND_POINTS", 9):
            changed = helpdocs.variables()
        self.assertEqual((changed["overdue_share"], changed["behind_points"]), ("40%", "9"))

    def test_an_article_quotes_the_value_in_force_when_it_is_loaded(self):
        with mock.patch.object(reports, "OVERDUE_SHARE", 0.5):
            health = next(a for a in helpdocs.load_articles() if a["slug"] == "health")
        text = " ".join(helpdocs.block_text(b) for b in health["blocks"])
        self.assertIn("at least 50% of open tasks are overdue", text)


class FrontMatterTests(unittest.TestCase):
    def parse(self, raw):
        return helpdocs.parse_article("a", raw, {})

    def test_good_article(self):
        a = self.parse(article(extra="contexts: board, list\nrelated: other\n"))
        self.assertEqual((a["title"], a["order"], a["contexts"], a["related"], a["audience"]), ("One", 1, ["board", "list"], ["other"], "viewer"))
        self.assertGreaterEqual(a["minutes"], 1)

    def test_every_kind_of_mistake_is_named(self):
        cases = {
            "no front matter": "## Just a body\n",
            "never closed": "---\ntitle: x\n## body\n",
            "unknown key": article(extra="colour: red\n"),
            "no colon": article(extra="oops\n"),
            "missing title": article().replace("title: One\n", ""),
            "bad audience": article().replace("audience: viewer", "audience: boss"),
            "bad order": article(order="soon"),
            "bad context": article(extra="contexts: nowhere\n"),
            "long summary": article().replace("A summary", "x" * 161),
        }
        for why, raw in cases.items():
            with self.assertRaises(ValueError, msg=why):
                self.parse(raw)

    def test_a_colon_in_the_title_is_fine(self):
        self.assertEqual(self.parse(article(title="Reports: burndown")).get("title"), "Reports: burndown")


class CollectionTests(unittest.TestCase):
    def load(self, files):
        with write_dir(files) as d:
            return helpdocs.load_articles(d, {})

    def test_order_then_slug(self):
        got = self.load({"b.md": article("B", order=2), "a.md": article("A", order=2), "c.md": article("C", order=1)})
        self.assertEqual([a["slug"] for a in got], ["c", "a", "b"])

    def test_cross_references_are_checked(self):
        ok = {"a.md": article("A", "## Intro\n\nsee [b](help:b#there)\n", extra="related: b\n"), "b.md": article("B", "## There\n\nx\n", order=2)}
        self.assertEqual(len(self.load(ok)), 2)
        for name, files in {
            "related to nothing": {"a.md": article("A", extra="related: ghost\n")},
            "related to itself": {"a.md": article("A", extra="related: a\n")},
            "link to nothing": {"a.md": article("A", "text [x](help:ghost)\n")},
            "link to a missing section": {"a.md": article("A", "text [x](help:b#nope)\n"), "b.md": article("B", order=2)},
            "same title twice": {"a.md": article("Same"), "b.md": article("same", order=2)},
            "bad file name": {"Bad Name.md": article("A")},
        }.items():
            with self.assertRaises(ValueError, msg=name):
                self.load(files)

    def test_the_error_names_the_file(self):
        with self.assertRaisesRegex(ValueError, r"^broken\.md: "):
            self.load({"broken.md": "no front matter"})

    def test_listing_filters(self):
        pool = self.load({
            "a.md": article("A", order=1, extra="contexts: board\n"),
            "b.md": article("B", order=2, extra="contexts: board, list\n").replace("audience: viewer", "audience: manager"),
            "c.md": article("C", order=3),
        })
        self.assertEqual([a["slug"] for a in helpdocs.listing("member", "board", pool=pool)], ["a", "b"])
        self.assertEqual([a["slug"] for a in helpdocs.listing("member", "board", True, pool=pool)], ["a"])
        self.assertEqual([a["slug"] for a in helpdocs.listing("admin", None, True, pool=pool)], ["a", "b", "c"])
        with self.assertRaises(ValidationError):
            helpdocs.listing("admin", "nowhere", pool=pool)


class SearchTests(unittest.TestCase):
    def pool(self):
        files = {
            "title.md": article("Milestones explained", "## Intro\n\nNothing relevant here.\n", order=1),
            "heading.md": article("Other", "## All about milestones\n\nSome text.\n", order=2),
            "summary.md": article("Third", "## Intro\n\nBody.\n", order=3).replace("A summary", "Covers milestones briefly"),
            "body.md": article("Fourth", "## Intro\n\nThis paragraph mentions a milestone once, in passing.\n", order=4),
            "none.md": article("Fifth", "## Intro\n\nNothing at all.\n", order=5),
        }
        with write_dir(files) as d:
            return helpdocs.load_articles(d, {})

    def test_title_beats_heading_beats_summary_beats_body(self):
        hits = helpdocs.search("milestones", self.pool())
        self.assertEqual([h["slug"] for h in hits], ["title", "heading", "summary", "body"])
        scores = [h["score"] for h in hits]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_a_word_matches_the_start_of_words_and_every_word_must_match(self):
        pool = self.pool()
        self.assertEqual({h["slug"] for h in helpdocs.search("mile", pool)}, {"title", "heading", "summary", "body"})
        self.assertEqual([h["slug"] for h in helpdocs.search("milestone passing", pool)], ["body"])
        self.assertEqual(helpdocs.search("milestone zebra", pool), [])
        self.assertEqual(helpdocs.search("ilestone", pool), [])  # the start of a word, not the middle

    def test_case_punctuation_and_regex_characters_are_harmless(self):
        pool = self.pool()
        self.assertEqual(len(helpdocs.search("MILESTONES!", pool)), 4)
        for nasty in ("(", "[a", "a.*", "\\", "c++", "%", "' OR 1=1 --", "\u00e9\u00e8", "x" * 500):
            helpdocs.search(nasty, pool)
        self.assertEqual(helpdocs.search("   ", pool), [])
        self.assertEqual(helpdocs.search("!!!", pool), [])

    def test_the_snippet_highlights_hits_and_points_to_the_section(self):
        hit = next(h for h in helpdocs.search("milestone", self.pool()) if h["slug"] == "body")
        self.assertEqual("".join(p["s"] for p in hit["snippet"]).count("milestone"), 1)
        self.assertEqual([p["s"] for p in hit["snippet"] if p["hit"]], ["milestone"])
        self.assertEqual(hit["section"], "intro")

    def test_a_long_paragraph_is_cut_around_the_hit_with_ellipses(self):
        body = "## S\n\n" + "filler " * 60 + "needle " + "filler " * 60 + "\n"
        with write_dir({"a.md": article("A", body)}) as d:
            pool = helpdocs.load_articles(d, {})
        parts = helpdocs.search("needle", pool)[0]["snippet"]
        text = "".join(p["s"] for p in parts)
        self.assertTrue(text.startswith("\u2026") and text.endswith("\u2026"))
        self.assertLess(len(text), 220)
        self.assertEqual([p["s"] for p in parts if p["hit"]], ["needle"])

    def test_only_the_first_eight_words_count(self):
        self.assertEqual(len(helpdocs.words_of("a b c d e f g h i j")), 8)

    def test_a_plural_finds_its_singular_and_back(self):
        self.assertEqual(helpdocs.words_of("milestones dependencies tasks status class bus"), ["milestone", "dependenc", "task", "statu", "class", "bus"])
        with write_dir({"a.md": article("Dependency basics", "## Intro\n\nA task can wait for another task.\n")}) as d:
            pool = helpdocs.load_articles(d, {})
        for q in ("dependencies", "dependency", "tasks", "task"):
            self.assertEqual([h["slug"] for h in helpdocs.search(q, pool)], ["a"], q)


class HealthCheckTests(unittest.TestCase):
    TODAY = __import__("datetime").date(2026, 10, 16)

    def run_check(self, **over):
        values = {name: default for name, default, _, _ in helpdocs.HEALTH_INPUTS}
        values.update(over)
        return helpdocs.health_check(values, self.TODAY)

    def test_the_defaults_are_on_track(self):
        r = self.run_check()
        self.assertEqual((r["status"], r["reasons"], r["elapsed_pct"]), ("on_track", [], 40))

    def test_it_runs_the_real_rules(self):
        self.assertEqual(self.run_check(overdue=1)["status"], "at_risk")
        self.assertEqual(self.run_check(overdue=5)["status"], "off_track")  # 5 of 20 is the threshold
        self.assertEqual(self.run_check(overdue=1, critical_overdue=1)["status"], "off_track")
        self.assertEqual(self.run_check(flagged_blocked=5)["status"], "at_risk")
        self.assertEqual(self.run_check(waiting_late=1)["status"], "at_risk")
        self.assertEqual(self.run_check(progress=20)["status"], "at_risk")  # 40% of the time, 20% done
        self.assertEqual(self.run_check(days_left=10, length_days=100, progress=65)["status"], "at_risk")
        self.assertEqual(self.run_check(days_left=-1)["status"], "off_track")
        self.assertIn("passed", " ".join(self.run_check(days_left=-1)["reasons"]))

    def test_the_boundaries_follow_the_constants(self):
        with mock.patch.object(reports, "OVERDUE_SHARE", 0.5):
            self.assertEqual(self.run_check(overdue=5)["status"], "at_risk")
            self.assertEqual(self.run_check(overdue=10)["status"], "off_track")

    def test_a_project_that_has_not_started_has_no_elapsed_share(self):
        self.assertIsNone(self.run_check(days_left=200, length_days=100)["elapsed_pct"])
        self.assertIsNone(self.run_check(days_left=-5)["elapsed_pct"])

    def test_impossible_combinations_are_refused_with_every_problem_named(self):
        with self.assertRaises(ValidationError) as ctx:
            self.run_check(open=5, overdue=6, flagged_blocked=9, critical_overdue=7)
        self.assertEqual(sorted(ctx.exception.details), ["critical_overdue", "flagged_blocked", "overdue"])


class ShippedContentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.articles = helpdocs.load_articles()
        cls.by_slug = {a["slug"]: a for a in cls.articles}

    def text(self, slug):
        return " ".join(helpdocs.block_text(b) for b in self.by_slug[slug]["blocks"])

    def test_the_articles_load_and_are_well_formed(self):
        self.assertGreaterEqual(len(self.articles), 15)
        for a in self.articles:
            self.assertTrue(a["toc"], a["slug"] + " has no headings")
            self.assertGreaterEqual(a["words"], 60, a["slug"] + " is too thin to help anyone")
            self.assertLessEqual(len(a["summary"]), 160, a["slug"])
            self.assertNotIn("[[", self.text(a["slug"]), a["slug"] + " has an unfilled variable")
            self.assertEqual(len({t["id"] for t in a["toc"]}), len(a["toc"]), a["slug"])

    def test_every_page_of_the_app_has_help_written_for_it(self):
        covered = {c for a in self.articles for c in a["contexts"]}
        self.assertEqual(sorted(set(helpdocs.CONTEXTS) - covered), [], "a page with no help article")

    def test_the_shipped_files_are_in_the_package_data(self):
        self.assertEqual(helpdocs.HELP_DIR.name, "help")
        self.assertEqual(sorted(p.stem for p in helpdocs.HELP_DIR.glob("*.md")), sorted(self.by_slug))
        self.assertIn('"help/*.md"', (Path(helpdocs.__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8"))

    def test_the_roles_article_names_every_role_and_the_projects_article_every_status(self):
        roles = self.text("roles").lower()
        for role in ROLES:
            self.assertIn(role, roles)
        projects = self.text("projects").lower()
        for status in PROJECT_STATUSES:
            self.assertIn(status.replace("_", " "), projects)

    def test_numbers_quoted_in_the_text_are_the_numbers_in_the_code(self):
        self.assertIn("up to %d levels" % MAX_TASK_DEPTH, self.text("tasks"))
        self.assertIn("{:,} rows".format(csvio.MAX_IMPORT_ROWS), self.text("csv"))
        health = self.text("health")
        for share in (reports.OVERDUE_SHARE, reports.BLOCKED_SHARE):
            self.assertIn("%d%%" % round(share * 100), health)
        self.assertIn("%d points" % reports.BEHIND_POINTS, health)
        self.assertIn("%d days" % reports.DUE_SOON_DAYS, health)

    def test_every_column_header_the_csv_article_promises_is_really_accepted(self):
        table = next(b for b in self.by_slug["csv"]["blocks"] if b["t"] == "table" and helpdocs.plain(b["head"][0]) == "Field")
        promised = []
        for row in table["rows"]:
            promised += [n["s"] for n in row[1] if n["t"] == "code"]
        self.assertGreater(len(promised), 15)
        self.assertEqual([h for h in promised if h.lower() not in csvio.HEADER_ALIASES], [])

    def test_the_workflow_and_health_articles_carry_their_live_widgets(self):
        for slug, widget in (("workflow", "workflow"), ("health", "health-check")):
            self.assertIn(widget, [b["name"] for b in self.by_slug[slug]["blocks"] if b["t"] == "widget"])

    def test_the_cliq_article_names_the_real_settings(self):
        text = self.text("cliq")
        for name in ("ZYLKER_CLIQ_ENDPOINT", "ZYLKER_CLIQ_BOT_UNIQUE_NAME", "ZYLKER_PUBLIC_URL"):
            self.assertIn(name, text)
        config = (Path(helpdocs.__file__).resolve().parents[1] / "config.py").read_text(encoding="utf-8")
        for name in ("CLIQ_ENDPOINT", "CLIQ_BOT_UNIQUE_NAME", "PUBLIC_URL"):
            self.assertIn('get("%s")' % name, config)

    def test_the_status_names_in_the_workflow_article_are_the_apps_labels(self):
        text = self.text("workflow")
        for label in ("To do", "In progress", "In review", "Done", "Blocked", "Cancelled"):
            self.assertIn(label, text)
        self.assertEqual(len(STATUSES), 6)


class ServedTests(ApiTestCase):
    def test_every_help_endpoint_needs_a_token_and_every_role_may_read_it(self):
        for path in ("/api/help", "/api/help/roles", "/api/help/tools/health-check"):
            self.assertEqual(self.client().get(path).status, 401, path)
            for user in ("vera", "bob", "alice", "admin"):
                self.assertEqual(self.client(user).get(path).status, 200, (path, user))

    def test_listing_topics_order_and_shape(self):
        body = self.ok(self.client("vera").get("/api/help"))
        self.assertEqual(len(body["items"]), len(helpdocs.articles()))
        self.assertEqual(body["topics"][0], "Basics")
        self.assertEqual(body["query"], "")
        self.assertEqual(body["contexts"], list(helpdocs.CONTEXTS))
        first = body["items"][0]
        self.assertEqual(sorted(first), ["audience", "contexts", "minutes", "slug", "summary", "title", "topic"])  # no bodies in a listing
        self.assertEqual([i["slug"] for i in body["items"]], [a["slug"] for a in helpdocs.articles()])

    def test_context_and_audience_filters(self):
        board = self.ok(self.client("vera").get("/api/help", query={"context": "board"}))
        self.assertTrue(board["items"] and all("board" in i["contexts"] for i in board["items"]))
        mine = self.ok(self.client("vera").get("/api/help", query={"audience": "me"}))["items"]
        self.assertTrue(mine and all(i["audience"] == "viewer" for i in mine))
        admin = self.ok(self.client("admin").get("/api/help", query={"audience": "me"}))["items"]
        self.assertEqual(len(admin), len(helpdocs.articles()))
        self.assertEqual(self.client("vera").get("/api/help", query={"context": "nowhere"}).status, 422)
        self.assertEqual(self.client("vera").get("/api/help", query={"audience": "everyone"}).status, 422)

    def test_search_returns_snippets_and_respects_the_role_filter(self):
        body = self.ok(self.client("vera").get("/api/help", query={"q": "capacity"}))
        self.assertEqual(body["items"][0]["slug"], "workload")
        top = body["items"][0]
        self.assertTrue(any(p["hit"] for p in top["snippet"]))
        self.assertIn("score", top)
        mine = self.ok(self.client("vera").get("/api/help", query={"q": "import", "audience": "me"}))["items"]
        self.assertNotIn("csv", [i["slug"] for i in mine])  # written for managers
        self.assertIn("csv", [i["slug"] for i in self.ok(self.client("alice").get("/api/help", query={"q": "import", "audience": "me"}))["items"]])
        self.assertEqual(self.ok(self.client("vera").get("/api/help", query={"q": "zzzzqqqq"}))["items"], [])
        self.assertEqual(self.client("vera").get("/api/help", query={"q": "x" * 201}).status, 422)

    def test_an_article_comes_with_navigation(self):
        a = self.ok(self.client("vera").get("/api/help/workflow"))
        self.assertEqual(a["slug"], "workflow")
        self.assertTrue(a["blocks"] and a["toc"])
        self.assertEqual([r["slug"] for r in a["related"]], ["dependencies", "tasks"])
        self.assertEqual((a["prev"]["slug"], a["next"]["slug"]), ("tasks", "dependencies"))
        first = self.ok(self.client("vera").get("/api/help/getting-started"))
        self.assertIsNone(first["prev"])
        json.dumps(a)

    def test_unknown_and_odd_slugs_are_404s(self):
        for slug in ("nope", "..", "%2e%2e", "workflow%2f..%2f..%2fetc", "WORKFLOW", "a" * 500):
            r = self.client("vera").get("/api/help/" + slug)
            self.assertEqual(r.status, 404, slug)
        self.assertEqual(self.client("vera").get("/api/help/nope").error_code, "help_article_not_found")

    def test_the_health_calculator_endpoint(self):
        c = self.client("vera")
        r = self.ok(c.get("/api/help/tools/health-check"))
        self.assertEqual((r["status"], r["inputs"]["open"]), ("on_track", 20))
        r = self.ok(c.get("/api/help/tools/health-check", query={"open": 10, "overdue": 3}))
        self.assertEqual((r["status"], r["reasons"]), ("off_track", ["3 of 10 open tasks are overdue"]))
        bad = c.get("/api/help/tools/health-check", query={"open": 10, "overdue": 30})
        self.assertEqual((bad.status, bad.error_code), (422, "validation_error"))
        self.assertIn("overdue", bad.json["error"]["details"])
        for query in ({"open": 0}, {"open": "ten"}, {"progress": 101}, {"days_left": 99999}, {"length_days": 0}):
            self.assertEqual(c.get("/api/help/tools/health-check", query=query).status, 422, query)

    def test_the_calculator_agrees_with_a_real_project(self):
        """The same numbers on a real project give the same answer as the calculator."""
        self.make_project("WEB", members=("bob",), start_date="2026-09-16", due_date="2026-11-15")  # 30 of 60 days gone on 16 Oct
        for i in range(8):
            self.make_task("WEB", "T%d" % i, assignee="bob", due_date="2026-10-01" if i < 3 else "2026-11-01")
        summary = self.ok(self.client("alice").get("/api/projects/WEB/summary"))
        real, m = summary["health"], summary["metrics"]
        calc = self.ok(self.client("alice").get("/api/help/tools/health-check", query={
            "open": m["open"], "overdue": m["overdue"], "critical_overdue": 0, "flagged_blocked": m["flagged_blocked"],
            "waiting_late": m["delayed_by_blockers"], "progress": int(summary["progress"]["tasks_pct"]), "length_days": 60, "days_left": 30,
        }))
        self.assertEqual((calc["status"], calc["reasons"]), (real["status"], real["reasons"]))

    def test_meta_lists_the_statuses_that_need_closed_blockers(self):
        meta = self.ok(self.client("vera").get("/api/meta"))
        self.assertEqual(meta["blocker_gated_statuses"], ["in_progress", "in_review", "done"])
        self.assertTrue(set(meta["blocker_gated_statuses"]) <= set(meta["statuses"]))


class HealthRefactorTests(unittest.TestCase):
    def test_the_named_thresholds_are_the_documented_ones(self):
        self.assertEqual((reports.OVERDUE_SHARE, reports.BLOCKED_SHARE, reports.BEHIND_POINTS, reports.DUE_SOON_DAYS, reports.DUE_SOON_PROGRESS), (0.25, 0.25, 15, 14, 70))


if __name__ == "__main__":
    unittest.main()
