#!/usr/bin/env python3
"""
Enablement pre-check for Fabric data agents, Fabric IQ ontologies and Copilot Studio.

READ-ONLY. Sends GET requests to the Fabric REST API and changes nothing.
Standard library only.

Usage:
  # live, using your Azure CLI sign-in (az login first)
  python3 src/precheck.py --use-az --workspace <agent-ws-id> --workspace <source-ws-id>

  # live, with a token you already have, held in the FABRIC_TOKEN environment variable
  python3 src/precheck.py --workspace <id>

  # offline, from a saved response of GET /v1/admin/tenantsettings
  python3 src/precheck.py --settings-file tenantsettings.json

Reading tenant settings needs a Fabric administrator (or an approved service principal).
Without that role, ask the admin for the saved file and use --settings-file.

Exit codes: 0 no required check failed, 1 a required check failed, 4 bad input.
"""
import argparse, json, os, re, shutil, subprocess, sys, time
import urllib.error, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = "https://api.fabric.microsoft.com/v1"
SURFACES = ("data-agent", "ontology", "copilot-studio")
GUID = re.compile(r"^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")

PASS, SCOPED, FAIL, WARN, MANUAL, UNKNOWN, NA = (
    "PASS", "PASS (SCOPED)", "FAIL", "REVIEW", "MANUAL", "UNKNOWN", "N/A")


class ApiError(Exception):
    pass


# ---------------------------------------------------------------- access

def az_token():
    az = shutil.which("az")
    if not az:
        raise ApiError("Azure CLI not found. Install it, or set FABRIC_TOKEN.")
    p = subprocess.run([az, "account", "get-access-token", "--resource",
                        "https://api.fabric.microsoft.com", "--query", "accessToken",
                        "-o", "tsv"], capture_output=True, text=True)
    if p.returncode or not p.stdout.strip():
        raise ApiError("Azure CLI could not get a token. Run 'az login' and try again.")
    return p.stdout.strip()


def get(path, token):
    req = urllib.request.Request(API + path, headers={"Authorization": "Bearer " + token})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:
                try:
                    wait = int(e.headers.get("Retry-After") or 10)
                except ValueError:
                    wait = 10
                time.sleep(min(wait, 60))
                continue
            hint = {401: "sign-in expired or wrong audience",
                    403: "your account does not have the required role",
                    404: "not found, or you have no access"}.get(e.code, e.reason)
            raise ApiError(f"HTTP {e.code}: {hint}")
        except urllib.error.URLError as e:
            raise ApiError(f"could not reach the Fabric API ({e.reason})")
        except ValueError:
            raise ApiError("the Fabric API returned something that is not JSON")


def get_all(path, token):
    out, cont = [], None
    while True:
        q = "?continuationToken=" + urllib.parse.quote(cont, safe="") if cont else ""
        page = get(path + q, token)
        out += rows_of(page)
        cont = page.get("continuationToken")
        if not cont:
            return out


def rows_of(doc):
    """Accept a raw list, {"value": [...]} or the older {"tenantSettings": [...]}."""
    if isinstance(doc, list):
        return doc
    if isinstance(doc, dict):
        for k in ("value", "tenantSettings"):
            if isinstance(doc.get(k), list):
                return doc[k]
    raise ApiError("no settings list found in the response")


# ---------------------------------------------------------------- evaluation

def row(chk, status, detail):
    return {"id": chk["id"], "title": chk["title"], "surfaces": chk["surfaces"],
            "need": chk["need"], "status": status, "detail": detail,
            "fix": chk.get("fix", ""), "ruleIds": chk["ruleIds"]}


def find_setting(chk, settings):
    for pat in chk["match"]:
        hits = [s for s in settings if re.search(pat, s.get("title") or "", re.I)]
        if hits:
            return hits
    return []


def eval_setting(chk, settings, cross_geo):
    if settings is None:
        return row(chk, UNKNOWN, "Tenant settings were not read. Ask a Fabric admin.")
    need = chk["need"]
    if need == "cross-geo" and cross_geo == "not-required":
        return row(chk, NA, "Not required for this capacity region, as you stated.")
    hits = find_setting(chk, settings)
    if not hits:
        if need == "if-present":
            return row(chk, NA, "This tenant does not show the setting. " + chk["when"])
        return row(chk, UNKNOWN, "No setting with this title was returned. Microsoft may have "
                                 "renamed it. Check the admin portal.")
    on = [s for s in hits if s.get("enabled") is True]
    if len(on) == len(hits):
        inc = max(len(s.get("enabledSecurityGroups") or []) for s in on)
        exc = max(len(s.get("excludedSecurityGroups") or []) for s in on)
        if inc or exc:
            return row(chk, SCOPED, f"On, limited by security groups ({inc} included, {exc} "
                                    "excluded). Confirm your builders and users are covered.")
        return row(chk, PASS, "On.")
    if need == "recommended":
        return row(chk, WARN, "Off. " + chk["when"])
    if need == "cross-geo" and cross_geo == "unknown":
        return row(chk, WARN, "Off. " + chk["when"] + " Re-run with --cross-geo once you know.")
    return row(chk, FAIL, "Off. " + chk["fix"])


def paid_sku(sku):
    return bool(re.match(r"^[FP][1-9]\d*$", (sku or "").strip(), re.I))


def eval_workspaces(chks, spaces):
    """spaces: list of dicts id, name, region, sku, state, items, error; None if not requested."""
    out = []
    for c in chks:
        if not spaces:
            out.append(row(c, MANUAL, "Pass --workspace to check this. " + c["how"]))
            continue
        ok = [s for s in spaces if not s.get("error")]
        bad = len(spaces) - len(ok)
        if not ok:
            out.append(row(c, UNKNOWN, "No workspace could be read: " + spaces[0]["error"]))
            continue
        if c["id"] == "PRE-101":
            none = [s["name"] for s in ok if not s.get("capacityId")]
            unpaid = [f"{s['name']} ({s['sku']})" for s in ok if s.get("sku") and not paid_sku(s["sku"])]
            off = [s["name"] for s in ok if s.get("state") and s["state"] != "Active"]
            unseen = [s["name"] for s in ok if s.get("capacityId") and not s.get("sku")]
            if none or unpaid or off:
                d = "; ".join(t for t in (
                    none and "no capacity: " + ", ".join(none),
                    unpaid and "not a paid F or P SKU: " + ", ".join(unpaid),
                    off and "capacity not active: " + ", ".join(off)) if t)
                r = row(c, FAIL, d)
            elif unseen or bad:
                r = row(c, UNKNOWN, "SKU not visible for: " + ", ".join(unseen) +
                        ". You need capacity admin or contributor access." if unseen else
                        f"{bad} workspace(s) could not be read.")
            else:
                r = row(c, PASS, ", ".join(f"{s['name']}: {s['sku']}" for s in ok))
        elif c["id"] == "PRE-102":
            regions = {s["region"] for s in ok if s.get("region")}
            if len(regions) > 1:
                r = row(c, FAIL, "Different regions: " + ", ".join(
                    f"{s['name']} = {s.get('region') or 'unknown'}" for s in ok))
            elif bad or len(ok) < 2 or any(not s.get("region") for s in ok):
                r = row(c, UNKNOWN, "Pass the agent workspace and every source workspace, "
                                    "and make sure you can read them all.")
            else:
                r = row(c, PASS, f"All in {regions.pop()}. Confirm the region supports data agents.")
        else:
            kind = {"PRE-103": "DataAgent", "PRE-104": "Ontology"}[c["id"]]
            n = [i.get("displayName", "?") for s in ok for i in s.get("items", [])
                 if (i.get("type") or "").lower() == kind.lower()]
            if n:
                r = row(c, PASS, f"{len(n)} found: " + ", ".join(n[:5]) + (" ..." if len(n) > 5 else ""))
            elif bad:
                r = row(c, UNKNOWN, f"None found, but {bad} workspace(s) could not be read.")
            else:
                r = row(c, WARN, "None found in these workspaces. Expected if nothing is built yet.")
        out.append(r)
    return out


def read_workspaces(ids, token):
    try:
        caps = {c["id"].lower(): c for c in get_all("/capacities", token)}
    except ApiError:
        caps = {}
    out = []
    for i in ids:
        try:
            w = get(f"/workspaces/{i}", token)
            cap = caps.get((w.get("capacityId") or "").lower(), {})
            out.append({"id": i, "name": w.get("displayName") or i,
                        "capacityId": w.get("capacityId"),
                        "region": w.get("capacityRegion") or cap.get("region"),
                        "sku": cap.get("sku"), "state": cap.get("state"),
                        "items": get_all(f"/workspaces/{i}/items", token)})
        except ApiError as e:
            out.append({"id": i, "name": i, "error": str(e)})
    return out


def evaluate(checks, settings, spaces, surfaces, cross_geo="unknown"):
    use = [c for c in checks if set(c["surfaces"]) & set(surfaces)]
    out = [eval_setting(c, settings, cross_geo) for c in use if c["kind"] == "tenant-setting"]
    out += eval_workspaces([c for c in use if c["kind"] == "workspace"], spaces)
    out += [row(c, MANUAL, f"{c['owner']}: {c['how']}") for c in use if c["kind"] == "manual"]
    return out


# ---------------------------------------------------------------- evidence hand-off

def to_evidence(results, cfg, evidence, surfaces, cross_geo):
    """Fill only rules a check can settle. Never overwrite a result someone already set."""
    st = {r["id"]: r["status"] for r in results}
    good = (PASS, SCOPED)
    verdict = {}

    def settle(rule, ids):
        got = [st.get(i) for i in ids]
        if FAIL in got:
            verdict[rule] = "fail"
        elif got and all(g in good for g in got):
            verdict[rule] = "pass"

    settle("TEN-001", ["PRE-001"])
    settle("AGT-016", ["PRE-005"])
    settle("CAP-001", ["PRE-101"])
    if "ontology" in surfaces:
        settle("IQO-001", ["PRE-007", "PRE-008"])
    if cross_geo == "required":
        settle("TEN-002", ["PRE-003"])
    if st.get("PRE-102") == FAIL:      # a match alone does not prove the region is supported
        verdict["CAP-002"] = "fail"
    if "ontology" not in surfaces:
        for r in cfg["rules"]:
            if r["area"] == "ontology":
                verdict[r["id"]] = "na"

    detail = {}
    for r in results:
        for rid in r["ruleIds"]:
            detail.setdefault(rid, []).append(f"{r['id']} {r['status']}")
    changed = []
    res = evidence.setdefault("results", {})
    for rid, v in verdict.items():
        cur = res.setdefault(rid, {"result": "unknown", "evidence": "", "note": "",
                                   "owner": "", "dueDate": ""})
        if cur.get("result", "unknown") != "unknown":
            continue
        cur["result"] = v
        cur["evidence"] = ("Ontology not in scope" if v == "na" else
                           "precheck.py: " + "; ".join(detail.get(rid, [])))
        changed.append(rid)
    return changed


# ---------------------------------------------------------------- output

def cell(s):
    return str(s).replace("|", "\\|").replace("\n", " ")


def to_markdown(results, cfg, surfaces):
    L = ["# Enablement pre-check\n",
         f"*Rule pack {cfg['packVersion']} - {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())} - "
         f"surfaces: {', '.join(surfaces)}*\n",
         "| Status | Check | Detail | Rules |", "|---|---|---|---|"]
    for r in results:
        L.append(f"| {r['status']} | `{r['id']}` {cell(r['title'])} | {cell(r['detail'])} | "
                 f"{', '.join(r['ruleIds'])} |")
    L.append("\nA pass here means the feature can be used. It says nothing about answer quality: "
             "run the full assessment for that.")
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only enablement pre-check for Fabric data "
                                             "agents, Fabric IQ ontologies and Copilot Studio")
    ap.add_argument("--rules", default=os.path.join(ROOT, "AssessmentRules.json"))
    ap.add_argument("--settings-file", help="saved response of GET /v1/admin/tenantsettings")
    ap.add_argument("--use-az", action="store_true", help="get a token from the Azure CLI")
    ap.add_argument("--workspace", action="append", default=[], metavar="ID",
                    help="workspace ID; repeat for the agent's and each source's workspace")
    ap.add_argument("--surfaces", default=",".join(SURFACES),
                    help="comma list of: " + ", ".join(SURFACES) + " (default: all)")
    ap.add_argument("--cross-geo", choices=("required", "not-required", "unknown"), default="unknown",
                    help="'required' if the capacity is outside the US and the EU data boundary")
    ap.add_argument("--evidence", help="evidence file to fill in; only 'unknown' results are changed")
    ap.add_argument("--out-md")
    ap.add_argument("--out-json")
    a = ap.parse_args(argv)

    surfaces = [s.strip() for s in a.surfaces.split(",") if s.strip()]
    if not surfaces or set(surfaces) - set(SURFACES):
        ap.exit(4, f"--surfaces must use: {', '.join(SURFACES)}\n")
    for w in a.workspace:
        if not GUID.match(w):
            ap.exit(4, f"Not a workspace ID: {w}\n")

    try:
        with open(a.rules, encoding="utf-8") as f:
            cfg = json.load(f)
        evidence = None
        if a.evidence:
            with open(a.evidence, encoding="utf-8-sig") as f:
                evidence = json.load(f)
        token = os.environ.get("FABRIC_TOKEN") or (az_token() if a.use_az else None)
        settings = None
        if a.settings_file:
            raw = open(a.settings_file, "rb").read()
            enc = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
            settings = rows_of(json.loads(raw.decode(enc)))
        elif not token:
            ap.exit(4, "Nothing to check. Use --use-az, set FABRIC_TOKEN, or pass --settings-file.\n")
    except (OSError, ValueError, ApiError) as e:
        ap.exit(4, f"{e}\n")

    if settings is None:
        try:
            settings = get_all("/admin/tenantsettings", token)
        except ApiError as e:
            print(f"Tenant settings not read - {e}", file=sys.stderr)
    if a.workspace and not token:
        print("Workspace checks skipped - they need a sign-in.", file=sys.stderr)
    spaces = read_workspaces(a.workspace, token) if a.workspace and token else None

    results = evaluate(cfg["prechecks"], settings, spaces, surfaces, a.cross_geo)
    for r in results:
        print(f"{r['status']:<14} {r['id']}  {r['title']}\n{'':<14} {r['detail']}")
    if a.out_md:
        with open(a.out_md, "w", encoding="utf-8") as f:
            f.write(to_markdown(results, cfg, surfaces))
    if a.out_json:
        with open(a.out_json, "w", encoding="utf-8") as f:
            json.dump({"packVersion": cfg["packVersion"], "surfaces": surfaces,
                       "results": results}, f, indent=2)
    if evidence is not None:
        ch = to_evidence(results, cfg, evidence, surfaces, a.cross_geo)
        with open(a.evidence, "w", encoding="utf-8") as f:
            json.dump(evidence, f, indent=2)
        print(f"\nUpdated {len(ch)} rule(s) in {a.evidence}: {', '.join(ch) or 'none'}")

    fails = [r["id"] for r in results if r["status"] == FAIL]
    n = lambda s: sum(r["status"] == s for r in results)
    print(f"\n{n(PASS) + n(SCOPED)} pass, {len(fails)} fail, {n(WARN)} review, "
          f"{n(UNKNOWN)} unknown, {n(MANUAL)} manual")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
