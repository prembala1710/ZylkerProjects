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
        routes = ["#/dashboard", "#/mine", "#/team", "#/users", "#/fields"]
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
        expect(dialog.locator(".comment .body")).to_have_text("Heads up @bob, this is ready")
        dialog.get_by_label("Hours", exact=True).fill("1.5")
        dialog.get_by_role("button", name="Log time").click()
        expect(dialog).to_contain_text("1.5h logged of 3h estimated")
        dialog.get_by_label("Related task key").fill("INT-1")
        dialog.get_by_role("button", name="Link").click()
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
        expect(page.locator(".modal textarea[aria-label='Description']")).to_have_value("<script>window.__pwned=2</script>")
        self.assertEqual(page.evaluate("typeof window.__pwned"), "undefined")
        self.assertEqual(page.locator(".modal img, .modal svg[onload], .modal iframe, #view iframe").count(), 0)
        page.evaluate("h => location.hash = h", "#/p/WEB/board")
        self.settle(page)
        expect(page.locator(".task-card", has_text="<img src=x")).to_be_visible()
        self.assertEqual(page.evaluate("typeof window.__pwned"), "undefined")
        api(TOKENS["prem"], "DELETE", "/tasks/%s" % key)
        api(TOKENS["prem"], "DELETE", "/projects/XSS?confirm=XSS")


class CustomFieldTests(UiCase):
    """Project custom fields (text / number / URL): admin setup, entering values, validation, display, safety."""

    def cleanup_field(self, key):
        self.addCleanup(lambda: api(TOKENS["prem"], "DELETE", "/project-fields/%s?confirm=%s" % (key, key)))

    def test_admin_creates_edits_and_deletes_a_field_through_the_ui(self):
        self.cleanup_field("cost_centre")
        page = self.open("prem", "#/fields")
        expect(page.locator("table.table tbody tr")).to_have_count(3)  # the demo fields
        expect(page.locator("table.table")).to_contain_text("Budget (USD)")
        expect(page.locator("table.table")).to_contain_text("Whole numbers, min 0")
        self.assert_clean_text(page, "project fields")
        page.get_by_text("+ New field").click()
        page.get_by_label("Label").fill("Cost centre")
        expect(page.get_by_label("Key", exact=False).first).to_have_value("cost_centre")  # suggested from the label
        page.locator(".modal select").first.select_option("number")
        expect(page.get_by_label("Maximum length")).to_be_hidden()  # only the settings of the chosen type are shown
        page.get_by_label("Decimal places").select_option("0")
        page.get_by_label("Minimum (optional)").fill("10")
        page.get_by_label("Maximum (optional)").fill("5")
        page.get_by_role("button", name="Create field").click()
        expect(page.locator(".toast.error")).to_contain_text("minimum cannot be greater")  # caught in the browser
        page.get_by_label("Maximum (optional)").fill("999")
        page.get_by_role("button", name="Create field").click()
        expect(page.locator(".toast.ok", has_text="Field created")).to_have_count(1)
        row = page.locator("table.table tbody tr", has_text="Cost centre")
        expect(row).to_contain_text("cost_centre")
        expect(row).to_contain_text("Whole numbers, min 10, max 999")
        row.get_by_role("button", name="Edit").click()
        expect(page.locator(".modal input[disabled]")).to_have_count(1)  # the key cannot change after creation
        expect(page.locator(".modal select[disabled]")).to_have_count(1)  # neither can the type
        page.get_by_label("Label").fill("Cost center")
        page.locator(".modal input[type=checkbox]").check()
        page.get_by_role("button", name="Save changes").click()
        expect(page.locator(".toast.ok", has_text="Field saved")).to_have_count(1)
        row = page.locator("table.table tbody tr", has_text="Cost center")
        expect(row).to_contain_text("Required")
        row.get_by_role("button", name="Delete").click()
        go = page.get_by_role("button", name="Delete forever")
        expect(go).to_be_disabled()  # must type the key first
        page.get_by_label("Type the field key to confirm").fill("cost_centre")
        go.click()
        expect(page.locator(".toast.ok", has_text="Field deleted")).to_have_count(1)
        expect(page.locator("table.table tbody tr")).to_have_count(3)

    def test_manager_edits_values_and_the_browser_blocks_bad_input_before_the_server_sees_it(self):
        page = self.open("alice", "#/p/INT/settings")
        self.settle(page)
        client, budget, wiki = page.get_by_label("Client"), page.get_by_label("Budget (USD)"), page.get_by_label("Wiki")
        for el in (client, budget, wiki):
            expect(el).to_be_enabled()
        expect(budget).to_have_attribute("type", "number")
        expect(wiki).to_have_attribute("type", "url")
        expect(client).to_have_attribute("maxlength", "80")
        calls = []
        page.on("request", lambda r: calls.append(r.method) if r.method == "PATCH" else None)
        client.fill("Initech")
        budget.fill("5000.5")  # budget allows whole numbers only
        page.get_by_role("button", name="Save changes").click()
        self.assertEqual(page.evaluate("document.activeElement.getAttribute('type')"), "number")
        self.assertIn("Whole numbers", page.evaluate("document.activeElement.validationMessage"))
        budget.fill("-5")  # below the minimum of 0
        page.get_by_role("button", name="Save changes").click()
        self.assertFalse(page.evaluate("document.activeElement.validity.valid"))
        budget.fill("5000")
        wiki.fill("javascript:alert(1)")
        page.get_by_role("button", name="Save changes").click()
        self.assertFalse(page.evaluate("document.activeElement.validity.valid"))
        self.assertEqual(calls, [], "nothing may be sent while the form is invalid")
        self.assertIsNone(api(TOKENS["alice"], "GET", "/projects/INT")[1]["custom_fields"]["client"])
        wiki.fill("https://wiki.example.com/int")
        page.get_by_role("button", name="Save changes").click()
        expect(page.locator(".toast.ok")).to_contain_text("Project saved")
        self.assertEqual(calls, ["PATCH"])
        self.assertEqual(api(TOKENS["alice"], "GET", "/projects/INT")[1]["custom_fields"], {"client": "Initech", "budget_usd": 5000, "wiki": "https://wiki.example.com/int"})
        # shown in the project header; the address is a safe, new-tab link
        self.settle(page)
        summary = page.locator(".cf-summary")
        expect(summary.locator("dt").first).to_have_text("Client")
        expect(summary).to_contain_text("Initech")
        expect(summary).to_contain_text("5,000")
        link = summary.get_by_role("link")
        expect(link).to_have_attribute("href", "https://wiki.example.com/int")
        expect(link).to_have_attribute("target", "_blank")
        expect(link).to_have_attribute("rel", "noopener noreferrer nofollow")
        # clearing a value sends null and the activity feed explains the change using the field's label
        page.get_by_label("Client").fill("")
        page.get_by_role("button", name="Save changes").click()
        expect(page.locator(".toast.ok")).to_contain_text("Project saved")
        self.assertIsNone(api(TOKENS["alice"], "GET", "/projects/INT")[1]["custom_fields"]["client"])
        page.evaluate("location.hash = '#/p/INT/activity'")
        expect(page.locator(".item").first).to_contain_text("Client: Initech \u2192 none")
        self.assert_clean_text(page, "activity")
        api(TOKENS["alice"], "PATCH", "/projects/INT", {"custom_fields": {"budget_usd": None, "wiki": None}})

    def test_saving_other_details_does_not_resend_untouched_custom_fields(self):
        page = self.open("alice", "#/p/WEB/settings")
        self.settle(page)
        bodies = []
        page.on("request", lambda r: bodies.append(json.loads(r.post_data)) if r.method == "PATCH" else None)
        page.locator("textarea").first.fill("Updated description")
        page.get_by_role("button", name="Save changes").click()
        expect(page.locator(".toast.ok")).to_contain_text("Project saved")
        self.assertEqual(len(bodies), 1)
        self.assertNotIn("custom_fields", bodies[0])
        api(TOKENS["alice"], "PATCH", "/projects/WEB", {"description": "Replace the marketing site with the new design system and an accessible, faster build."})

    def test_new_project_dialog_takes_values_and_a_required_field_is_enforced(self):
        self.cleanup_field("team_code")
        self.addCleanup(lambda: api(TOKENS["prem"], "DELETE", "/projects/ZZ1?confirm=ZZ1"))
        status, _ = api(TOKENS["prem"], "POST", "/project-fields", {"key": "team_code", "label": "Team code", "type": "text", "required": True, "max_length": 6})
        self.assertEqual(status, 201)
        page = self.open("alice")
        page.get_by_role("button", name="+ New project").first.click()
        expect(page.locator(".modal")).to_contain_text("Team code *")
        page.locator(".modal input[maxlength='10']").fill("zz1")
        page.locator(".modal input[maxlength='100']").fill("Custom field project")
        page.get_by_label("Client").fill("Hooli")
        page.get_by_label("Budget (USD)").fill("1200")
        page.get_by_role("button", name="Create project").click()
        self.assertTrue(page.evaluate("document.activeElement.validity.valueMissing"))  # the required field blocks it
        expect(page.locator(".modal")).to_be_visible()
        self.assertEqual(api(TOKENS["alice"], "GET", "/projects/ZZ1")[0], 404)
        page.get_by_label("Team code").fill("T-42")
        page.get_by_role("button", name="Create project").click()
        expect(page.locator("#view h1")).to_have_text("Custom field project")
        expect(page.locator(".cf-summary")).to_contain_text("Hooli")
        expect(page.locator(".cf-summary")).to_contain_text("T-42")
        self.assertEqual(api(TOKENS["alice"], "GET", "/projects/ZZ1")[1]["custom_fields"], {"client": "Hooli", "budget_usd": 1200, "wiki": None, "team_code": "T-42"})
        # a project that existed before the field became required stays editable without filling it in
        page.evaluate("location.hash = '#/p/WEB/settings'")
        self.settle(page)
        page.get_by_label("Client").fill("Zylker Retail Ltd")
        page.get_by_role("button", name="Save changes").click()
        expect(page.locator(".toast.ok", has_text="Project saved")).to_have_count(1)
        api(TOKENS["alice"], "PATCH", "/projects/WEB", {"custom_fields": {"client": "Zylker Retail"}})

    def test_viewers_and_members_see_values_but_cannot_edit_them(self):
        for user in ("erin", "bob"):
            page = self.open(user, "#/p/APP/settings")  # neither is a manager
            self.settle(page)
            expect(page.locator(".cf-summary")).to_contain_text("Zylker Mobile")
            for label in ("Client", "Budget (USD)", "Wiki"):
                expect(page.get_by_label(label)).to_be_disabled()
            expect(page.get_by_role("button", name="Save changes")).to_have_count(0)
            expect(page.get_by_text("Project fields")).to_have_count(0)  # the admin screen is not offered
            self.assert_clean_text(page, "settings (%s)" % user)

    def test_hostile_values_are_shown_as_text_and_dangerous_links_are_refused(self):
        evil = "<img src=x onerror=window.__pwned=1>"
        status, _ = api(TOKENS["prem"], "PATCH", "/projects/INT", {"custom_fields": {"client": evil}})
        self.assertEqual(status, 200)
        self.addCleanup(lambda: api(TOKENS["prem"], "PATCH", "/projects/INT", {"custom_fields": {"client": None, "wiki": None}}))
        for bad in ("javascript:window.__pwned=2", "data:text/html,<script>window.__pwned=3</script>", " //evil.example"):
            status, _ = api(TOKENS["prem"], "PATCH", "/projects/INT", {"custom_fields": {"wiki": bad}})
            self.assertEqual(status, 422, bad)  # the server never stores them, so the UI can never render them
        page = self.open("prem", "#/p/INT/board")
        self.settle(page)
        expect(page.locator(".cf-summary")).to_contain_text(evil)  # literal text
        self.assertEqual(page.locator("#view img").count(), 0)
        page.evaluate("location.hash = '#/p/INT/settings'")
        self.settle(page)
        expect(page.get_by_label("Client")).to_have_value(evil)
        self.assertEqual(page.evaluate("typeof window.__pwned"), "undefined")

    def test_layout_holds_on_a_phone_with_long_values(self):
        long_url = "https://wiki.example.com/" + "a-very-long-path-segment/" * 8
        status, _ = api(TOKENS["prem"], "PATCH", "/projects/INT", {"custom_fields": {"client": "C" * 80, "wiki": long_url}})
        self.assertEqual(status, 200)
        self.addCleanup(lambda: api(TOKENS["prem"], "PATCH", "/projects/INT", {"custom_fields": {"client": None, "wiki": None}}))
        page = self.open("alice", viewport={"width": 390, "height": 800})
        for r in ("#/p/INT/board", "#/p/INT/settings", "#/fields"):
            page.evaluate("h => location.hash = h", r)
            self.settle(page)
            overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            self.assertLessEqual(overflow, 1, "horizontal page overflow on %s" % r)


class FieldDesignerTests(UiCase):
    """Dropdown / date / yes-no fields, the live preview in the field designer, option renaming and drag-and-drop ordering."""

    ADMIN = None

    def make_field(self, key, kind, **extra):
        status, body = api(TOKENS["prem"], "POST", "/project-fields", {"key": key, "label": extra.pop("label", key.replace("_", " ").title()), "type": kind, **extra})
        self.assertEqual(status, 201, body)
        self.addCleanup(lambda: api(TOKENS["prem"], "DELETE", "/project-fields/%s?confirm=%s" % (key, key)))
        self.addCleanup(lambda: api(TOKENS["alice"], "PATCH", "/projects/INT", {"custom_fields": {key: None}}))  # runs first
        return body

    def field_keys(self):
        return [f["key"] for f in api(TOKENS["prem"], "GET", "/project-fields")[1]["items"]]

    def test_designer_builds_a_dropdown_with_a_live_preview_and_managers_pick_from_it(self):
        self.addCleanup(lambda: api(TOKENS["alice"], "PATCH", "/projects/INT", {"custom_fields": {"phase": None}}))
        self.addCleanup(lambda: api(TOKENS["prem"], "DELETE", "/project-fields/phase?confirm=phase"))
        page = self.open("prem", "#/fields")
        page.get_by_text("+ New field").click()
        expect(page.locator(".cf-preview input")).to_have_count(1)  # a text field to begin with
        page.get_by_label("Label").fill("Phase")
        expect(page.locator(".cf-preview .field-name")).to_have_text("Phase")
        page.locator(".modal select").first.select_option("select")
        expect(page.locator(".cf-preview select")).to_have_count(1)
        expect(page.locator(".opt-row")).to_have_count(2)
        page.get_by_label("Choice 1 name").fill("Planned")
        page.get_by_label("Choice 2 name").fill("Building")
        page.get_by_label("Choice 2 colour").select_option("orange")
        page.get_by_role("button", name="+ Add option").click()
        page.get_by_label("Choice 3 name").fill("Live")
        page.get_by_label("Choice 3 colour").select_option("green")
        expect(page.locator(".cf-preview select option")).to_have_text(["\u2014 none \u2014", "Planned", "Building", "Live"])  # follows every keystroke
        page.get_by_label("Move choice 3 up").click()
        expect(page.locator(".cf-preview select option")).to_have_text(["\u2014 none \u2014", "Planned", "Live", "Building"])
        page.locator(".cf-preview select").select_option("Live")  # the preview is a working control and typing in it does not rebuild it
        expect(page.locator(".cf-preview select")).to_have_value("Live")
        page.get_by_label("Description (optional)").fill("Where the work stands")
        expect(page.locator(".cf-preview")).to_contain_text("Where the work stands")
        page.get_by_label("Choice 3 name").fill("planned")  # repeats Planned ignoring case
        page.get_by_role("button", name="Create field").click()
        self.assertIn("same name", page.evaluate("document.activeElement.validationMessage"))
        page.get_by_label("Choice 3 name").fill("Building")
        page.get_by_role("button", name="Create field").click()
        expect(page.locator(".toast.ok", has_text="Field created")).to_have_count(1)
        row = page.locator("tr.cf-row", has_text="Phase")
        expect(row.locator(".cf-opt")).to_have_text(["Planned", "Live", "Building"])
        expect(row.locator(".cf-opt.cf-orange")).to_have_text("Building")
        self.assert_clean_text(page, "project fields")
        # a manager picks a value; it shows as a coloured chip in the project header
        page = self.open("alice", "#/p/INT/settings")
        self.settle(page)
        expect(page.get_by_label("Phase").locator("option")).to_have_text(["\u2014 none \u2014", "Planned", "Live", "Building"])
        page.get_by_label("Phase").select_option("Building")
        page.get_by_role("button", name="Save changes").click()
        expect(page.locator(".toast.ok")).to_contain_text("Project saved")
        self.assertEqual(api(TOKENS["alice"], "GET", "/projects/INT")[1]["custom_fields"]["phase"], "Building")
        self.settle(page)
        expect(page.locator(".cf-summary .cf-opt.cf-orange")).to_have_text("Building")

    def test_renaming_an_option_moves_the_projects_and_dropping_a_used_one_is_refused(self):
        self.make_field("tier", "select", options=[{"label": "Gold", "color": "orange"}, {"label": "Silver", "color": "gray"}])
        status, _ = api(TOKENS["alice"], "PATCH", "/projects/INT", {"custom_fields": {"tier": "Gold"}})
        self.assertEqual(status, 200)
        page = self.open("prem", "#/fields")
        page.locator("tr.cf-row", has_text="Tier").get_by_role("button", name="Edit", exact=True).click()
        expect(page.locator(".modal select[disabled]")).to_have_count(1)  # the type cannot change
        expect(page.get_by_label("Choice 1 name")).to_have_value("Gold")
        page.get_by_label("Choice 1 name").fill("Platinum")
        page.get_by_label("Choice 1 colour").select_option("violet")
        page.get_by_role("button", name="Save changes").click()
        expect(page.locator(".toast.ok", has_text="Field saved")).to_have_count(1)
        self.assertEqual(api(TOKENS["alice"], "GET", "/projects/INT")[1]["custom_fields"]["tier"], "Platinum")  # followed the rename
        expect(page.locator("tr.cf-row", has_text="Tier").locator(".cf-opt.cf-violet")).to_have_text("Platinum")
        # Platinum is in use now: removing it is refused with the projects named, and nothing changes
        page.locator("tr.cf-row", has_text="Tier").get_by_role("button", name="Edit", exact=True).click()
        page.get_by_label("Remove choice 1").click()
        page.get_by_role("button", name="Save changes").click()
        expect(page.locator(".toast.error")).to_contain_text("INT")
        self.assertEqual([o["label"] for o in api(TOKENS["prem"], "GET", "/project-fields")[1]["items"][-1]["options"]], ["Platinum", "Silver"])
        # the activity trail explains the rename
        feed = api(TOKENS["prem"], "GET", "/activity")[1]["items"]
        self.assertTrue(any(a["action"] == "project_field.updated" and a["details"].get("renamed_options") == {"Gold": "Platinum"} for a in feed))

    @staticmethod
    def save_settings(page):
        """Click Save and wait for the server's answer and for the settings form to be drawn again.

        Toasts linger, so they cannot tell one save from the next; and the form is rebuilt after every save, which
        would swallow anything typed in the meantime."""
        page.evaluate("document.querySelector('.cf-grid').dataset.stale = '1'")
        with page.expect_response(lambda r: r.request.method == "PATCH" and r.url.endswith("/api/projects/INT")) as saved:
            page.get_by_role("button", name="Save changes").click()
        assert saved.value.status == 200, saved.value.status
        page.wait_for_selector(".cf-grid:not([data-stale])")
        page.wait_for_load_state("networkidle")

    def test_date_and_yes_no_fields_on_the_project_settings(self):
        self.make_field("kickoff", "date", label="Kick-off")
        self.make_field("nda", "checkbox", label="NDA signed")
        page = self.open("alice", "#/p/INT/settings")
        self.settle(page)
        expect(page.get_by_label("Kick-off")).to_have_attribute("type", "date")
        expect(page.get_by_label("Kick-off")).to_have_attribute("min", "1900-01-01")
        expect(page.get_by_label("NDA signed")).not_to_be_checked()
        calls = []
        page.on("request", lambda r: calls.append(r.post_data) if r.method == "PATCH" else None)
        page.get_by_label("Client").fill("Initech")  # an untouched yes/no must not become a recorded "no"
        self.save_settings(page)
        self.assertNotIn("nda", calls[-1])
        self.assertNotIn("kickoff", calls[-1])
        self.addCleanup(lambda: api(TOKENS["alice"], "PATCH", "/projects/INT", {"custom_fields": {"client": None}}))
        self.assertIsNone(api(TOKENS["alice"], "GET", "/projects/INT")[1]["custom_fields"]["nda"])
        self.settle(page)
        page.get_by_label("Kick-off").fill("2026-11-02")
        page.get_by_label("NDA signed").check()
        self.save_settings(page)
        values = api(TOKENS["alice"], "GET", "/projects/INT")[1]["custom_fields"]
        self.assertEqual((values["kickoff"], values["nda"]), ("2026-11-02", True))
        self.settle(page)
        expect(page.locator(".cf-summary")).to_contain_text("\u2713 Yes")
        expect(page.locator(".cf-summary")).to_contain_text("2 Nov")
        page.get_by_label("NDA signed").uncheck()  # ticked, then unticked: an explicit "no"
        self.save_settings(page)
        self.assertIs(api(TOKENS["alice"], "GET", "/projects/INT")[1]["custom_fields"]["nda"], False)
        self.settle(page)
        expect(page.locator(".cf-pair", has_text="NDA signed")).to_contain_text("No")
        page.evaluate("location.hash = '#/p/INT/activity'")
        self.settle(page)
        expect(page.locator("#view")).to_contain_text("NDA signed: Yes \u2192 No")
        self.assert_clean_text(page, "activity")

    def test_the_designer_hides_required_for_a_yes_no_field_and_explains_dates(self):
        page = self.open("prem", "#/fields")
        page.get_by_text("+ New field").click()
        page.locator(".modal select").first.select_option("checkbox")
        expect(page.get_by_text("Required when creating a project")).to_be_hidden()
        expect(page.locator(".cf-preview input[type=checkbox]")).to_have_count(1)
        page.locator(".modal select").first.select_option("date")
        expect(page.locator(".cf-preview input[type=date]")).to_have_count(1)
        expect(page.get_by_text("between 1900 and 2100")).to_be_visible()
        page.locator(".modal select").first.select_option("number")
        expect(page.get_by_text("Required when creating a project")).to_be_visible()

    def test_fields_are_reordered_with_the_arrows_and_by_dragging_and_everything_follows(self):
        original = self.field_keys()
        self.addCleanup(lambda: api(TOKENS["prem"], "POST", "/project-fields/reorder", {"keys": original}))
        self.assertEqual(original[:3], ["client", "budget_usd", "wiki"])
        page = self.open("prem", "#/fields")
        expect(page.locator("tr.cf-row").first.locator(".mv-up")).to_be_disabled()
        expect(page.locator("tr.cf-row").last.locator(".mv-down")).to_be_disabled()
        page.get_by_role("button", name="Move Wiki up").click()
        expect(page.locator(".toast.ok", has_text="Order saved")).to_have_count(1)
        self.assertEqual(self.field_keys(), ["client", "wiki", "budget_usd"])
        expect(page.locator("tr.cf-row code")).to_have_text(["client", "wiki", "budget_usd"])  # redrawn at once
        self.assertEqual(page.evaluate("document.activeElement.getAttribute('aria-label')"), "Move Wiki up")  # focus stays on the control being used
        page.get_by_role("button", name="Move Wiki up").click()
        expect(page.locator("tr.cf-row code")).to_have_text(["wiki", "client", "budget_usd"])
        self.assertEqual(self.field_keys(), ["wiki", "client", "budget_usd"])
        # drag the last row onto the top of the first
        page.locator("tr.cf-row[data-key=budget_usd] .drag-handle").drag_to(page.locator("tr.cf-row[data-key=wiki]"), target_position={"x": 60, "y": 3})
        expect(page.locator("tr.cf-row code")).to_have_text(["budget_usd", "wiki", "client"])
        expect(page.locator(".toast.ok", has_text="Order saved").last).to_be_visible()
        self.assertEqual(self.field_keys(), ["budget_usd", "wiki", "client"])
        self.assertEqual(page.locator(".cf-row.dragging, .cf-row.drop-before, .cf-row.drop-after").count(), 0)
        # and drop below a row
        target = page.locator("tr.cf-row[data-key=client]")
        page.locator("tr.cf-row[data-key=budget_usd] .drag-handle").drag_to(target, target_position={"x": 60, "y": target.bounding_box()["height"] - 4})
        expect(page.locator("tr.cf-row code")).to_have_text(["wiki", "client", "budget_usd"])
        # the project form and the order of the real values follow
        page = self.open("alice", "#/p/INT/settings")
        self.settle(page)
        self.assertEqual(page.locator(".cf-grid label.field").evaluate_all("els => els.map(e => e.firstChild.textContent.trim())"), ["Wiki", "Client", "Budget (USD)"])

    def test_a_stale_order_is_refused_and_the_screen_reloads_the_real_list(self):
        original = self.field_keys()
        page = self.open("prem", "#/fields")
        self.make_field("surprise", "text")  # another admin adds a field after this screen loaded
        page.get_by_role("button", name="Move Wiki up").click()
        expect(page.locator(".toast.error")).to_contain_text("every existing field")
        expect(page.locator("tr.cf-row code")).to_have_text(original + ["surprise"])  # reloaded, nothing was moved
        self.assertEqual(self.field_keys(), original + ["surprise"])

    def test_viewers_and_managers_get_no_ordering_controls(self):
        for user in ("alice", "erin"):
            page = self.open(user, "#/p/INT/settings")
            self.settle(page)
            expect(page.locator(".drag-handle")).to_have_count(0)

    def test_hostile_option_names_are_text_not_markup(self):
        evil = "<img src=x onerror=window.__pwned=1>"
        self.make_field("risk", "select", options=[evil, {"label": "Fine", "color": "green"}])
        api(TOKENS["alice"], "PATCH", "/projects/INT", {"custom_fields": {"risk": evil}})
        page = self.open("prem", "#/fields")
        expect(page.locator("tr.cf-row", has_text="Risk").locator(".cf-opt").first).to_have_text(evil)
        page.locator("tr.cf-row", has_text="Risk").get_by_role("button", name="Edit", exact=True).click()
        expect(page.get_by_label("Choice 1 name")).to_have_value(evil)
        expect(page.locator(".cf-preview select option").nth(1)).to_have_text(evil)
        page.keyboard.press("Escape")
        page = self.open("alice", "#/p/INT/board")
        self.settle(page)
        expect(page.locator(".cf-summary .cf-opt")).to_have_text(evil)
        self.assertEqual(page.locator("#view img").count(), 0)
        self.assertEqual(page.evaluate("typeof window.__pwned"), "undefined")

    def test_the_designer_and_the_table_fit_a_phone(self):
        self.make_field("phase", "select", options=[{"label": "Option number %d" % i, "color": "blue"} for i in range(12)])
        page = self.open("prem", viewport={"width": 390, "height": 800})
        page.evaluate("location.hash = '#/fields'")
        self.settle(page)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - window.innerWidth"), 1)
        page.locator("tr.cf-row", has_text="Phase").get_by_role("button", name="Edit", exact=True).click()
        modal = page.locator(".modal")
        self.assertLessEqual(modal.evaluate("e => e.scrollWidth - e.clientWidth"), 1, "the dialog must not scroll sideways")
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - window.innerWidth"), 1)
