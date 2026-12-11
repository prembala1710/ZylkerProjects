"""The API reference: a catalogue and an OpenAPI document generated from the live route table and docs/API.md."""

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from helpers import ApiTestCase, Client

from zylker_pm import __version__
from zylker_pm.app import ROUTES, App
from zylker_pm.config import Config
from zylker_pm.db import init_db
from zylker_pm.services import apidocs, users

DOC = """# API reference

Base path `/api`. JSON in,
JSON out.

*Role* is the minimum role.

| Status | Meaning |
|---|---|
| 400 | Malformed |
| 413 / 415 | Body too large / wrong type |

## Widgets

| Endpoint | Role | Notes |
|---|---|---|
| `GET /api/health` | public | For load balancers |
| `GET /api/widgets` | viewer | `?status=a\\|b` `?q=` Lists widgets. Second sentence |
| `POST /api/widgets` | manager | `{name, size (1-9), tags?: [a, b], owner?}`. Creates one. See *Widget fields* |
| `PATCH /api/widgets/{id}` | manager | `{"state": "open"}` or `{"state": "closed"}` |
| `DELETE /api/widgets/{id}` | admin | Permanent. Requires `?confirm=<ID>` |
| `POST /api/widgets/import` | manager | Body is CSV (`Content-Type: text/csv`) |
| `GET /api/gone` | viewer | Documented but no longer a route |

### Widget fields

`name` (required) · `size`

### `GET /api/widgets` query parameters

`limit=` (default 50) · `sort=` (`name`, `-name`)

## Reports

| Endpoint | Role | Notes |
|---|---|---|
| `GET /api/reports/x` | viewer | |
"""


def fake(method, pattern, role="viewer", public=False):
    return SimpleNamespace(method=method, pattern=pattern, role=role, public=public)


FAKE_ROUTES = [
    fake("GET", "/api/health", "viewer", True),
    fake("GET", "/api/widgets"),
    fake("POST", "/api/widgets", "manager"),
    fake("PATCH", "/api/widgets/{id}", "manager"),
    fake("DELETE", "/api/widgets/{id}", "admin"),
    fake("POST", "/api/widgets/import", "manager"),
    fake("GET", "/api/reports/x"),
    fake("GET", "/api/undocumented", "member"),
]


class ParseTests(unittest.TestCase):
    def setUp(self):
        self.parsed = apidocs.parse_doc(DOC)

    def test_groups_keep_the_order_of_the_file_and_rows_keep_their_role(self):
        self.assertEqual(self.parsed["groups"], ["Widgets", "Reports"])
        e = self.parsed["entries"]
        self.assertEqual(e["GET /api/widgets"]["role"], "viewer")
        self.assertEqual(e["DELETE /api/widgets/{id}"]["group"], "Widgets")
        self.assertEqual(e["GET /api/reports/x"]["group"], "Reports")
        self.assertEqual(e["GET /api/reports/x"]["notes"], "")

    def test_an_escaped_pipe_inside_a_cell_does_not_split_the_cell(self):
        self.assertIn("`?status=a|b`", self.parsed["entries"]["GET /api/widgets"]["notes"])

    def test_the_introduction_and_the_error_table_are_read(self):
        self.assertEqual(self.parsed["intro"], ["Base path `/api`. JSON in, JSON out.", "*Role* is the minimum role."])
        self.assertEqual(self.parsed["errors"], [{"status": "400", "meaning": "Malformed"}, {"status": "413 / 415", "meaning": "Body too large / wrong type"}])

    def test_sections_attach_to_the_endpoint_they_name_or_that_mentions_them(self):
        e = self.parsed["entries"]
        titles = {d["title"] for d in e["POST /api/widgets"]["details"]}
        self.assertEqual(titles, {"Widget fields"})  # mentioned in the notes as *Widget fields*
        self.assertEqual([d["title"] for d in e["GET /api/widgets"]["details"]], ["GET /api/widgets query parameters"])  # named in the heading
        self.assertEqual(e["DELETE /api/widgets/{id}"]["details"], [])

    def test_query_parameters_come_from_notes_and_attached_sections(self):
        e = self.parsed["entries"]["GET /api/widgets"]
        names = [q["name"] for q in apidocs.query_params(e["notes"], e["details"])]
        self.assertEqual(names, ["status", "q", "limit", "sort"])
        d = self.parsed["entries"]["DELETE /api/widgets/{id}"]
        self.assertEqual(apidocs.query_params(d["notes"], []), [{"name": "confirm", "required": True}])
        self.assertEqual(apidocs.query_params("No parameters here, just `code` and a=b outside code", []), [])

    def test_text_that_is_not_a_table_row_is_ignored(self):
        parsed = apidocs.parse_doc("## G\n\n| `GET /api/a` | viewer | n |\nnot a row\n| `FETCH /api/b` | viewer | n |\n| `GET /not-api` | viewer | n |\n| only | two |\n")
        self.assertEqual(list(parsed["entries"]), ["GET /api/a"])

    def test_an_empty_or_heading_only_document_is_fine(self):
        for text in ("", "# Title", "## Group\n"):
            parsed = apidocs.parse_doc(text)
            self.assertEqual(parsed["entries"], {})


class BodyHintTests(unittest.TestCase):
    def test_shorthand_lists_fields_and_marks_the_optional_ones(self):
        hint = apidocs.body_hint("POST", "`{name, size (1-9), tags?: [a, b], owner?}`. Creates one")
        self.assertEqual(hint["fields"], [{"name": "name", "required": True}, {"name": "size", "required": True}, {"name": "tags", "required": False}, {"name": "owner", "required": False}])
        self.assertEqual(hint["example"], {"name": "", "size": ""})  # only what must be sent

    def test_commas_inside_brackets_and_parentheses_do_not_start_a_new_field(self):
        hint = apidocs.body_hint("POST", "`{a (x, y), b?: [1, 2, {c, d}], e}`")
        self.assertEqual([f["name"] for f in hint["fields"]], ["a", "b", "e"])

    def test_a_literal_json_example_is_used_as_it_is(self):
        hint = apidocs.body_hint("PATCH", '`{"blocked_by": "WEB-1"}` or `{"blocks": "WEB-3"}`')
        self.assertEqual(hint["example"], {"blocked_by": "WEB-1"})
        self.assertEqual([(f["name"], f["required"]) for f in hint["fields"]], [("blocked_by", False), ("blocks", False)])  # alternatives: neither is required
        self.assertEqual(apidocs.body_hint("POST", '`{"only": 1}`')["fields"], [{"name": "only", "required": True}])

    def test_names_that_are_obviously_numbers_get_a_number_placeholder(self):
        hint = apidocs.body_hint("POST", "`{hours (0.01-24), estimate_hours, label}`")
        self.assertEqual(hint["example"], {"hours": 1, "estimate_hours": 1, "label": ""})

    def test_only_write_methods_with_braces_have_a_hint(self):
        self.assertIsNone(apidocs.body_hint("GET", "`{a}`"))
        self.assertIsNone(apidocs.body_hint("DELETE", "`{a}`"))
        self.assertIsNone(apidocs.body_hint("POST", "No braces here"))
        self.assertIsNone(apidocs.body_hint("POST", "`{}`"))
        self.assertIsNone(apidocs.body_hint("POST", "`{...}`"))


class SummaryTests(unittest.TestCase):
    def test_summaries_skip_leading_schemas_and_parameter_lists(self):
        cases = {
            "": "",
            "Filters and sorting below": "Filters and sorting below",
            "Permanent. Requires `?confirm=<KEY>`": "Permanent",
            "`{key, name}`. Key: 2-10 chars": "Key: 2-10 chars",
            "`?from=` `?to=` (max 367 days). Daily remaining / scope": "Daily remaining / scope",
            '`{"blocked_by": "WEB-1"}` or `{"blocks": "WEB-3"}`': "",
            "`{hours}`; logged for the calling user": "Logged for the calling user",
        }
        for notes, expected in cases.items():
            self.assertEqual(apidocs._summary(notes), expected, notes)

    def test_a_very_long_first_sentence_is_cut(self):
        self.assertLessEqual(len(apidocs._summary("word " * 100)), 160)


class CatalogueTests(unittest.TestCase):
    def setUp(self):
        self.cat = apidocs.catalogue(FAKE_ROUTES, "9.9", doc=DOC)
        self.eps = {e["id"]: e for g in self.cat["groups"] for e in g["endpoints"]}

    def test_every_route_is_listed_once_and_groups_follow_the_docs(self):
        self.assertEqual(self.cat["endpoint_count"], len(FAKE_ROUTES))
        self.assertEqual(sorted(self.eps), sorted("%s %s" % (r.method, r.pattern) for r in FAKE_ROUTES))
        self.assertEqual([g["name"] for g in self.cat["groups"]], ["Widgets", "Reports", "Other"])
        self.assertEqual(self.eps["GET /api/undocumented"]["notes"], "")  # a route nobody documented still shows up
        self.assertNotIn("GET /api/gone", self.eps)  # a documented row that is not a route does not
        self.assertEqual(self.cat["version"], "9.9")
        self.assertTrue(self.cat["docs_available"])

    def test_role_and_public_come_from_the_route_not_the_prose(self):
        self.assertEqual((self.eps["GET /api/health"]["public"], self.eps["GET /api/health"]["role"]), (True, None))
        self.assertEqual(self.eps["DELETE /api/widgets/{id}"]["role"], "admin")
        wrong = DOC.replace("| `DELETE /api/widgets/{id}` | admin |", "| `DELETE /api/widgets/{id}` | viewer |")
        cat = apidocs.catalogue(FAKE_ROUTES, "1", doc=wrong)
        self.assertEqual(next(e for g in cat["groups"] for e in g["endpoints"] if e["id"] == "DELETE /api/widgets/{id}")["role"], "admin")

    def test_parameters_body_and_content_type(self):
        e = self.eps
        self.assertEqual(e["PATCH /api/widgets/{id}"]["path_params"], [{"name": "id"}])
        self.assertEqual([q["name"] for q in e["GET /api/widgets"]["query_params"]], ["status", "q", "limit", "sort"])
        self.assertTrue(e["POST /api/widgets"]["accepts_body"])
        self.assertFalse(e["GET /api/widgets"]["accepts_body"])
        self.assertEqual(e["POST /api/widgets"]["body"]["example"], {"name": "", "size": ""})
        self.assertEqual((e["POST /api/widgets/import"]["content_type"], e["POST /api/widgets"]["content_type"]), ("text/csv", "application/json"))
        self.assertIsNone(e["DELETE /api/widgets/{id}"]["body"])
        self.assertEqual(e["GET /api/widgets"]["summary"], "Lists widgets")  # the notes open with parameters; the sentence after them is the summary
        self.assertEqual(e["POST /api/widgets"]["summary"], "Creates one")

    def test_without_the_docs_every_endpoint_is_still_there(self):
        cat = apidocs.catalogue(FAKE_ROUTES, "1", doc="")
        self.assertFalse(cat["docs_available"])
        self.assertEqual(cat["endpoint_count"], len(FAKE_ROUTES))
        self.assertEqual([g["name"] for g in cat["groups"]], ["Other"])
        self.assertEqual(sum(len(g["endpoints"]) for g in cat["groups"]), len(FAKE_ROUTES))

    def test_the_catalogue_is_plain_json(self):
        json.dumps(self.cat)


class OpenApiTests(unittest.TestCase):
    def setUp(self):
        self.doc = apidocs.openapi(apidocs.catalogue(FAKE_ROUTES, "9.9", doc=DOC), "https://pm.example.com")

    def operations(self):
        return [(path, method, op) for path, item in self.doc["paths"].items() for method, op in item.items()]

    def test_shape(self):
        self.assertEqual((self.doc["openapi"], self.doc["info"]["version"]), ("3.0.3", "9.9"))
        self.assertEqual(self.doc["servers"], [{"url": "https://pm.example.com"}])
        self.assertEqual(apidocs.openapi(apidocs.catalogue(FAKE_ROUTES, "1", doc=DOC))["servers"], [{"url": "/"}])
        self.assertEqual(len(self.operations()), len(FAKE_ROUTES))
        self.assertEqual(self.doc["security"], [{"bearerAuth": []}])
        self.assertEqual(self.doc["components"]["securitySchemes"]["bearerAuth"]["scheme"], "bearer")
        json.dumps(self.doc)

    def test_operation_ids_are_unique_and_identifier_like(self):
        ids = [op["operationId"] for _, _, op in self.operations()]
        self.assertEqual(len(ids), len(set(ids)))
        for i in ids:
            self.assertRegex(i, r"^[a-z][a-z0-9_]*$")
        self.assertEqual(self.doc["paths"]["/api/widgets/{id}"]["patch"]["operationId"], "patch_widgets_id")

    def test_parameters_security_and_bodies(self):
        paths = self.doc["paths"]
        self.assertEqual(paths["/api/health"]["get"]["security"], [])  # public: no token
        self.assertNotIn("security", paths["/api/widgets"]["get"])  # inherits the global bearer scheme
        self.assertEqual(paths["/api/widgets"]["post"]["x-required-role"], "manager")
        params = {p["name"]: p for p in paths["/api/widgets/{id}"]["delete"]["parameters"]}
        self.assertEqual((params["id"]["in"], params["id"]["required"]), ("path", True))
        self.assertEqual((params["confirm"]["in"], params["confirm"]["required"]), ("query", True))
        self.assertEqual({p["name"] for p in paths["/api/widgets"]["get"]["parameters"]}, {"status", "q", "limit", "sort"})
        schema = paths["/api/widgets"]["post"]["requestBody"]["content"]["application/json"]["schema"]
        self.assertEqual((sorted(schema["properties"]), schema["required"]), (["name", "owner", "size", "tags"], ["name", "size"]))
        self.assertEqual(list(paths["/api/widgets/import"]["post"]["requestBody"]["content"]), ["text/csv"])
        self.assertNotIn("requestBody", paths["/api/widgets"]["get"])
        self.assertIn("Widget fields", paths["/api/widgets"]["post"]["description"])  # attached sections travel with the operation

    def test_every_reference_resolves(self):
        def refs(node):
            if isinstance(node, dict):
                for k, v in node.items():
                    if k == "$ref":
                        yield v
                    else:
                        yield from refs(v)
            elif isinstance(node, list):
                for v in node:
                    yield from refs(v)

        found = list(refs(self.doc))
        self.assertTrue(found)
        for ref in found:
            node = self.doc
            for part in ref.lstrip("#/").split("/"):
                node = node[part]


class ServedTests(ApiTestCase):
    def get(self, path, user="vera"):
        return self.client(user).get(path)

    def endpoints(self):
        cat = self.ok(self.get("/api/docs"))
        return cat, {e["id"]: e for g in cat["groups"] for e in g["endpoints"]}

    def test_both_endpoints_need_a_token_and_any_role_may_read_them(self):
        for path in ("/api/docs", "/api/openapi.json"):
            self.assertEqual(self.client().get(path).status, 401, path)
            self.assertEqual(self.client(token="nope").get(path).status, 401, path)
            for user in ("vera", "bob", "alice", "admin"):
                self.assertEqual(self.get(path, user).status, 200, (path, user))

    def test_the_catalogue_matches_the_real_route_table_exactly(self):
        cat, eps = self.endpoints()
        real = {"%s %s" % (r.method, r.pattern): r for r in ROUTES}
        self.assertEqual(sorted(eps), sorted(real))
        self.assertEqual(cat["endpoint_count"], len(real))
        self.assertEqual(cat["version"], __version__)
        for eid, ep in eps.items():
            self.assertEqual(ep["role"], None if real[eid].public else real[eid].role, eid)
            self.assertEqual(ep["public"], bool(real[eid].public), eid)
        self.assertEqual([e["id"] for e in eps.values() if e["public"]], ["GET /api/health"])

    def test_every_endpoint_is_in_a_documented_group_with_a_description(self):
        cat, eps = self.endpoints()
        self.assertTrue(cat["docs_available"])
        self.assertNotIn("Other", [g["name"] for g in cat["groups"]], "an endpoint is missing from docs/API.md")
        self.assertEqual([g["name"] for g in cat["groups"]][:2], ["System and identity", "Users"])
        undescribed = [eid for eid, e in eps.items() if not e["notes"] and e["method"] != "GET"]
        self.assertEqual(undescribed, [], "write endpoints without a description in docs/API.md")
        self.assertEqual([e["status"] for e in cat["errors"]][:3], ["400", "401", "403"])
        self.assertGreaterEqual(len(cat["intro"]), 2)

    def test_the_real_notes_were_understood(self):
        _, eps = self.endpoints()
        create = eps["POST /api/projects"]
        self.assertEqual([f["name"] for f in create["body"]["fields"] if f["required"]], ["key", "name"])
        self.assertEqual(create["body"]["example"], {"key": "", "name": ""})
        self.assertEqual(eps["DELETE /api/projects/{key}"]["query_params"], [{"name": "confirm", "required": True}])
        self.assertTrue({"project", "status", "sort", "limit", "offset", "q"} <= {q["name"] for q in eps["GET /api/tasks"]["query_params"]})
        self.assertEqual(eps["POST /api/projects/{key}/import"]["content_type"], "text/csv")
        self.assertEqual(eps["POST /api/tasks/{key}/dependencies"]["body"]["example"], {"blocked_by": "WEB-1"})
        self.assertEqual([p["name"] for p in eps["DELETE /api/projects/{key}/members/{username}"]["path_params"]], ["key", "username"])
        self.assertEqual(eps["GET /api/tasks"]["details"][0]["title"], "GET /api/tasks query parameters")
        self.assertIn("Task fields", [d["title"] for d in eps["POST /api/projects/{key}/tasks"]["details"]])
        self.assertIn("GET /api/docs", eps)  # the reference documents itself
        self.assertIn("GET /api/openapi.json", eps)

    def test_nothing_secret_is_in_either_document(self):
        text = self.get("/api/docs").text + self.get("/api/openapi.json").text
        for token in self.tokens.values():
            self.assertNotIn(token, text)
        self.assertNotIn(self.config.db_path, text)

    def test_the_openapi_document_describes_every_route(self):
        doc = self.ok(self.get("/api/openapi.json"))
        operations = {(m.upper(), p) for p, item in doc["paths"].items() for m in item}
        self.assertEqual(operations, {(r.method, r.pattern) for r in ROUTES})
        for path, item in doc["paths"].items():
            declared = set(re.findall(r"\{(\w+)\}", path))
            for method, op in item.items():
                got = {p["name"] for p in op.get("parameters", []) if p["in"] == "path"}
                self.assertEqual(got, declared, (method, path))
                self.assertTrue(op["tags"] and op["responses"], (method, path))
        self.assertEqual(self.get("/api/openapi.json").headers["Content-Type"], "application/json; charset=utf-8")

    def test_the_server_url_is_the_configured_public_url(self):
        path = os.path.join(self.tmp, "pub.db")
        init_db(path)
        app = App(Config(db_path=path, public_url="https://pm.example.com"), clock=lambda: self.now)
        with app.session() as ctx:
            _, token = users.create_user(ctx, {"username": "root", "display_name": "Root", "role": "admin"})
        doc = Client(app, token).get("/api/openapi.json").json
        self.assertEqual(doc["servers"], [{"url": "https://pm.example.com"}])
        self.assertEqual(self.ok(self.get("/api/openapi.json"))["servers"], [{"url": "/"}])


class DocsFileTests(ApiTestCase):
    """The prose comes from docs/API.md; the catalogue follows the file and survives its absence."""

    def catalogue(self):
        return self.ok(self.client("vera").get("/api/docs"))

    def test_the_catalogue_follows_edits_to_the_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "API.md"
            path.write_text("## Mine\n\n| Endpoint | Role | Notes |\n|---|---|---|\n| `GET /api/health` | public | First wording |\n", encoding="utf-8")
            with mock.patch.object(apidocs, "DOC_PATH", path):
                first = next(e for g in self.catalogue()["groups"] for e in g["endpoints"] if e["id"] == "GET /api/health")
                self.assertEqual(first["notes"], "First wording")
                path.write_text(path.read_text(encoding="utf-8").replace("First wording", "Second wording"), encoding="utf-8")
                os.utime(path, ns=(1, 2_000_000_000))  # a different timestamp, whatever the clock resolution
                second = next(e for g in self.catalogue()["groups"] for e in g["endpoints"] if e["id"] == "GET /api/health")
                self.assertEqual(second["notes"], "Second wording")

    def test_a_missing_file_still_lists_every_endpoint(self):
        with mock.patch.object(apidocs, "DOC_PATH", Path("/nonexistent/API.md")):
            cat = self.catalogue()
            self.assertFalse(cat["docs_available"])
            self.assertEqual(cat["endpoint_count"], len(ROUTES))
            self.assertEqual(sum(len(g["endpoints"]) for g in cat["groups"]), len(ROUTES))
            self.assertEqual(self.client("vera").get("/api/openapi.json").status, 200)
        self.assertTrue(self.catalogue()["docs_available"])  # and it recovers when the file is back
