import copy, io, json, os, sys, tempfile, unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest import mock
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
import precheck as p

CFG = json.load(open(os.path.join(ROOT, "AssessmentRules.json"), encoding="utf-8"))
SAMPLE = json.load(open(os.path.join(ROOT, "samples", "tenantsettings.sample.json"), encoding="utf-8"))
A, B = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"


def status(settings, spaces=None, surfaces=p.SURFACES, geo="unknown"):
    return {r["id"]: r["status"] for r in p.evaluate(CFG["prechecks"], settings, spaces, surfaces, geo)}


def space(name="ws", **k):
    return {"id": A, "name": name, "capacityId": "c", "region": "East US", "sku": "F64",
            "state": "Active", "items": [], **k}


class Settings(unittest.TestCase):
    def rows(self):
        return copy.deepcopy(p.rows_of(SAMPLE))

    def set(self, rows, text, **k):
        for r in rows:
            if text in r["title"]:
                r.update(k)
        return rows

    def test_sample(self):
        s = status(self.rows())
        self.assertEqual(s["PRE-001"], p.PASS)
        self.assertEqual(s["PRE-008"], p.SCOPED)
        self.assertEqual(s["PRE-006"], p.NA)      # not shown in this tenant

    def test_required_off_fails(self):
        self.assertEqual(status(self.set(self.rows(), "Ontology", enabled=False))["PRE-008"], p.FAIL)

    def test_missing_required_is_unknown_not_fail(self):
        rows = [r for r in self.rows() if "Ontology" not in r["title"]]
        self.assertEqual(status(rows)["PRE-008"], p.UNKNOWN)

    def test_cross_geo(self):
        r = self.set(self.rows(), "processed outside", enabled=False)
        self.assertEqual(status(r)["PRE-003"], p.WARN)
        self.assertEqual(status(r, geo="required")["PRE-003"], p.FAIL)
        self.assertEqual(status(r, geo="not-required")["PRE-003"], p.NA)

    def test_unread_settings_are_unknown(self):
        self.assertEqual(status(None)["PRE-001"], p.UNKNOWN)


class Workspaces(unittest.TestCase):
    def one(self, pid, *spaces):
        return status(p.rows_of(SAMPLE), list(spaces))[pid]

    def test_sku(self):
        for sku, want in (("F2", p.PASS), ("P1", p.PASS), ("FT1", p.FAIL), ("PP3", p.FAIL), ("EM1", p.FAIL)):
            self.assertEqual(self.one("PRE-101", space(sku=sku)), want, sku)
        self.assertEqual(self.one("PRE-101", space(sku=None, state=None)), p.UNKNOWN)
        self.assertEqual(self.one("PRE-101", space(state="Inactive")), p.FAIL)
        self.assertEqual(self.one("PRE-101", space(capacityId=None, sku=None, state=None)), p.FAIL)

    def test_region(self):
        self.assertEqual(self.one("PRE-102", space("a"), space("b")), p.PASS)
        self.assertEqual(self.one("PRE-102", space("a"), space("b", region="West Europe")), p.FAIL)
        self.assertEqual(self.one("PRE-102", space("a")), p.UNKNOWN)
        self.assertEqual(self.one("PRE-102", space("a"), space("b"), {"id": B, "name": B, "error": "x"}), p.UNKNOWN)

    def test_items(self):
        self.assertEqual(self.one("PRE-103", space(items=[{"type": "DataAgent", "displayName": "Sample agent"}])), p.PASS)
        self.assertEqual(self.one("PRE-103", space()), p.WARN)


class Evidence(unittest.TestCase):
    def run_it(self, ev, surfaces=p.SURFACES):
        r = p.evaluate(CFG["prechecks"], p.rows_of(SAMPLE), None, surfaces)
        return p.to_evidence(r, CFG, ev, surfaces, "unknown")

    def test_never_overwrites(self):
        ev = {"results": {"TEN-001": {"result": "fail", "evidence": "human"}}}
        self.run_it(ev)
        self.assertEqual(ev["results"]["TEN-001"], {"result": "fail", "evidence": "human"})

    def test_fills_and_marks_na(self):
        ev = {}
        self.run_it(ev)
        self.assertEqual(ev["results"]["IQO-001"]["result"], "pass")
        self.assertNotIn("CAP-001", ev["results"])
        ev = {}
        self.run_it(ev, ("data-agent",))
        iq = [r["id"] for r in CFG["rules"] if r["area"] == "ontology"]
        self.assertTrue(all(ev["results"][i]["result"] == "na" for i in iq))


class Cli(unittest.TestCase):
    def cli(self, *a, env=None):
        with mock.patch.dict(os.environ, env or {}, clear=False), \
             redirect_stdout(io.StringIO()) as o, redirect_stderr(io.StringIO()) as e:
            if not env:
                os.environ.pop("FABRIC_TOKEN", None)
            try:
                code = p.main(list(a))
            except SystemExit as x:
                code = x.code
        return code, o.getvalue() + e.getvalue()

    def test_offline_utf16_file(self):       # what Windows PowerShell 5 redirection writes
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "s.json")
            with open(f, "w", encoding="utf-16") as fh:
                fh.write(json.dumps(SAMPLE))
            self.assertEqual(self.cli("--settings-file", f)[0], 0)

    def test_bad_input(self):
        self.assertEqual(self.cli()[0], 4)
        self.assertEqual(self.cli("--workspace", "../admin", "--settings-file", "x")[0], 4)

    def test_live_paging_get_only_and_no_token_leak(self):
        calls = []
        rows = p.rows_of(SAMPLE)

        def fake(req, timeout):
            calls.append((req.get_method(), req.full_url))
            u = req.full_url
            if "/admin/tenantsettings" in u:
                body = {"value": rows[4:]} if "continuationToken" in u else \
                       {"value": rows[:4], "continuationToken": "a+b/="}
            elif u.endswith("/capacities"):
                body = {"value": [{"id": "C1", "sku": "F64", "state": "Active", "region": "East US"}]}
            elif u.endswith("/items"):
                body = {"value": [{"type": "Ontology", "displayName": "Sample ontology"}]}
            else:
                body = {"displayName": "ws", "capacityId": "c1", "capacityRegion": "East US"}
            return io.BytesIO(json.dumps(body).encode())

        with mock.patch.object(p.urllib.request, "urlopen", fake):
            code, out = self.cli("--workspace", A, "--workspace", B, env={"FABRIC_TOKEN": "sekret"})
        self.assertEqual(code, 0, out)
        self.assertTrue(all(m == "GET" for m, _ in calls))
        self.assertTrue(any("a%2Bb%2F%3D" in u for _, u in calls))
        self.assertNotIn("sekret", out)


if __name__ == "__main__":
    unittest.main()
