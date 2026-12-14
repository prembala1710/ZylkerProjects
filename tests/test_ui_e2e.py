"""Browser end-to-end tests (Playwright + Chromium). Skipped automatically when unavailable.

They run the real threaded server against the demo dataset and drive the actual UI, failing on any
console error / CSP violation / uncaught exception, and on stray "null" / "undefined" / "NaN" text.
"""

import json
import os
import re
import shutil
import tempfile
import threading
import unittest
import urllib.request

sys_path_fix = os.path.dirname(os.path.abspath(__file__))
import sys  # noqa: E402

sys.path.insert(0, os.path.dirname(sys_path_fix))

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None

from zylker_pm.app import App  # noqa: E402
from zylker_pm.cli import make_threaded_server  # noqa: E402
from zylker_pm.config import Config  # noqa: E402
from zylker_pm.db import init_db  # noqa: E402
from zylker_pm.seed import seed_demo  # noqa: E402
from zylker_pm.services import users  # noqa: E402

JUNK = re.compile(r"\bnull\b|\bundefined\b|\bNaN\b|\[object")


def setUpModule():
    global PW, BROWSER, SERVER, BASE, TOKENS, TMP
    if sync_playwright is None:
        raise unittest.SkipTest("playwright is not installed")
    PW = sync_playwright().start()
    try:
        BROWSER = PW.chromium.launch()
    except Exception as exc:  # no browser binary
        PW.stop()
        raise unittest.SkipTest("chromium unavailable: %s" % str(exc)[:80]) from None
    logging_off()
    TMP = tempfile.mkdtemp()
    cfg = Config(db_path=os.path.join(TMP, "e2e.db"))
    init_db(cfg.db_path)
    app = App(cfg)
    with app.session() as ctx:
        _, admin = users.create_user(ctx, {"username": "prem", "display_name": "Prem B", "role": "admin"})
    TOKENS = {"prem": admin, **seed_demo(app)}
    SERVER = make_threaded_server(app, "127.0.0.1", 0)
    BASE = "http://127.0.0.1:%d" % SERVER.server_port
    threading.Thread(target=SERVER.serve_forever, daemon=True).start()


def tearDownModule():
    if sync_playwright is None or "SERVER" not in globals():
        return
    SERVER.shutdown()
    SERVER.server_close()
    BROWSER.close()
    PW.stop()
    shutil.rmtree(TMP, True)


def logging_off():
    import logging

    logging.getLogger("zylker.access").setLevel(logging.ERROR)


def api(token, method, path, body=None):
    req = urllib.request.Request(BASE + "/api" + path, method=method, data=json.dumps(body).encode() if body is not None else None)
    req.add_header("Authorization", "Bearer " + token)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


class UiCase(unittest.TestCase):
    viewport = {"width": 1360, "height": 900}

    def setUp(self):
        self.problems = []
        self.contexts = []

    def tearDown(self):
        for c in self.contexts:
            c.close()
        self.assertEqual(self.problems, [], "browser reported problems")

    def open(self, user=None, hash_="#/dashboard", viewport=None, **ctx_args):
        context = BROWSER.new_context(viewport=viewport or self.viewport, **ctx_args)
        self.contexts.append(context)
        if user:
            context.add_init_script("sessionStorage.setItem('zpm_token', %s)" % json.dumps(TOKENS[user]))
        page = context.new_page()
        # Chromium logs "Failed to load resource" for every non-2xx reply, including the 401/409 answers that
        # negative tests provoke on purpose. Those are asserted through the UI; real problems are CSP
        # violations, script errors, uncaught exceptions and any 5xx.
        def on_console(m):
            if m.type in ("error", "warning") and not m.text.startswith("Failed to load resource"):
                self.problems.append("console.%s: %s" % (m.type, m.text))

        page.on("console", on_console)
        page.on("pageerror", lambda e: self.problems.append("pageerror: %s" % e))
        page.on("response", lambda r: self.problems.append("HTTP %d from %s" % (r.status, r.url)) if r.status >= 500 else None)
        page.goto(BASE + "/" + hash_)
        if user:
            page.wait_for_selector(".content")
        return page

    def settle(self, page):
        page.wait_for_load_state("networkidle")

    def assert_clean_text(self, page, where):
        text = page.inner_text("body")
        match = JUNK.search(text)
        self.assertIsNone(match, "stray %r on %s" % (match and match.group(), where))


class LoginTests(UiCase):
    def test_wrong_token_then_right_token_then_sign_out(self):
        page = self.open()
        page.fill("#token-input", "zpm_definitely-wrong")
        page.click("button[type=submit]")
        expect(page.locator(".error-text")).to_have_text("That token was not recognised.")
        page.fill("#token-input", TOKENS["alice"])
        page.click("button[type=submit]")
        expect(page.locator(".kpi").first).to_be_visible()
        expect(page.locator(".topbar")).to_contain_text("Alice Morgan")
        page.reload()  # the session survives a reload (sessionStorage)
        expect(page.locator(".kpi").first).to_be_visible()
        page.click("text=Sign out")
        expect(page.locator("#token-input")).to_be_visible()
        page.reload()
        expect(page.locator("#token-input")).to_be_visible()  # and signing out really forgot the token

    def test_a_revoked_token_returns_to_the_login_screen_with_an_explanation(self):
        status, created = api(TOKENS["prem"], "POST", "/users", {"username": "temp1", "display_name": "Temp One"})
        self.assertEqual(status, 201)
        page = self.open()
        page.evaluate("t => sessionStorage.setItem('zpm_token', t)", created["token"])
        page.reload()
        expect(page.locator(".kpi").first).to_be_visible()
        uid = created["user"]["id"]
        api(TOKENS["prem"], "PATCH", "/users/%d" % uid, {"active": False})
        page.evaluate("location.hash = '#/mine'")
        expect(page.locator(".error-text")).to_contain_text("session has ended")


class PageTests(UiCase):
    def test_every_page_renders_cleanly_for_an_admin(self):
        page = self.open("prem")
        routes = ["#/dashboard", "#/mine", "#/team", "#/users"]
        for key in ("WEB", "APP", "INT"):
            routes += ["#/p/%s/%s" % (key, tab) for tab in ("board", "list", "timeline", "milestones", "reports", "activity", "settings")]
        for r in routes:
            page.evaluate("h => location.hash = h", r)
            self.settle(page)
            expect(page.locator("#view h1").first).to_be_visible()
            self.assert_clean_text(page, r)

    def test_manager_pages_hide_admin_features_and_show_no_stray_text(self):
        # Regression: Element.append(null) used to print the word "null" on pages with optional blocks.
        page = self.open("alice", "#/p/WEB/settings")
        self.settle(page)
        self.assert_clean_text(page, "settings (manager)")
        expect(page.get_by_text("Danger zone")).to_have_count(0)
        expect(page.get_by_text("Users & access")).to_have_count(0)
        expect(page.get_by_text("Import tasks from CSV")).to_be_visible()
        page.evaluate("location.hash = '#/p/WEB/reports'")
        expect(page.locator("svg.chart").first).to_be_visible()
        self.assert_clean_text(page, "reports (manager)")
        page.evaluate("location.hash = '#/p/WEB/board'")
        page.get_by_text("Homepage layout").click()
        expect(page.locator(".modal")).to_be_visible()
        self.settle(page)
        self.assert_clean_text(page, "task dialog")

    def test_dashboard_tells_the_demo_story(self):
        page = self.open("alice")
        rows = page.locator("table.table tbody tr")
        expect(rows).to_have_count(3)
        expect(rows.nth(0)).to_contain_text("Mobile App v2")
        expect(rows.nth(0)).to_contain_text("Off track")
        expect(rows.nth(1)).to_contain_text("At risk")
        expect(rows.nth(2)).to_contain_text("On track")
        expect(page.get_by_text("Needs attention")).to_be_visible()
        expect(page.locator(".util-cell .overdue-text")).to_contain_text("43h / 40h")  # carol is overallocated

    def test_deep_link_to_a_task_opens_its_dialog_over_the_project(self):
        page = self.open("alice", "#/t/WEB-5")
        expect(page.locator(".modal")).to_contain_text("WEB-5")
        expect(page.locator(".modal .title-input")).to_have_value("Homepage layout")
        expect(page.locator("#view h1")).to_have_text("Website Redesign")
        page.keyboard.press("Escape")
        expect(page.locator(".modal")).to_have_count(0)

    def test_global_search_finds_and_opens_a_task(self):
        page = self.open("bob")
        page.fill("input[aria-label='Search tasks']", "accessib")
        page.locator(".search-results button", has_text="WEB-7").click()
        expect(page.locator(".modal")).to_contain_text("Accessibility pass")

    def test_layout_stays_inside_a_phone_sized_viewport(self):
        page = self.open("alice", viewport={"width": 390, "height": 800})
        for r in ("#/dashboard", "#/p/WEB/board", "#/p/WEB/list", "#/p/WEB/reports"):
            page.evaluate("h => location.hash = h", r)
            self.settle(page)
            overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            self.assertLessEqual(overflow, 1, "horizontal page overflow on %s" % r)

    def test_dark_mode_renders(self):
        page = self.open("alice", color_scheme="dark")
        expect(page.locator(".kpi").first).to_be_visible()
        bg = page.evaluate("getComputedStyle(document.body).backgroundColor")
        self.assertNotEqual(bg, "rgb(244, 245, 248)")


class RoleTests(UiCase):
    def test_a_viewer_gets_a_read_only_interface(self):
        page = self.open("erin", "#/p/WEB/board")
        self.settle(page)
        expect(page.get_by_text("+ New task")).to_have_count(0)
        expect(page.get_by_text("+ New project")).to_have_count(0)
        expect(page.locator(".task-card").first).not_to_have_attribute("draggable", "true")
        page.get_by_text("Homepage layout").click()
        expect(page.locator(".modal")).to_contain_text("read-only access")
        for sel in page.locator(".modal select").all():
            expect(sel).to_be_disabled()
        expect(page.locator(".modal textarea[aria-label='New comment']")).to_have_count(0)

    def test_a_member_cannot_edit_a_project_they_do_not_belong_to(self):
        page = self.open("bob", "#/p/APP/board")  # bob is on WEB and INT but not APP
        self.settle(page)
        expect(page.get_by_text("+ New task")).to_have_count(0)
        page.get_by_text("Offline sync engine").click()
        expect(page.locator(".modal")).to_contain_text("read-only access")


class WorkflowTests(UiCase):
    def test_drag_and_drop_moves_a_task_and_the_server_enforces_the_rules(self):
        page = self.open("alice", "#/p/WEB/board")
        self.settle(page)
        card = page.locator(".task-card", has_text="Performance budget")
        card.drag_to(page.locator("section.column[data-status=in_progress]"))
        expect(page.locator(".toast.ok")).to_contain_text("WEB-9 moved to In progress")
        self.assertEqual(api(TOKENS["alice"], "GET", "/tasks/WEB-9")[1]["status"], "in_progress")
        expect(page.locator("section.column[data-status=in_progress] .task-card", has_text="Performance budget")).to_have_count(1)
        # WEB-6 waits on WEB-4, which is still open: the server must refuse and the UI must say why
        page.locator(".task-card", has_text="Responsive navigation").drag_to(page.locator("section.column[data-status=in_progress]"))
        expect(page.locator(".toast.error")).to_contain_text("blocked by unfinished task(s): WEB-4")
        self.assertEqual(api(TOKENS["alice"], "GET", "/tasks/WEB-6")[1]["status"], "todo")
        expect(page.locator("section.column[data-status=todo] .task-card", has_text="Responsive navigation")).to_have_count(1)

    def test_create_edit_comment_log_time_and_link_a_task_through_the_dialogs(self):
        page = self.open("alice", "#/p/INT/board")
        self.settle(page)
        page.get_by_role("button", name="+ New task").click()
        create = page.locator(".modal")
        create.get_by_label("Title").fill("Write the E2E story")
        create.get_by_label("Priority").select_option("high")
        create.get_by_label("Assignee").select_option("bob")
        create.get_by_label("Estimate (hours)").fill("3")
        create.get_by_role("button", name="Create task").click()
        expect(page.locator(".toast.ok")).to_contain_text("INT-5 created")
        card = page.locator(".task-card", has_text="Write the E2E story")
        expect(card).to_be_visible()
        card.focus()
        page.keyboard.press("Enter")  # keyboard users can open cards too
        dialog = page.locator(".modal")
        expect(dialog).to_contain_text("INT-5")
        dialog.get_by_label("Priority").select_option("critical")
        expect(dialog.get_by_label("Priority")).to_have_value("critical")
        dialog.get_by_label("New comment").fill("Heads up @bob, this is ready")
        dialog.get_by_role("button", name="Comment").click()
        expect(dialog.locator(".comment .body")).to_have_text("Heads up @Bob Chen, this is ready", timeout=15000)  # Markdown: @bob is drawn as a mention of Bob Chen
        expect(dialog.locator(".comment .body .md-mention")).to_have_text("@Bob Chen")
        dialog.get_by_label("Hours", exact=True).fill("1.5")
        dialog.get_by_role("button", name="Log time").click()
        expect(dialog).to_contain_text("1.5h logged of 3h estimated")
        dialog.get_by_label("Related task key").fill("INT-1")
        dialog.get_by_role("button", name="Link", exact=True).click()
        expect(dialog.locator(".section", has_text="Dependencies").locator(".item", has_text="INT-1")).to_be_visible()
        dialog.get_by_label("Status").select_option("blocked")  # allowed from todo, regardless of links
        expect(dialog.get_by_label("Status")).to_have_value("blocked")
        page.keyboard.press("Escape")
        status, task = api(TOKENS["alice"], "GET", "/tasks/INT-5")
        self.assertEqual((task["priority"], task["assignee"]["username"], task["logged_hours"], task["status"]), ("critical", "bob", 1.5, "blocked"))
        self.assertEqual([b["key"] for b in task["blocked_by"]], ["INT-1"])
        self.assertEqual(api(TOKENS["alice"], "GET", "/tasks/INT-5/comments")[1]["items"][0]["body"], "Heads up @bob, this is ready")

    def test_rejected_edits_explain_themselves_and_leave_the_task_unchanged(self):
        page = self.open("alice", "#/p/WEB/board")
        page.locator(".task-card", has_text="Design system").click()
        dialog = page.locator(".modal")
        # an epic with open subtasks cannot be completed - 'done' is offered, the server says no
        dialog.get_by_label("Status").select_option("done")
        expect(page.locator(".toast.error")).to_contain_text("open subtask")
        expect(dialog.get_by_label("Status")).to_have_value("todo")

    def test_csv_export_downloads_a_real_file(self):
        page = self.open("alice", "#/p/WEB/list")
        self.settle(page)
        with page.expect_download() as info:
            page.get_by_role("button", name="Export CSV").click()
        path = info.value.path()
        content = open(path, encoding="utf-8-sig").read()
        self.assertTrue(content.startswith("key,title,type,status"))
        self.assertIn("Homepage layout", content)
        self.assertEqual(info.value.suggested_filename, "WEB-tasks.csv")

    def test_csv_import_dry_run_then_real_import_from_the_settings_tab(self):
        page = self.open("alice", "#/p/INT/settings")
        csv_bytes = b"Issue key,Summary,Priority,Due Date\nEXT-1,Imported from the UI,Highest,30-Dec-26\nEXT-2,,Low,\n"
        page.set_input_files("input[type=file]", {"name": "tasks.csv", "mimeType": "text/csv", "buffer": csv_bytes})
        page.get_by_role("button", name="Run import").click()
        expect(page.get_by_text("Dry run \u2014 nothing was saved.")).to_be_visible()
        expect(page.get_by_text("1 would be created")).to_be_visible()
        expect(page.get_by_text("Row 3:")).to_be_visible()  # the row with an empty title is reported
        self.assertEqual(api(TOKENS["alice"], "GET", "/tasks?external_ref=EXT-1")[1]["total"], 0)
        page.get_by_label("Dry run first").uncheck()
        page.get_by_role("button", name="Run import").click()
        expect(page.get_by_text("Import finished.")).to_be_visible()
        [task] = api(TOKENS["alice"], "GET", "/tasks?external_ref=EXT-1")[1]["items"]
        self.assertEqual((task["title"], task["priority"], task["due_date"]), ("Imported from the UI", "critical", "2026-12-30"))

    def test_admin_creates_a_user_and_sees_the_token_exactly_once(self):
        page = self.open("prem", "#/users")
        page.get_by_role("button", name="+ New user").click()
        dialog = page.locator(".modal")
        dialog.get_by_label("Username").fill("e2e-dana")
        dialog.get_by_label("Display name").fill("Dana E2E")
        dialog.get_by_label("Role").select_option("manager")
        dialog.get_by_role("button", name="Create user").click()
        token_box = page.locator(".token-box")
        expect(token_box).to_contain_text("zpm_")
        token = token_box.inner_text().strip()
        page.get_by_role("button", name="Done").click()
        status, me = api(token, "GET", "/me")
        self.assertEqual((status, me["role"], me["username"]), (200, "manager", "e2e-dana"))
        expect(page.locator("table.table")).to_contain_text("Dana E2E")
        self.assertEqual(page.locator(".token-box").count(), 0)  # gone, and nowhere on the page


class SafetyTests(UiCase):
    def test_hostile_content_is_displayed_as_text_never_executed(self):
        payload_title = '<img src=x onerror="window.__pwned=1">'
        status, task = api(TOKENS["prem"], "POST", "/projects/WEB/tasks", {"title": payload_title, "description": "<script>window.__pwned=2</script>", "labels": ["x"]})
        self.assertEqual(status, 201, task)
        key = task["key"]
        api(TOKENS["prem"], "POST", "/tasks/%s/comments" % key, {"body": "<svg onload=window.__pwned=3> <a href='javascript:window.__pwned=4'>x</a>"})
        status, proj = api(TOKENS["prem"], "POST", "/projects", {"key": "XSS", "name": "<b onmouseover=window.__pwned=5>Evil</b>", "description": "<iframe src=javascript:window.__pwned=6>"})
        self.assertEqual(status, 201, proj)
        page = self.open("prem")
        for r in ("#/dashboard", "#/p/WEB/board", "#/p/WEB/list", "#/p/WEB/activity", "#/p/XSS/board", "#/mine", "#/p/WEB/timeline"):
            page.evaluate("h => location.hash = h", r)
            self.settle(page)
        page.evaluate("h => location.hash = h", "#/t/" + key)
        expect(page.locator(".modal")).to_contain_text(key)
        self.settle(page)
        expect(page.locator(".modal .comment .body")).to_contain_text("<svg onload=window.__pwned=3>")  # literal text
        expect(page.locator(".modal .md").first).to_contain_text("<script>window.__pwned=2</script>")  # the description is Markdown now, and raw HTML is just text
        self.assertEqual(page.locator(".modal a[href^='javascript']").count(), 0)
        self.assertEqual(page.evaluate("typeof window.__pwned"), "undefined")
        self.assertEqual(page.locator(".modal img, .modal svg[onload], .modal iframe, #view iframe").count(), 0)
        page.evaluate("h => location.hash = h", "#/p/WEB/board")
        self.settle(page)
        expect(page.locator(".task-card", has_text="<img src=x")).to_be_visible()
        self.assertEqual(page.evaluate("typeof window.__pwned"), "undefined")
        api(TOKENS["prem"], "DELETE", "/tasks/%s" % key)
        api(TOKENS["prem"], "DELETE", "/projects/XSS?confirm=XSS")


class MarkdownCase(UiCase):
    """Helpers for the Markdown tests: a throw-away task, its dialog, and the description editor."""

    def new_task(self, description="", title="Markdown test"):
        status, task = api(TOKENS["prem"], "POST", "/projects/INT/tasks", {"title": title, "description": description})
        self.assertEqual(status, 201, task)
        self.addCleanup(lambda: api(TOKENS["prem"], "DELETE", "/tasks/%s" % task["key"]))
        return task["key"]

    def description(self, key):
        return api(TOKENS["prem"], "GET", "/tasks/" + key)[1]["description"]

    def dialog(self, user, key):
        page = self.open(user, "#/t/" + key)
        dialog = page.locator(".modal")
        expect(dialog).to_contain_text(key)
        self.settle(page)
        return page, dialog

    @staticmethod
    def eventually(page, check, what="the saved text"):
        """Wait (up to 5 s) for something the page saves in the background, e.g. a ticked checkbox reaching the server."""
        for _ in range(50):
            if check():
                return
            page.wait_for_timeout(100)
        raise AssertionError("timed out waiting for " + what)

    @staticmethod
    def description_editor(dialog):
        """The description's editor (the comment box below has one too, so selectors must say which)."""
        return dialog.locator(".md-editor").first

    def edit_description(self, page, dialog):
        dialog.get_by_role("button", name="Edit description").or_(dialog.get_by_role("button", name="Add a description")).click()
        box = dialog.get_by_label("Description")
        expect(box).to_be_focused()
        return box


class MarkdownTests(MarkdownCase):
    """Markdown in task descriptions and comments: safe rendering, live task and person chips, the editor, clickable checklists."""

    RICH = ("# Goal\nSee **bold**, *it*, ~~old~~ and `code`.\nNext line APP-2 and APP-99 and UTF-8, ping @carol @nobody.\n\n- [x] done\n- [ ] open\n  - [ ] nested\n\n3. three\n4. four\n\n"
            "> quoted\n\n| A | B |\n|:--|--:|\n| 1 | 2 |\n\n```js\nlet x = 1;\n```\n\n[docs](https://example.com/x) [bad](javascript:window.__pwned=1) ![pic](https://example.com/p.png) "
            "<img src=x onerror=window.__pwned=2> <script>window.__pwned=3</script>")

    def test_a_description_is_drawn_as_markdown_with_live_chips_and_nothing_unsafe(self):
        key = self.new_task(self.RICH)
        page, dialog = self.dialog("alice", key)
        md = dialog.locator(".md").first
        expect(md.locator("h3")).to_have_text("Goal")
        expect(md.locator("strong").first).to_have_text("bold")
        expect(md.locator("em")).to_have_text("it")
        expect(md.locator("s")).to_have_text("old")
        expect(md.locator("p code").first).to_have_text("code")
        chip = md.locator(".md-ref")
        expect(chip).to_have_count(1)  # APP-2 exists; APP-99 and UTF-8 do not and stay text
        expect(chip).to_contain_text("APP-2")
        expect(chip).to_contain_text("Push notifications")
        expect(chip.locator(".dot.todo")).to_have_count(1)
        self.assertIn("To do", chip.get_attribute("title"))
        expect(md).to_contain_text("APP-99 and UTF-8")
        expect(md.locator(".md-mention")).to_have_text("@Carol Diaz")  # @nobody is not a person
        expect(md).to_contain_text("@nobody")
        boxes = md.locator("input[type=checkbox]")
        self.assertEqual([boxes.nth(i).is_checked() for i in range(boxes.count())], [True, False, False])
        expect(md.locator("ol")).to_have_attribute("start", "3")
        expect(md.locator("blockquote")).to_have_text("quoted")
        expect(md.locator("th").first).to_have_css("text-align", "left")
        expect(md.locator("th").nth(1)).to_have_css("text-align", "right")
        expect(md.locator(".md-code pre code")).to_have_text("let x = 1;")
        expect(md.locator(".md-code-bar")).to_contain_text("js")
        expect(md.locator(".md-code-bar").get_by_role("button", name="Copy")).to_be_visible()
        link = md.locator("a.md-link")
        expect(link.first).to_have_attribute("href", "https://example.com/x")
        expect(link.first).to_have_attribute("target", "_blank")
        self.assertIn("noopener", link.first.get_attribute("rel"))
        self.assertEqual(md.locator("a[href^='javascript']").count(), 0)
        self.assertEqual(dialog.locator("img, script, iframe").count(), 0)  # the image became a link; HTML stayed text
        expect(md).to_contain_text("<img src=x onerror=window.__pwned=2>")
        expect(md).to_contain_text("[bad](javascript:window.__pwned=1)")
        self.assertEqual(page.evaluate("typeof window.__pwned"), "undefined")
        self.assert_clean_text(page, "markdown description")

    def test_a_task_chip_opens_that_task_and_shows_its_current_status(self):
        key = self.new_task("Blocked by APP-2 for now")
        page, dialog = self.dialog("alice", key)
        dialog.locator(".md-ref", has_text="APP-2").click()
        expect(page.locator(".modal")).to_contain_text("APP-2")
        expect(page.locator(".modal .title-input")).to_have_value("Push notifications")
        # chips are looked up again every time a task is opened, so a status change shows up
        original = api(TOKENS["prem"], "GET", "/tasks/APP-2")[1]["status"]
        self.addCleanup(lambda: api(TOKENS["prem"], "PATCH", "/tasks/APP-2", {"status": original}))
        self.assertEqual(api(TOKENS["prem"], "PATCH", "/tasks/APP-2", {"status": "blocked"})[0], 200)
        page.keyboard.press("Escape")
        page.evaluate("h => location.hash = h", "#/t/" + key)
        expect(page.locator(".modal .md-ref .dot.blocked")).to_have_count(1)

    def test_the_toolbar_and_shortcuts_format_the_selection_and_undo_works(self):
        key = self.new_task("first")
        page, dialog = self.dialog("alice", key)
        box = self.edit_description(page, dialog)
        ed = self.description_editor(dialog)
        box.fill("hello world")
        select = lambda a, b: page.evaluate("([a, b]) => document.activeElement.setSelectionRange(a, b)", [a, b])  # noqa: E731
        box.focus()
        select(6, 11)
        ed.get_by_role("button", name="Bold").click()
        expect(box).to_have_value("hello **world**")
        self.assertEqual(page.evaluate("document.activeElement.value.slice(document.activeElement.selectionStart, document.activeElement.selectionEnd)"), "world")  # the word stays selected
        ed.get_by_role("button", name="Bold").click()  # the same button takes it off again
        expect(box).to_have_value("hello world")
        page.keyboard.press("Control+i")
        expect(box).to_have_value("hello *world*")
        page.keyboard.press("Control+z")  # the browser's own undo still works
        expect(box).to_have_value("hello world")
        page.keyboard.press("Control+e")
        expect(box).to_have_value("hello `world`")
        box.fill("alpha\nbeta")
        box.press("Control+a")
        ed.get_by_role("button", name="Bullet list").click()
        expect(box).to_have_value("- alpha\n- beta")
        ed.get_by_role("button", name="Numbered list").click()
        expect(box).to_have_value("1. alpha\n2. beta")
        ed.get_by_role("button", name="Checklist").click()
        expect(box).to_have_value("- [ ] alpha\n- [ ] beta")
        ed.get_by_role("button", name="Checklist").click()
        expect(box).to_have_value("alpha\nbeta")
        ed.get_by_role("button", name="Quote").click()
        expect(box).to_have_value("> alpha\n> beta")
        ed.get_by_role("button", name="Quote").click()
        ed.get_by_role("button", name="Heading").click()
        expect(box).to_have_value("## alpha\n## beta")
        box.fill("see this")
        box.focus()
        select(4, 8)
        ed.get_by_role("button", name="Insert link").click()
        expect(box).to_have_value("see [this](https://)")
        self.assertEqual(page.evaluate("document.activeElement.value.slice(document.activeElement.selectionStart, document.activeElement.selectionEnd)"), "https://")  # ready to paste the address
        box.fill("code here")
        box.press("Control+a")
        ed.get_by_role("button", name="Code block").click()
        expect(box).to_have_value("```\ncode here\n```\n")

    def test_enter_continues_a_list_and_ends_it_on_an_empty_item(self):
        key = self.new_task("x")
        page, dialog = self.dialog("alice", key)
        box = self.edit_description(page, dialog)
        box.fill("- [ ] one")
        box.press("End")
        box.press("Enter")
        expect(box).to_have_value("- [ ] one\n- [ ] ")
        page.keyboard.type("two")
        box.press("Enter")
        box.press("Enter")  # an empty item ends the list
        expect(box).to_have_value("- [ ] one\n- [ ] two\n")
        box.fill("1. a")
        box.press("End")
        box.press("Enter")
        expect(box).to_have_value("1. a\n2. ")
        box.fill("  - nested")
        box.press("End")
        box.press("Enter")
        expect(box).to_have_value("  - nested\n  - ")
        box.fill("plain line")
        box.press("End")
        box.press("Enter")
        expect(box).to_have_value("plain line\n")  # nothing special outside a list
        box.fill("- middle of line")
        box.press("Home")
        box.press("ArrowRight")
        box.press("ArrowRight")
        box.press("Enter")
        expect(box).to_have_value("- \nmiddle of line")  # only at the end of a line

    def test_preview_shows_the_real_rendering_and_saving_keeps_exactly_what_was_typed(self):
        key = self.new_task("old text")
        page, dialog = self.dialog("alice", key)
        box = self.edit_description(page, dialog)
        text = "## Plan\n- [ ] ship **it** with APP-2, thanks @bob"
        box.fill(text)
        ed = self.description_editor(dialog)
        ed.get_by_role("button", name="Preview").click()
        preview = ed.locator(".md-preview")
        expect(preview.locator("p > strong")).to_have_text("it")
        expect(preview.locator(".md-ref")).to_contain_text("Push notifications")
        expect(preview.locator(".md-mention")).to_have_text("@Bob Chen")
        expect(box).to_be_hidden()
        expect(ed.get_by_role("button", name="Bold")).to_be_disabled()
        ed.get_by_role("button", name="Write").click()
        expect(box).to_be_focused()
        expect(box).to_have_value(text)
        dialog.get_by_role("button", name="Save description").click()
        expect(dialog.locator(".md .md-ref")).to_be_visible()
        self.assertEqual(self.description(key), text)
        expect(dialog.get_by_role("button", name="Edit description")).to_be_visible()

    def test_cancel_discards_and_a_draft_survives_changes_elsewhere_in_the_dialog(self):
        key = self.new_task("keep me")
        page, dialog = self.dialog("alice", key)
        box = self.edit_description(page, dialog)
        box.fill("keep me and a draft")
        dialog.get_by_label("Priority").select_option("high")  # saves and redraws the dialog
        expect(dialog.get_by_label("Priority")).to_have_value("high")
        expect(dialog.get_by_label("Description")).to_have_value("keep me and a draft")  # still editing, text intact
        dialog.get_by_role("button", name="Cancel").click()
        expect(dialog.locator(".md")).to_have_text("keep me")
        self.assertEqual(self.description(key), "keep me")
        box = self.edit_description(page, dialog)
        box.fill("keep me and ctrl-enter")
        box.press("Control+Enter")
        expect(dialog.locator(".md")).to_have_text("keep me and ctrl-enter")
        self.assertEqual(self.description(key), "keep me and ctrl-enter")

    def test_at_suggests_people_and_enter_picks_without_posting(self):
        key = self.new_task("x")
        page, dialog = self.dialog("alice", key)
        box = dialog.get_by_label("New comment")
        box.click()
        page.keyboard.type("ping @ca")
        options = dialog.locator("[role=option]")
        expect(options).to_have_count(1)
        expect(options).to_contain_text("Carol Diaz")
        expect(box).to_have_attribute("aria-expanded", "true")
        page.keyboard.press("Enter")  # picks the person: does not post, does not add a newline
        expect(box).to_have_value("ping @carol ")
        expect(dialog.locator("[role=option]")).to_have_count(0)
        expect(dialog.locator(".comment")).to_have_count(0)
        page.keyboard.type("and @d")  # matches a word of the display name too
        expect(dialog.locator("[role=option]", has_text="Dave Okafor")).to_be_visible()
        page.keyboard.press("Escape")  # closes the list, not the dialog
        expect(dialog.locator("[role=option]")).to_have_count(0)
        expect(page.locator(".modal")).to_be_visible()
        page.keyboard.type("x")
        box.fill("")
        page.keyboard.type("@")
        self.assertGreaterEqual(dialog.locator("[role=option]").count(), 3)
        page.keyboard.press("ArrowDown")
        expect(dialog.locator("[role=option][aria-selected=true]")).to_have_count(1)
        dialog.locator("[role=option]").nth(1).click()  # the mouse works too
        self.assertRegex(box.input_value(), r"^@[a-z.]+ $")
        box.fill("write to me@ca")  # an e-mail address is not a mention
        expect(dialog.locator("[role=option]")).to_have_count(0)

    def test_comments_are_markdown_ctrl_enter_posts_and_the_edit_dialog_has_the_editor(self):
        key = self.new_task("x")
        page, dialog = self.dialog("alice", key)
        box = dialog.get_by_label("New comment")
        box.fill("**Heads up** @bob: see APP-2\n\n- [ ] first\n- [ ] second")
        dialog.get_by_role("button", name="Preview").click()
        expect(dialog.locator(".md-preview p > strong")).to_have_text("Heads up")
        dialog.get_by_role("button", name="Write").click()
        box.press("Control+Enter")
        comment = dialog.locator(".comment .body")
        expect(comment.locator("p > strong")).to_have_text("Heads up")
        expect(comment.locator(".md-mention")).to_have_text("@Bob Chen")
        expect(comment.locator(".md-ref")).to_contain_text("APP-2")
        expect(box).to_have_value("")  # the composer is empty again
        self.assertEqual(api(TOKENS["alice"], "GET", "/tasks/%s/comments" % key)[1]["items"][0]["body"], "**Heads up** @bob: see APP-2\n\n- [ ] first\n- [ ] second")
        # the author can tick the checklist in place; someone else's comment is read-only
        comment.locator("input[type=checkbox]").nth(1).check()
        stored = lambda: api(TOKENS["alice"], "GET", "/tasks/%s/comments" % key)[1]["items"][0]["body"]  # noqa: E731
        self.eventually(page, lambda: stored().endswith("- [x] second"))
        self.assertEqual(stored(), "**Heads up** @bob: see APP-2\n\n- [ ] first\n- [x] second")
        expect(comment.locator("input[type=checkbox]").nth(1)).to_be_checked()
        other_page, other = self.dialog("prem", key)
        expect(other.locator(".comment .body input[type=checkbox]").first).to_be_disabled()
        dialog.get_by_role("button", name="Edit", exact=True).click()
        edit = page.locator(".modal").last
        expect(edit.get_by_label("Edit comment")).to_have_value("**Heads up** @bob: see APP-2\n\n- [ ] first\n- [x] second")
        expect(edit.get_by_role("button", name="Bold")).to_be_visible()
        edit.get_by_label("Edit comment").fill("edited *text*")
        edit.get_by_role("button", name="Save").click()
        expect(dialog.locator(".comment .body em")).to_have_text("text")

    def test_ticking_a_checklist_item_edits_only_that_line(self):
        source = "Plan:\n\n- [ ] one\n- [x] two\n  - [ ] three\n\ntrailing *text* with APP-2"
        key = self.new_task(source)
        page, dialog = self.dialog("alice", key)
        boxes = dialog.locator(".md input[type=checkbox]")
        self.assertEqual(boxes.count(), 3)
        boxes.nth(2).check()
        self.eventually(page, lambda: self.description(key).endswith("  - [x] three\n\ntrailing *text* with APP-2"))
        self.assertEqual(self.description(key), "Plan:\n\n- [ ] one\n- [x] two\n  - [x] three\n\ntrailing *text* with APP-2")
        expect(dialog.locator(".md input[type=checkbox]").nth(2)).to_be_checked()  # the dialog was redrawn from the saved text
        dialog.locator(".md input[type=checkbox]").nth(1).uncheck()
        self.eventually(page, lambda: "- [ ] two" in self.description(key))
        self.assertEqual(self.description(key), "Plan:\n\n- [ ] one\n- [ ] two\n  - [x] three\n\ntrailing *text* with APP-2")
        expect(dialog.locator(".md input[type=checkbox]").nth(1)).not_to_be_checked()

    def test_a_checklist_that_changed_underneath_you_is_not_overwritten(self):
        key = self.new_task("- [ ] one\n- [ ] two")
        page, dialog = self.dialog("alice", key)
        self.assertEqual(api(TOKENS["prem"], "PATCH", "/tasks/" + key, {"description": "Rewritten by someone else, no list any more"})[0], 200)
        dialog.locator(".md input[type=checkbox]").first.check()
        expect(page.locator(".toast.error")).to_contain_text("changed meanwhile")
        expect(dialog.locator(".md")).to_contain_text("Rewritten by someone else")  # the latest text is shown
        self.assertEqual(self.description(key), "Rewritten by someone else, no list any more")

    def test_readers_cannot_edit_or_tick_anything(self):
        key = self.new_task("- [ ] one\n\nSome **text**")
        page, dialog = self.dialog("erin", key)
        expect(dialog.locator(".md strong")).to_have_text("text")
        expect(dialog.locator(".md input[type=checkbox]")).to_be_disabled()
        expect(dialog.get_by_role("button", name="Edit description")).to_have_count(0)
        expect(dialog.get_by_label("New comment")).to_have_count(0)
        empty = self.new_task("", title="No description")
        page, dialog = self.dialog("erin", empty)
        expect(dialog.locator("p.muted", has_text="No description")).to_be_visible()
        expect(dialog.get_by_role("button", name="Add a description")).to_have_count(0)

    def test_an_empty_description_invites_one_and_the_new_task_dialog_has_the_editor(self):
        key = self.new_task("")
        page, dialog = self.dialog("alice", key)
        box = self.edit_description(page, dialog)
        box.fill("first words")
        dialog.get_by_role("button", name="Save description").click()
        expect(dialog.locator(".md")).to_have_text("first words")
        page.keyboard.press("Escape")
        page.evaluate("location.hash = '#/p/INT/board'")
        self.settle(page)
        page.get_by_role("button", name="+ New task").click()
        create = page.locator(".modal")
        create.get_by_label("Title").fill("Created with markdown")
        create.get_by_label("Description").fill("a **bold** start")
        create.get_by_role("button", name="Preview").click()
        expect(create.locator(".md-preview strong")).to_have_text("bold")
        create.get_by_role("button", name="Create task").click()
        expect(page.locator(".toast.ok")).to_contain_text("created")
        match = re.search(r"(INT-\d+) created", page.locator(".toast.ok").first.inner_text())
        self.addCleanup(lambda: api(TOKENS["prem"], "DELETE", "/tasks/" + match.group(1)))
        self.assertEqual(self.description(match.group(1)), "a **bold** start")

    def test_the_markdown_help_lists_the_syntax(self):
        key = self.new_task("x")
        page, dialog = self.dialog("alice", key)
        self.edit_description(page, dialog)
        ed = self.description_editor(dialog)
        ed.get_by_role("button", name="Markdown help").click()
        for syntax in ("**bold**", "- [ ] todo", "WEB-12", "@username"):
            expect(ed.locator(".md-guide")).to_contain_text(syntax)
        expect(ed.get_by_role("button", name="Markdown help")).to_have_attribute("aria-expanded", "true")

    def test_long_code_wide_tables_and_long_urls_fit_a_phone(self):
        long_line = "x" * 300
        table = "| " + " | ".join("column%d" % i for i in range(12)) + " |\n|" + "---|" * 12 + "\n| " + " | ".join("value%d" % i for i in range(12)) + " |"
        key = self.new_task("```\n%s\n```\n\n%s\n\nhttps://example.com/%s\n\n- [ ] item with a very long unbroken word %s" % (long_line, table, "a/" * 150, "y" * 200))
        page = self.open("alice", viewport={"width": 390, "height": 800})
        page.evaluate("h => location.hash = h", "#/t/" + key)
        expect(page.locator(".modal .md-code")).to_be_visible()
        self.settle(page)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - window.innerWidth"), 1)
        modal = page.locator(".modal")
        self.assertLessEqual(modal.evaluate("e => e.scrollWidth - e.clientWidth"), 1)
        self.edit_description(page, modal)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - window.innerWidth"), 1)
        self.assertLessEqual(modal.evaluate("e => e.scrollWidth - e.clientWidth"), 1)


class SlashCommandTests(MarkdownCase):
    """The editor's "/" menu, the "#" task picker, templates with Tab-through blanks, and smart paste."""

    @staticmethod
    def selected(page):
        return page.evaluate("() => { const t = document.activeElement; return t.value.slice(t.selectionStart, t.selectionEnd); }")

    @staticmethod
    def paste(page, text):
        """Fire a paste event at the focused box. Returns True if the editor left it alone (so the browser would paste normally)."""
        return page.evaluate(
            """(text) => { const dt = new DataTransfer(); dt.setData('text/plain', text);
                 return document.activeElement.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true })); }""",
            text,
        )

    def editor(self, user="alice", description=""):
        key = self.new_task(description)
        page, dialog = self.dialog(user, key)
        box = self.edit_description(page, dialog)
        return page, dialog, box, key

    def test_slash_opens_a_filtered_menu_and_a_line_command_turns_the_line_into_a_list(self):
        page, dialog, box, _ = self.editor()
        page.keyboard.type("buy milk /check")
        options = dialog.locator("[role=option]")
        expect(options).to_have_count(1)
        expect(options.first).to_contain_text("Checklist")
        expect(box).to_have_attribute("aria-expanded", "true")
        expect(dialog.get_by_role("listbox")).to_have_attribute("aria-label", "Commands")
        page.keyboard.press("Enter")  # picks the command; no newline, no dialog action
        expect(box).to_have_value("- [ ] buy milk")
        expect(dialog.locator("[role=option]")).to_have_count(0)
        box.fill("")
        page.keyboard.type("/head")
        self.assertEqual([dialog.locator("[role=option] strong").nth(i).inner_text() for i in range(3)], ["Heading 1", "Heading 2", "Heading 3"])
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        expect(box).to_have_value("## ")
        page.keyboard.type("Plan")
        expect(box).to_have_value("## Plan")

    def test_the_menu_lists_every_command_and_every_template_the_server_has(self):
        page, dialog, box, _ = self.editor()
        expected = [t["title"] for t in api(TOKENS["alice"], "GET", "/markdown/templates")[1]["items"]]
        page.keyboard.type("/")
        expect(dialog.locator("[role=option]", has_text="Template: ")).to_have_count(len(expected))
        for title in expected:
            expect(dialog.locator("[role=option]", has_text="Template: " + title)).to_have_count(1)
        for command in ("Heading 1", "Bulleted list", "Checklist", "Table", "Code block", "Divider", "Mention a person", "Link a task"):
            expect(dialog.locator("[role=option] strong", has_text=command).first).to_be_visible()
        page.keyboard.type("templ")  # the word "template" finds them all
        expect(dialog.locator("[role=option]")).to_have_count(len(expected))

    def test_slash_stays_out_of_the_way_of_urls_paths_and_fractions(self):
        page, dialog, box, _ = self.editor()
        page.keyboard.type("see https://example.com/docs and 1/2 and a/b and and/or")
        expect(dialog.locator("[role=option]")).to_have_count(0)
        expect(box).to_have_attribute("aria-expanded", "false")
        page.keyboard.type(" /zzzz")  # a slash that matches nothing shows nothing ...
        expect(dialog.locator("[role=option]")).to_have_count(0)
        page.keyboard.press("Enter")  # ... so Enter is an ordinary newline
        expect(box).to_have_value("see https://example.com/docs and 1/2 and a/b and and/or /zzzz\n")

    SLOW_TEMPLATES = """(ms) => { const real = window.fetch; window.__templateCalls = 0;
        window.fetch = (url, opts) => String(url).includes('/api/markdown/templates')
            ? (window.__templateCalls++, new Promise((resolve) => setTimeout(resolve, ms)).then(() => real(url, opts))) : real(url, opts); }"""

    def test_templates_that_arrive_late_still_appear_for_what_was_already_typed(self):
        key = self.new_task("")
        page = self.open("alice")
        page.evaluate(self.SLOW_TEMPLATES, 1500)  # the server "answers" long after the user has typed "/bug"
        page.evaluate("h => location.hash = h", "#/t/" + key)
        dialog = page.locator(".modal")
        expect(dialog).to_contain_text(key)
        self.settle(page)
        box = self.edit_description(page, dialog)
        page.keyboard.type("/bug")
        expect(box).to_have_value("/bug")
        expect(dialog.locator("[role=option]")).to_have_count(0)  # nothing matches yet, so no menu
        expect(dialog.locator("[role=option]", has_text="Template: Bug report")).to_be_visible(timeout=15000)  # and then it shows up by itself
        page.keyboard.press("Enter")
        self.assertTrue(box.input_value().startswith("## Summary"))
        self.assertEqual(page.evaluate("window.__templateCalls"), 1)  # fetched once for the editor, not once per keystroke

    def test_a_dismissed_menu_stays_dismissed_even_when_a_late_answer_arrives(self):
        key = self.new_task("")
        page = self.open("alice")
        page.evaluate(self.SLOW_TEMPLATES, 1200)
        page.evaluate("h => location.hash = h", "#/t/" + key)
        dialog = page.locator(".modal")
        expect(dialog).to_contain_text(key)
        self.settle(page)
        box = self.edit_description(page, dialog)
        page.keyboard.type("/")
        expect(dialog.locator("[role=option]").first).to_be_visible()  # the built-in commands are there at once
        page.keyboard.press("Escape")
        page.wait_for_timeout(2000)  # the templates arrive now
        expect(dialog.locator("[role=option]")).to_have_count(0)
        page.keyboard.type("b")  # typing more after dismissing does not reopen it either
        expect(dialog.locator("[role=option]")).to_have_count(0)
        box.fill("")
        page.keyboard.type("/")  # a new slash is a new menu
        expect(dialog.locator("[role=option]").first).to_be_visible()

    def test_escape_closes_the_menu_only(self):
        page, dialog, box, _ = self.editor()
        page.keyboard.type("/")
        expect(dialog.locator("[role=option]").first).to_be_visible()
        page.keyboard.press("Escape")
        expect(dialog.locator("[role=option]")).to_have_count(0)
        page.wait_for_timeout(600)  # a slow answer from the server (the templates) must not bring the menu back
        expect(dialog.locator("[role=option]")).to_have_count(0)
        expect(page.locator(".modal")).to_be_visible()
        expect(box).to_have_value("/")

    def test_block_commands_insert_a_table_a_code_block_and_a_divider(self):
        page, dialog, box, _ = self.editor()
        page.keyboard.type("/table")
        page.keyboard.press("Enter")
        expect(box).to_have_value("| Column 1 | Column 2 | Column 3 |\n|---|---|---|\n| \u2026 | \u2026 | \u2026 |\n")
        self.assertEqual(self.selected(page), "Column 1")  # ready to rename the first column
        self.description_editor(dialog).get_by_role("button", name="Preview").click()
        expect(dialog.locator(".md-preview th")).to_have_count(3)
        self.description_editor(dialog).get_by_role("button", name="Write").click()
        box.fill("")
        page.keyboard.type("/code")
        page.keyboard.press("Enter")
        page.keyboard.type("x = 1")
        expect(box).to_have_value("```\nx = 1\n```\n")
        box.fill("")
        page.keyboard.type("some text /divider")
        page.keyboard.press("Enter")
        self.assertRegex(box.input_value(), r"^some text\s*\n---\n$")  # a block never lands in the middle of a sentence

    def test_date_mention_and_task_commands(self):
        page, dialog, box, _ = self.editor()
        today = api(TOKENS["alice"], "GET", "/meta")[1]["today"]
        page.keyboard.type("Due /date")
        page.keyboard.press("Enter")
        expect(box).to_have_value("Due %s " % today)
        box.fill("")
        page.keyboard.type("/mention")
        page.keyboard.press("Enter")
        expect(box).to_have_value("@")
        expect(dialog.get_by_role("listbox")).to_have_attribute("aria-label", "People to mention")  # the command leads straight into the people list
        self.assertGreaterEqual(dialog.locator("[role=option]").count(), 3)
        page.keyboard.press("Escape")
        box.fill("")
        page.keyboard.type("/link")
        page.keyboard.press("Enter")
        expect(box).to_have_value("#")
        expect(dialog.get_by_role("listbox")).to_have_attribute("aria-label", "Tasks")  # even on an empty line, where # would begin a heading

    def test_a_template_fills_in_its_blanks_with_tab_and_stops_with_escape(self):
        page, dialog, box, key = self.editor()
        page.keyboard.type("/bug")
        expect(dialog.locator("[role=option]", has_text="Template: Bug report")).to_be_visible(timeout=15000)
        page.keyboard.press("Enter")
        value = box.input_value()
        self.assertTrue(value.startswith("## Summary\n\u2026\n\n## Steps to reproduce\n1. \u2026"), value)
        self.assertEqual(self.selected(page), "\u2026")
        self.assertEqual(box.evaluate("t => t.selectionStart"), value.index("\u2026"))  # the first blank
        hint = self.description_editor(dialog).locator(".md-tpl-hint")
        expect(hint).to_be_visible()
        page.keyboard.type("Login fails")
        page.keyboard.press("Tab")
        self.assertEqual(self.selected(page), "\u2026")
        self.assertTrue(box.input_value().startswith("## Summary\nLogin fails\n"))
        page.keyboard.press("Shift+Tab")  # back to a blank (the first one is filled, so it wraps to the last)
        self.assertEqual(box.evaluate("t => t.selectionStart"), box.input_value().rindex("\u2026"))
        page.keyboard.press("Escape")
        expect(hint).to_be_hidden()
        expect(page.locator(".modal")).to_be_visible()  # the dialog stays; the next Escape would close it
        page.keyboard.press("Tab")
        self.assertNotEqual(page.evaluate("document.activeElement.getAttribute('aria-label')"), "Description")  # Tab is an ordinary Tab again
        # saved exactly as edited
        box.focus()
        dialog.get_by_role("button", name="Save description").click()
        expect(dialog.locator(".md h4").first).to_have_text("Summary")
        self.assertTrue(self.description(key).startswith("## Summary\nLogin fails\n\n## Steps to reproduce"))

    def test_filling_the_last_blank_ends_the_template_by_itself_and_dates_come_from_the_server(self):
        page, dialog, box, _ = self.editor()
        today = api(TOKENS["alice"], "GET", "/meta")[1]["today"]
        page.keyboard.type("/meeting")
        expect(dialog.locator("[role=option]", has_text="Meeting notes")).to_be_visible(timeout=15000)
        page.keyboard.press("Enter")
        self.assertIn("**Date:** " + today, box.input_value())
        self.assertIn("@\u2026", box.input_value())
        for _i in range(12):
            if "\u2026" not in box.input_value():
                break
            page.keyboard.type("x")
            if "\u2026" in box.input_value():
                page.keyboard.press("Tab")
        self.assertNotIn("\u2026", box.input_value())
        expect(self.description_editor(dialog).locator(".md-tpl-hint")).to_be_hidden()  # nothing left to fill in
        page.keyboard.type("@")  # and "@x" typed into the Attendees line behaves like any mention

    def test_hash_searches_tasks_and_inserts_the_key(self):
        page, dialog, box, _ = self.editor()
        page.keyboard.type("Waiting for #push")
        option = dialog.locator("[role=option]", has_text="APP-2")
        expect(option).to_be_visible()
        expect(option).to_contain_text("Push notifications")
        expect(option.locator(".badge")).to_have_count(1)  # its status
        expect(dialog.get_by_role("listbox")).to_have_attribute("aria-label", "Tasks")
        page.keyboard.press("Enter")
        expect(box).to_have_value("Waiting for APP-2 ")
        self.description_editor(dialog).get_by_role("button", name="Preview").click()
        expect(dialog.locator(".md-preview .md-ref")).to_contain_text("Push notifications")

    def test_hash_finds_a_task_by_key_and_ignores_headings_and_nonsense(self):
        page, dialog, box, _ = self.editor()
        page.keyboard.type("see #APP-1")
        expect(dialog.locator("[role=option]", has_text="Offline sync engine")).to_be_visible()
        box.fill("")
        page.keyboard.type("# A heading")
        page.wait_for_timeout(400)
        expect(dialog.locator("[role=option]")).to_have_count(0)
        box.fill("")
        page.keyboard.type("#")
        page.wait_for_timeout(400)
        expect(dialog.locator("[role=option]")).to_have_count(0)  # the first character of a heading
        box.fill("")
        page.keyboard.type("#zzzzqqqq")
        page.wait_for_timeout(500)
        expect(dialog.locator("[role=option]")).to_have_count(0)
        box.fill("")
        page.keyboard.type("latest: #")  # mid-line: this project's most recently touched tasks
        expect(dialog.locator("[role=option]").first).to_be_visible()
        expect(dialog.locator("[role=option]", has_text="Markdown test")).to_have_count(1)
        page.keyboard.press("ArrowDown")
        page.keyboard.press("ArrowUp")
        expect(dialog.locator("[role=option][aria-selected=true]")).to_have_count(1)

    def test_a_web_address_pasted_over_selected_text_becomes_a_link(self):
        page, dialog, box, _ = self.editor()
        box.fill("read the docs here")
        box.focus()
        page.evaluate("() => document.activeElement.setSelectionRange(9, 13)")
        self.assertFalse(self.paste(page, "https://example.com/docs?a=1"))  # handled by the editor
        expect(box).to_have_value("read the [docs](https://example.com/docs?a=1) here")
        # not handled (so the browser pastes normally): nothing selected, selection over several lines, not a web address
        box.fill("plain")
        box.focus()
        page.keyboard.press("End")
        self.assertTrue(self.paste(page, "https://example.com/x"))
        box.fill("two\nlines")
        box.focus()
        page.evaluate("() => document.activeElement.setSelectionRange(0, 9)")
        self.assertTrue(self.paste(page, "https://example.com/x"))
        box.fill("word")
        box.focus()
        page.evaluate("() => document.activeElement.setSelectionRange(0, 4)")
        self.assertTrue(self.paste(page, "javascript:alert(1)"))
        self.assertTrue(self.paste(page, "https://a.example/x and more text"))

    def test_cells_copied_from_a_spreadsheet_become_a_table_and_undo_restores_them(self):
        page, dialog, box, _ = self.editor()
        box.fill("Before the table:")
        box.focus()
        page.keyboard.press("End")
        self.assertFalse(self.paste(page, "Name\tQty\tNote\nApples\t3\tred | green\nPears\t\t\"ripe\"\n"))
        expect(box).to_have_value("Before the table:\n| Name | Qty | Note |\n|---|---|---|\n| Apples | 3 | red \\| green |\n| Pears |   | ripe |\n")
        expect(page.locator(".toast.ok")).to_contain_text("Pasted as a table")
        self.description_editor(dialog).get_by_role("button", name="Preview").click()
        expect(dialog.locator(".md-preview th")).to_have_text(["Name", "Qty", "Note"])
        expect(dialog.locator(".md-preview tbody tr")).to_have_count(2)
        self.description_editor(dialog).get_by_role("button", name="Write").click()
        page.keyboard.press("Control+z")
        expect(box).to_have_value("Before the table:")

    def test_text_that_only_looks_a_bit_like_a_table_is_pasted_as_it_is(self):
        page, dialog, box, _ = self.editor()
        for text in ("just one line\twith a tab", "a\tb\nc", "a\tb\nc\td\te", "plain\ntext", "x\ty\n" * 1, "\t".join("c%d" % i for i in range(21)) + "\n" + "\t".join("v%d" % i for i in range(21))):
            box.fill("")
            box.focus()
            self.assertTrue(self.paste(page, text), repr(text))

    def test_the_guide_mentions_the_new_shortcuts(self):
        page, dialog, box, _ = self.editor()
        ed = self.description_editor(dialog)
        ed.get_by_role("button", name="Markdown help").click()
        for text in ("Menu of headings", "Search tasks and link one", "Makes it a link", "Becomes a table"):
            expect(ed.locator(".md-guide")).to_contain_text(text)
        expect(ed).to_contain_text("/ commands")
        expect(ed).to_contain_text("# tasks")

    def test_commands_work_in_the_comment_box_and_the_menu_stays_on_screen_near_the_bottom(self):
        key = self.new_task("x")
        page = self.open("alice", viewport={"width": 1100, "height": 560})
        page.evaluate("h => location.hash = h", "#/t/" + key)
        dialog = page.locator(".modal")
        expect(dialog).to_contain_text(key)
        self.settle(page)
        box = dialog.get_by_label("New comment")
        box.scroll_into_view_if_needed()
        box.click()
        page.keyboard.type("/")
        menu = dialog.get_by_role("listbox")
        expect(menu).to_be_visible()
        rect = menu.bounding_box()
        self.assertGreaterEqual(rect["y"], 0, "the menu must not run off the top of the screen")
        self.assertLessEqual(rect["y"] + rect["height"], 560 + 1, "or off the bottom")
        page.keyboard.type("quote")
        page.keyboard.press("Enter")
        expect(box).to_have_value("> ")
        page.keyboard.type("Noted")
        box.press("Control+Enter")
        expect(dialog.locator(".comment .body blockquote")).to_have_text("Noted")

    def test_the_menu_fits_a_phone(self):
        page = self.open("alice", viewport={"width": 390, "height": 800})
        key = self.new_task("x")
        page.evaluate("h => location.hash = h", "#/t/" + key)
        dialog = page.locator(".modal")
        expect(dialog).to_contain_text(key)
        self.settle(page)
        box = self.edit_description(page, dialog)
        page.keyboard.type(" /")  # the caret is after the existing text, and a slash needs a space before it
        menu = dialog.get_by_role("listbox")
        expect(menu).to_be_visible()
        rect = menu.bounding_box()
        self.assertGreaterEqual(rect["x"], 0)
        self.assertLessEqual(rect["x"] + rect["width"], 390 + 1)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - window.innerWidth"), 1)
        self.assertTrue(box.is_visible())
