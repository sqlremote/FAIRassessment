# Changelog

Rule pack versions use `YYYY.MM.N`. The pack version lives in `rules/_meta.json` and is
carried into `AssessmentRules.json` on build.

## 2026.12.1 — 2026-12-21

164 rules across 16 areas (140 `documented`, 24 `inferred`), 35 sources, still 8 blockers.

**Added**

- `src/precheck.py` and 22 pre-checks: a read-only check that data agents, Fabric IQ ontologies and
  Copilot Studio are enabled. Also shown in the console and the workbook.
- New area `ontology` (weight 6) with 14 rules, `IQO-001` to `IQO-014`.
- 12 rules for running agents in production: `AGT-011` to `AGT-016`, `INS-006`, `MET-011`,
  `SEC-009`, `PRF-009` to `PRF-011`. They cover runtime and model changes, Copilot Studio,
  instruction placement, glossary sync, Direct Lake fallback and time per layer.
- Tests for the pre-check, run in CI.

**Changed**

- `AGT-001` no longer applies to semantic model sources, which do not support data source instructions.
- `AGT-002` notes the preview of example queries for semantic models.
- `AGT-008` now covers Microsoft changing the data agent's model.
- `MET-006` and `MET-007` use the February 2027 Q&A retirement date and allow for the replacement setting.
- `TEN-004` and `TEN-005` note the January 2027 retirement of standalone Copilot.
- `VER-001` corrected: a data agent uses a verified answer to guide its query and does not return the visual.
- Broad-scan triage has 10 steps. `INS-002` was added for semantic models.

**Upgrading**

- Scores are not directly comparable with `2026.09.1`. Re-score old evidence first.
- Mark `IQO-` rules `na` when Fabric IQ is not in scope.

## 2026.09.1 — 2026-09-10

Initial draft.

- 138 rules across 15 areas: tenant, capacity, workspace, AI data schema, model structure,
  metadata, measures, data types, security, verified answers, AI instructions, data agent
  configuration, performance, response validity, operations.
- 122 rules `documented` against Microsoft Learn; 16 `inferred` and flagged as such.
- 8 blocker rules with a maturity gate.
- 17 hard and soft platform limits encoded with `hard` flags and source citations.
- Three scoring instruments — CLI harness, Excel workbook, HTML console — verified to produce
  identical scores on the same evidence.
- Broad-scan triage path: a 9-rule ordered diagnostic for the "scans everything before
  answering" symptom.

### Open items for the next revision

- Automated evidence collectors for the `api`, `dax`, `tmdl`, `vpax` and `metrics` check methods.
- Re-verify all `documented` limits; several cited features are in preview.
- Track the announced December 2026 Q&A retirement (`MET-007`) and its replacement setting.
