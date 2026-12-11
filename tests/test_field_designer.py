"""Custom project fields, second round: dropdown / date / yes-no types, option renaming, ordering, and the v2 -> v3 upgrade."""

import json
import os
import sqlite3

from test_project_fields import FieldsBase

from zylker_pm import db
from zylker_pm.config import Config
from zylker_pm.db import init_db

STAGES = [{"label": "Discovery", "color": "blue"}, {"label": "Build", "color": "orange"}, {"label": "Shipped", "color": "green"}]


class DropdownBase(FieldsBase):
    def stage(self, key="stage", options=None, **extra):
        return self.make_field(key, "select", options=STAGES if options is None else options, **extra)

    def set(self, value, key="stage", project="WEB"):
        return self.client("alice").patch("/api/projects/" + project, {"custom_fields": {key: value}})


class DropdownDefinitionTests(DropdownBase):
    def test_create_keeps_order_and_defaults_the_colour(self):
        f = self.stage(options=["Low", {"label": "High", "color": "red"}])
        self.assertEqual(f["type"], "select")
        self.assertEqual(f["options"], [{"label": "Low", "color": "gray"}, {"label": "High", "color": "red"}])
        self.assertEqual((f["max_length"], f["decimals"], f["min_value"]), (None, None, None))
        self.assertIsNone(self.make_field("client")["options"])  # only dropdowns carry options
        self.assertEqual(self.ok(self.client("vera").get("/api/project-fields"))["items"][0]["options"], f["options"])
        meta = self.ok(self.client("vera").get("/api/meta"))["project_field_limits"]
        self.assertEqual((meta["max_options"], meta["max_option_length"], meta["option_colors"][0]), (20, 40, "gray"))

    def test_options_are_required_for_a_dropdown_and_refused_for_anything_else(self):
        r = self.field("stage", "select")
        self.assertEqual(r.status, 422)
        self.assertIn("options", r.json["error"]["details"])
        for kind in ("text", "number", "url", "date", "checkbox"):
            r = self.field("f_" + kind, kind, options=["A"])
            self.assertEqual(r.status, 422, kind)
            self.assertIn("only applies to dropdown", r.json["error"]["details"]["options"])

    def test_bad_option_lists_are_refused_with_every_problem_listed(self):
        cases = [
            ("not a list", "options"),
            ([], "options"),
            (["x"] * 21, "options"),
            (["a" + str(i) for i in range(21)], "options"),
            ([7], "options[0]"),
            ([{"label": 7}], "options[0].label"),
            ([{"label": ""}], "options[0].label"),
            ([{"label": "   "}], "options[0].label"),
            ([{"label": "x" * 41}], "options[0].label"),
            ([{"label": "two\nlines"}], "options[0].label"),
            ([{"label": "A"}, {"label": "a"}], "options[1].label"),
            ([{"label": "A", "color": "pink"}], "options[0].color"),
            ([{"label": "A", "shade": 1}], "options[0].shade"),
            ([{"label": "A", "was": "A"}], "options[0].was"),  # nothing to rename on a new field
        ]
        for options, where in cases:
            r = self.field("stage", "select", options=options)
            self.assertEqual(r.status, 422, options)
            self.assertIn(where, r.json["error"]["details"], options)
        r = self.field("stage", "select", options=[{"label": ""}, {"label": "B", "color": "pink"}], description="d" * 201)
        self.assertEqual(sorted(r.json["error"]["details"]), ["description", "options[0].label", "options[1].color"])
        self.assertEqual(self.field("stage", "select", options=["x" * 40] * 1).status, 201)  # boundary is inclusive

    def test_up_to_twenty_options(self):
        f = self.stage(options=["Option %02d" % i for i in range(20)])
        self.assertEqual(len(f["options"]), 20)

    def test_unicode_and_markup_labels_are_stored_verbatim(self):
        f = self.stage(options=["Café ☕", "<b>bold</b>"])
        self.assertEqual([o["label"] for o in f["options"]], ["Café ☕", "<b>bold</b>"])
        self.make_project("WEB")
        self.assertEqual(self.ok(self.set("<b>bold</b>"))["custom_fields"]["stage"], "<b>bold</b>")

    def test_a_dropdown_cannot_be_required_to_have_options_it_does_not_have(self):
        self.stage()
        r = self.admin.patch("/api/project-fields/stage", {"max_length": 5})
        self.assertIn("max_length", r.json["error"]["details"])
        self.make_field("client")
        r = self.admin.patch("/api/project-fields/client", {"options": ["A"]})
        self.assertIn("only applies to dropdown", r.json["error"]["details"]["options"])


class DropdownValueTests(DropdownBase):
    def setUp(self):
        super().setUp()
        self.stage()
        self.make_project("WEB")

    def test_accepts_an_option_and_stores_its_own_capitalisation(self):
        self.assertEqual(self.ok(self.set("Build"))["custom_fields"]["stage"], "Build")
        self.assertEqual(self.ok(self.set("  shipped "))["custom_fields"]["stage"], "Shipped")
        self.assertEqual(self.ok(self.set("DISCOVERY"))["custom_fields"]["stage"], "Discovery")
        self.assertEqual(self.values()["stage"], "Discovery")

    def test_refuses_anything_that_is_not_an_option(self):
        for bad in ("Nope", "Buil", "Build, Shipped", 5, True, ["Build"], {"label": "Build"}, "Bu\nild", "Bu\x00ild"):
            r = self.set(bad)
            self.assertEqual(r.status, 422, repr(bad))
            self.assertIn("custom_fields.stage", r.json["error"]["details"])
        self.assertIn("must be one of: Discovery, Build, Shipped", self.set("Nope").json["error"]["details"]["custom_fields.stage"])
        self.assertIsNone(self.values()["stage"])

    def test_the_error_message_stays_short_even_with_many_long_options(self):
        self.make_field("big", "select", options=["o" * 38 + "%02d" % i for i in range(20)])
        message = self.set("nope", "big").json["error"]["details"]["custom_fields.big"]
        self.assertLessEqual(len(message), 300)

    def test_blank_and_null_clear_the_value(self):
        self.ok(self.set("Build"))
        self.assertIsNone(self.ok(self.set(None))["custom_fields"]["stage"])
        self.ok(self.set("Build"))
        self.assertIsNone(self.ok(self.set("  "))["custom_fields"]["stage"])

    def test_required_dropdown_rules(self):
        self.stage("tier", options=["Gold", "Silver"], label="Tier", required=True)
        self.assertEqual(self.project("NEW").status, 422)
        self.ok(self.project("NEW", {"tier": "gold"}), 201)
        self.assertEqual(self.values("NEW")["tier"], "Gold")
        r = self.set(None, "tier", "NEW")
        self.assertEqual(r.status, 422)
        self.assertIn("required", r.json["error"]["details"]["custom_fields.tier"])
        self.ok(self.set("Silver", "tier", "NEW"))

    def test_changes_are_audited_and_searchable(self):
        self.ok(self.set("Build"))
        self.ok(self.set("Shipped"))
        feed = self.ok(self.client("bob").get("/api/projects/WEB/activity"))["items"]
        self.assertEqual(feed[0]["details"]["changes"], {"custom_fields.stage": ["Build", "Shipped"]})
        found = self.ok(self.client("bob").get("/api/projects", query={"q": "shipp"}))["items"]
        self.assertEqual([p["key"] for p in found], ["WEB"])
        self.assertEqual(self.ok(self.client("bob").get("/api/projects", query={"q": "discov"}))["items"], [])


class DropdownEditingTests(DropdownBase):
    def setUp(self):
        super().setUp()
        self.stage()
        self.make_project("WEB")
        self.make_project("APP")
        self.make_project("OPS")
        self.ok(self.set("Build", project="WEB"))
        self.ok(self.set("Build", project="APP"))
        self.ok(self.set("Shipped", project="OPS"))

    def patch(self, options, **extra):
        return self.admin.patch("/api/project-fields/stage", {"options": options, **extra})

    def test_adding_recolouring_and_reordering_never_touch_values(self):
        f = self.ok(self.patch([{"label": "Shipped", "color": "violet"}, {"label": "Build", "color": "red"}, {"label": "Discovery"}, {"label": "Idea", "color": "blue"}]))
        self.assertEqual([(o["label"], o["color"]) for o in f["options"]], [("Shipped", "violet"), ("Build", "red"), ("Discovery", "gray"), ("Idea", "blue")])
        self.assertEqual((self.values("WEB")["stage"], self.values("OPS")["stage"]), ("Build", "Shipped"))

    def test_an_option_in_use_cannot_be_dropped(self):
        r = self.patch([{"label": "Discovery"}, {"label": "Shipped"}])  # Build is gone, two projects hold it
        self.assertEqual((r.status, r.error_code), (409, "existing_values_invalid"))
        self.assertEqual(r.json["error"]["details"], {"projects": ["APP", "WEB"], "count": 2})
        stored = self.ok(self.admin.get("/api/project-fields"))["items"][0]["options"]
        self.assertEqual([o["label"] for o in stored], ["Discovery", "Build", "Shipped"])  # nothing changed
        self.assertEqual(self.values("WEB")["stage"], "Build")

    def test_an_unused_option_can_be_dropped(self):
        f = self.ok(self.patch([{"label": "Build"}, {"label": "Shipped"}]))
        self.assertEqual([o["label"] for o in f["options"]], ["Build", "Shipped"])

    def test_renaming_moves_every_project_to_the_new_label(self):
        f = self.ok(self.patch([{"label": "Discovery"}, {"label": "In development", "color": "orange", "was": "Build"}, {"label": "Shipped"}]))
        self.assertEqual([o["label"] for o in f["options"]], ["Discovery", "In development", "Shipped"])
        self.assertEqual((self.values("WEB")["stage"], self.values("APP")["stage"], self.values("OPS")["stage"]), ("In development", "In development", "Shipped"))
        self.assertEqual(self.set("Build").status, 422)  # the old label is gone
        entry = next(a for a in self.ok(self.admin.get("/api/activity"))["items"] if a["action"] == "project_field.updated")
        self.assertEqual(entry["details"]["renamed_options"], {"Build": "In development"})
        self.assertEqual(entry["details"]["values_moved"], 2)
        self.assertEqual(entry["details"]["changes"]["options"][1], ["Discovery (gray)", "In development (orange)", "Shipped (gray)"])  # a replaced list defaults omitted colours

    def test_two_options_can_swap_labels_in_one_save(self):
        self.ok(self.patch([{"label": "Build", "was": "Shipped"}, {"label": "Shipped", "was": "Build"}, {"label": "Discovery"}]))
        self.assertEqual((self.values("WEB")["stage"], self.values("OPS")["stage"]), ("Shipped", "Build"))

    def test_rename_and_drop_in_one_save_and_a_reused_label(self):
        # Discovery is unused and dropped; Build is renamed; a brand-new option takes the label "Build"
        self.ok(self.patch([{"label": "Building", "was": "Build"}, {"label": "Build"}, {"label": "Shipped"}]))
        self.assertEqual(self.values("WEB")["stage"], "Building")
        self.assertEqual(self.ok(self.set("Build"))["custom_fields"]["stage"], "Build")

    def test_a_rename_that_is_a_no_op_changes_nothing(self):
        before = self.ok(self.admin.get("/api/project-fields"))["items"][0]
        after = self.ok(self.patch([{"label": o["label"], "color": o["color"], "was": o["label"]} for o in before["options"]]))
        self.assertEqual(before["updated_at"], after["updated_at"])
        audit = [a for a in self.ok(self.admin.get("/api/activity"))["items"] if a["action"] == "project_field.updated"]
        self.assertEqual(audit, [])

    def test_was_must_name_a_current_option_once(self):
        for options, where in (
            ([{"label": "X", "was": "Nope"}], "options[0].was"),
            ([{"label": "X", "was": 5}], "options[0].was"),
            ([{"label": "X", "was": "build"}], "options[0].was"),  # exact match only
            ([{"label": "X", "was": "Build"}, {"label": "Y", "was": "Build"}], "options[1].was"),
        ):
            r = self.patch(options)
            self.assertEqual(r.status, 422, options)
            self.assertIn(where, r.json["error"]["details"])
        self.assertEqual(self.values("WEB")["stage"], "Build")

    def test_a_refused_save_changes_nothing_not_even_the_other_settings(self):
        r = self.patch([{"label": "Discovery"}], label="Renamed", description="new help")  # drops Build, which is in use
        self.assertEqual(r.status, 409)
        f = self.ok(self.admin.get("/api/project-fields"))["items"][0]
        self.assertEqual((f["label"], f["description"], len(f["options"])), ("Stage", "", 3))

    def test_values_follow_a_rename_even_when_the_label_changes_only_in_case(self):
        self.ok(self.patch([{"label": "discovery"}, {"label": "BUILD", "was": "Build"}, {"label": "Shipped"}]))
        self.assertEqual(self.values("WEB")["stage"], "BUILD")

    def test_projects_survive_in_the_project_list_and_portfolio(self):
        self.ok(self.patch([{"label": "Discovery"}, {"label": "Underway", "was": "Build"}, {"label": "Shipped"}]))
        listed = {p["key"]: p["custom_fields"]["stage"] for p in self.ok(self.client("vera").get("/api/projects"))["items"]}
        self.assertEqual(listed, {"APP": "Underway", "OPS": "Shipped", "WEB": "Underway"})


class DateTests(FieldsBase):
    def setUp(self):
        super().setUp()
        self.make_field("kickoff", "date", label="Kick-off")
        self.make_project("WEB")

    def set(self, value):
        return self.client("alice").patch("/api/projects/WEB", {"custom_fields": {"kickoff": value}})

    def test_stores_a_real_calendar_date(self):
        for good in ("2026-10-16", "2024-02-29", "1900-01-01", "2100-12-31", "  2026-10-17  "):
            self.assertEqual(self.set(good).status, 200, good)
        self.assertEqual(self.values()["kickoff"], "2026-10-17")

    def test_refuses_everything_else(self):
        for bad in ("2026-02-30", "2025-02-29", "2026-13-01", "2026-1-5", "16/10/2026", "2026-10-16T09:00:00", "2026-10-16Z", "Oct 16 2026",
                    "1899-12-31", "2101-01-01", "0001-01-01", "9999-12-31", "२०२६-१०-१६", 20261016, True, ["2026-10-16"], "2026-10-16\n2026-10-17"):
            r = self.set(bad)
            self.assertEqual(r.status, 422, repr(bad))
            self.assertIn("custom_fields.kickoff", r.json["error"]["details"])
        self.assertIsNone(self.values()["kickoff"])

    def test_clear_and_audit(self):
        self.ok(self.set("2026-11-02"))
        self.ok(self.set("2026-11-09"))
        self.assertIsNone(self.ok(self.set(None))["custom_fields"]["kickoff"])
        changes = [a["details"]["changes"] for a in self.ok(self.client("bob").get("/api/projects/WEB/activity"))["items"][:3]]
        self.assertEqual(changes[0], {"custom_fields.kickoff": ["2026-11-09", None]})
        self.assertEqual(changes[1], {"custom_fields.kickoff": ["2026-11-02", "2026-11-09"]})

    def test_a_date_field_has_no_extra_settings(self):
        for extra in ({"max_length": 5}, {"decimals": 1}, {"options": ["a"]}):
            self.assertEqual(self.field("d2", "date", **extra).status, 422, extra)


class CheckboxTests(FieldsBase):
    def setUp(self):
        super().setUp()
        self.make_field("nda", "checkbox", label="NDA signed")
        self.make_project("WEB")

    def set(self, value):
        return self.client("alice").patch("/api/projects/WEB", {"custom_fields": {"nda": value}})

    def test_true_false_and_not_answered_are_three_different_things(self):
        self.assertIsNone(self.values()["nda"])
        self.assertIs(self.ok(self.set(True))["custom_fields"]["nda"], True)
        self.assertIs(self.ok(self.set(False))["custom_fields"]["nda"], False)
        self.assertIs(self.values()["nda"], False)  # unticked after being ticked is an answer, not "empty"
        self.assertIsNone(self.ok(self.set(None))["custom_fields"]["nda"])

    def test_only_real_booleans_are_accepted(self):
        for bad in ("true", "false", "yes", "", 1, 0, 1.0, [True], {"v": True}, "on"):
            r = self.set(bad)
            self.assertEqual(r.status, 422, repr(bad))
            self.assertIn("true or false", r.json["error"]["details"]["custom_fields.nda"])

    def test_a_checkbox_cannot_be_required(self):
        r = self.field("must", "checkbox", required=True)
        self.assertEqual(r.status, 422)
        self.assertIn("required", r.json["error"]["details"])
        self.ok(self.field("fine", "checkbox", required=False), 201)
        r = self.admin.patch("/api/project-fields/nda", {"required": True})
        self.assertEqual(r.status, 422)

    def test_create_with_a_value_and_audit_trail(self):
        self.ok(self.project("APP", {"nda": False}), 201)
        self.assertIs(self.values("APP")["nda"], False)
        self.ok(self.set(True))
        self.ok(self.set(False))
        feed = [a["details"]["changes"] for a in self.ok(self.client("bob").get("/api/projects/WEB/activity"))["items"][:2]]
        self.assertEqual(feed, [{"custom_fields.nda": [True, False]}, {"custom_fields.nda": [None, True]}])

    def test_unchanged_values_are_not_written_or_audited(self):
        self.ok(self.set(True))
        count = len(self.ok(self.client("bob").get("/api/projects/WEB/activity"))["items"])
        self.ok(self.set(True))
        self.assertEqual(len(self.ok(self.client("bob").get("/api/projects/WEB/activity"))["items"]), count)

    def test_search_ignores_checkboxes(self):
        self.ok(self.set(True))
        self.assertEqual(self.ok(self.client("bob").get("/api/projects", query={"q": "1"}))["items"], [])

    def test_values_are_removed_with_the_field(self):
        self.ok(self.set(True))
        self.assertEqual(self.admin.delete("/api/project-fields/nda", query={"confirm": "nda"}).status, 204)
        conn = sqlite3.connect(self.config.db_path)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM project_field_values").fetchone()[0], 0)
        conn.close()


class MixedProjectTests(DropdownBase):
    def test_one_422_lists_problems_of_every_new_type_together(self):
        self.stage()
        self.make_field("kickoff", "date")
        self.make_field("nda", "checkbox")
        self.make_project("WEB")
        r = self.client("alice").patch("/api/projects/WEB", {"name": "", "custom_fields": {"stage": "Nope", "kickoff": "tomorrow", "nda": "yes", "ghost": 1}})
        self.assertEqual(sorted(r.json["error"]["details"]), ["custom_fields.ghost", "custom_fields.kickoff", "custom_fields.nda", "custom_fields.stage", "name"])
        ok = self.ok(self.client("alice").patch("/api/projects/WEB", {"custom_fields": {"stage": "build", "kickoff": "2026-11-02", "nda": True}}))
        self.assertEqual(ok["custom_fields"], {"stage": "Build", "kickoff": "2026-11-02", "nda": True})

    def test_a_field_added_later_does_not_break_existing_projects(self):
        self.make_project("WEB")
        self.stage(required=True)  # required, but WEB predates it
        self.make_field("nda", "checkbox")
        self.assertEqual(self.values()["stage"], None)
        self.ok(self.client("alice").patch("/api/projects/WEB", {"name": "Renamed"}))


class OrderingTests(FieldsBase):
    def setUp(self):
        super().setUp()
        for key in ("client", "budget", "wiki", "stage"):
            self.make_field(key, {"budget": "number", "wiki": "url", "stage": "date"}.get(key, "text"))

    def keys(self, user="vera"):
        return [f["key"] for f in self.ok(self.client(user).get("/api/project-fields"))["items"]]

    def reorder(self, keys, user="admin"):
        return self.client(user).post("/api/project-fields/reorder", {"keys": keys})

    def test_new_fields_go_last_and_reordering_is_returned_and_remembered(self):
        self.assertEqual(self.keys(), ["client", "budget", "wiki", "stage"])
        body = self.ok(self.reorder(["stage", "client", "wiki", "budget"]))
        self.assertEqual([f["key"] for f in body["items"]], ["stage", "client", "wiki", "budget"])
        self.assertEqual(self.keys(), ["stage", "client", "wiki", "budget"])
        self.make_field("extra")
        self.assertEqual(self.keys()[-1], "extra")
        self.admin.delete("/api/project-fields/client", query={"confirm": "client"})
        self.assertEqual(self.keys(), ["stage", "wiki", "budget", "extra"])
        self.make_field("client")  # a re-created field is new, so it goes last
        self.assertEqual(self.keys()[-1], "client")

    def test_every_view_follows_the_order(self):
        self.make_project("WEB")
        self.ok(self.reorder(["wiki", "stage", "budget", "client"]))
        self.assertEqual(list(self.values().keys()), ["wiki", "stage", "budget", "client"])
        listed = self.ok(self.client("bob").get("/api/projects"))["items"][0]["custom_fields"]
        self.assertEqual(list(listed), ["wiki", "stage", "budget", "client"])

    def test_only_admins_reorder(self):
        for user in ("alice", "bob", "vera"):
            r = self.reorder(["stage", "client", "wiki", "budget"], user)
            self.assertEqual((r.status, r.error_code), (403, "insufficient_role"), user)
        self.assertEqual(self.client().post("/api/project-fields/reorder", {"keys": []}).status, 401)
        self.assertEqual(self.keys(), ["client", "budget", "wiki", "stage"])

    def test_the_list_must_name_every_field_exactly_once(self):
        for bad in ([], ["client"], ["client", "budget", "wiki"], ["client", "budget", "wiki", "stage", "extra"], ["client", "client", "wiki", "stage"],
                    ["client", "budget", "wiki", "nope"], "client", None, 5, [1, 2, 3, 4], ["client", "budget", "wiki", ["stage"]]):
            r = self.client("admin").post("/api/project-fields/reorder", {"keys": bad})
            self.assertEqual(r.status, 422, repr(bad))
            self.assertIn("keys", r.json["error"]["details"])
        self.assertEqual(self.admin.post("/api/project-fields/reorder", {}).status, 422)
        self.assertEqual(self.admin.post("/api/project-fields/reorder", {"keys": [], "x": 1}).status, 422)
        self.assertEqual(self.keys(), ["client", "budget", "wiki", "stage"])  # all refused, nothing moved

    def test_a_stale_list_is_refused_after_someone_adds_a_field(self):
        stale = self.keys()
        self.make_field("added")
        self.assertEqual(self.reorder(list(reversed(stale))).status, 422)

    def test_audit_entry_only_when_the_order_really_changed(self):
        self.ok(self.reorder(["client", "budget", "wiki", "stage"]))  # same order: no-op
        self.ok(self.reorder(["stage", "wiki", "budget", "client"]))
        actions = [(a["action"], a["details"]) for a in self.ok(self.admin.get("/api/activity"))["items"] if a["action"] == "project_field.reordered"]
        self.assertEqual(actions, [("project_field.reordered", {"order": ["stage", "wiki", "budget", "client"]})])

    def test_order_of_one_field_and_of_none(self):
        for key in ("budget", "wiki", "stage"):
            self.admin.delete("/api/project-fields/" + key, query={"confirm": key})
        self.ok(self.reorder(["client"]))
        self.admin.delete("/api/project-fields/client", query={"confirm": "client"})
        self.assertEqual(self.ok(self.reorder([]))["items"], [])


class UpgradeFromV2Tests(FieldsBase):
    """A database created by the previous release (schema v2: text / number / URL only, no ordering)."""

    def v2_database(self, path):
        conn = sqlite3.connect(path)
        conn.executescript(db.SCHEMA.replace(db.PROJECT_FIELDS_SCHEMA, db.PROJECT_FIELDS_SCHEMA_V2))
        conn.execute("PRAGMA user_version = 2")
        conn.execute("INSERT INTO users (id, username, display_name, role, token_hash, created_at) VALUES (1,'old','Old','admin','h','2026-01-01T00:00:00Z')")
        for pid, key in ((1, "OLD"), (2, "OLD2")):
            conn.execute("INSERT INTO projects (id, key, name, status, owner_id, created_at, updated_at) VALUES (?,?,?,'active',1,'t','t')", (pid, key, key))
        for fid, key, label, kind, extra in (
            (3, "client", "Client", "text", 80),
            (1, "budget", "Budget", "number", 2),
            (2, "wiki", "Wiki", "url", None),
        ):
            conn.execute(
                "INSERT INTO project_fields (id, key, label, type, max_length, decimals, created_at, updated_at) VALUES (?,?,?,?,?,?,'t','t')",
                (fid, key, label, kind, extra if kind == "text" else None, extra if kind == "number" else None),
            )
        conn.execute("INSERT INTO project_field_values VALUES (1, 3, 'Acme', NULL, 't')")
        conn.execute("INSERT INTO project_field_values VALUES (1, 1, NULL, 1250.5, 't')")
        conn.execute("INSERT INTO project_field_values VALUES (2, 2, 'https://example.com/x', NULL, 't')")
        conn.commit()
        conn.close()

    def rows(self, path, sql):
        conn = sqlite3.connect(path)
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def test_upgrade_keeps_every_field_value_and_the_old_order(self):
        path = os.path.join(self.tmp, "v2.db")
        self.v2_database(path)
        init_db(path)
        fresh = os.path.join(self.tmp, "fresh.db")
        init_db(fresh)
        shape = "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        self.assertEqual(self.rows(path, shape), self.rows(fresh, shape))  # same tables, indexes and constraints as a new install
        self.assertEqual(self.rows(path, "PRAGMA user_version"), [(db.SCHEMA_VERSION,)])
        self.assertEqual(self.rows(path, "SELECT key, type, position, options FROM project_fields ORDER BY position"), [("budget", "number", 1, None), ("wiki", "url", 2, None), ("client", "text", 3, None)])
        self.assertEqual(
            self.rows(path, "SELECT project_id, field_id, text_value, number_value FROM project_field_values ORDER BY project_id, field_id"),
            [(1, 1, None, 1250.5), (1, 3, "Acme", None), (2, 2, "https://example.com/x", None)],
        )
        self.assertEqual(self.rows(path, "PRAGMA foreign_key_check"), [])
        self.assertEqual(self.rows(path, "SELECT COUNT(*) FROM projects"), [(2,)])
        init_db(path)  # a second run is a no-op
        self.assertEqual(self.rows(path, shape), self.rows(fresh, shape))

    def test_the_upgraded_database_works_through_the_api_including_the_new_types(self):
        from helpers import Client

        from zylker_pm.app import App
        from zylker_pm.services import users

        path = os.path.join(self.tmp, "v2b.db")
        self.v2_database(path)
        init_db(path)
        app = App(Config(db_path=path), clock=lambda: self.now)
        with app.session() as ctx:
            _, token = users.create_user(ctx, {"username": "root", "display_name": "Root", "role": "admin"})
        c = Client(app, token)
        old = self.ok(c.get("/api/projects/OLD"))["custom_fields"]
        self.assertEqual(old, {"budget": 1250.5, "wiki": None, "client": "Acme"})  # in the previous release's order
        self.ok(c.post("/api/project-fields", {"key": "stage", "label": "Stage", "type": "select", "options": ["A", "B"]}), 201)
        self.ok(c.post("/api/project-fields", {"key": "nda", "label": "NDA", "type": "checkbox"}), 201)
        self.ok(c.patch("/api/projects/OLD", {"custom_fields": {"stage": "b", "nda": True}}))
        self.assertEqual(self.ok(c.get("/api/projects/OLD"))["custom_fields"], {"budget": 1250.5, "wiki": None, "client": "Acme", "stage": "B", "nda": True})
        self.ok(c.post("/api/project-fields/reorder", {"keys": ["nda", "stage", "client", "wiki", "budget"]}))

    def test_deleting_a_field_after_the_upgrade_still_cascades(self):
        path = os.path.join(self.tmp, "v2c.db")
        self.v2_database(path)
        init_db(path)
        from zylker_pm.app import App

        app = App(Config(db_path=path), clock=lambda: self.now)
        with app.session() as ctx:
            from zylker_pm.services import project_fields

            project_fields.delete_field(ctx, "client", "client")
        self.assertEqual(self.rows(path, "SELECT COUNT(*) FROM project_field_values"), [(2,)])

    def test_a_failed_upgrade_leaves_the_v2_database_exactly_as_it_was(self):
        path = os.path.join(self.tmp, "v2broken.db")
        self.v2_database(path)
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE project_fields_v2 (surprise INTEGER)")  # makes the rename step blow up
        conn.commit()
        conn.close()
        before = self.rows(path, "SELECT type, name, sql FROM sqlite_master ORDER BY type, name")
        with self.assertRaises(sqlite3.OperationalError):
            init_db(path)
        self.assertEqual(self.rows(path, "PRAGMA user_version"), [(2,)])
        self.assertEqual(self.rows(path, "SELECT type, name, sql FROM sqlite_master ORDER BY type, name"), before)
        self.assertEqual(self.rows(path, "SELECT COUNT(*) FROM project_field_values"), [(3,)])
        self.assertEqual(self.rows(path, "SELECT COUNT(*) FROM project_fields"), [(3,)])

    def test_the_options_column_is_json_the_api_can_always_read(self):
        self.make_field("stage", "select", options=[{"label": "Zoë", "color": "violet"}])
        raw = self.rows(self.config.db_path, "SELECT options FROM project_fields WHERE key = 'stage'")[0][0]
        self.assertEqual(json.loads(raw), [{"label": "Zoë", "color": "violet"}])
        self.assertIn("Zoë", raw)  # stored as readable UTF-8, not \\u escapes
