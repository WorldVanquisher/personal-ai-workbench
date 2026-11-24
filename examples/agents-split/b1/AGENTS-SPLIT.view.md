# AGENTS.md split plan (AGENTS.md)

Generated from AGENTS-SPLIT.json by `pai agents plan --view`; edit the JSON, not this page.

| Segment | Lines | Layer | Destination | Transform | Reason | Conflicts |
|---|---|---|---|---|---|---|
| S001 | 1-2 | constitution/heading | AGENTS.md | verbatim | title | - |
| S002 | 3-6 | constitution/rule | AGENTS.md | verbatim | holds for every session: safety | - |
| S003 | 7-10 | constitution/rule | AGENTS.md | verbatim | definition of done | - |
| S004 | 11-13 | delete/status-report | - | verbatim | dated status report with a local path; history lives in git and handoffs | - |
| S005 | 14-18 | contract/rule | docs/contracts/extraction.md | verbatim | only matters under internal/extractor/ | rule-code code:internal/extractor/openai.go:29 (D-EX-1) |
| S006 | 19-22 | contract/conflict | docs/contracts/speaking.md | edited | line 20 forbids what line 21 describes | rule-practice S006:21 (FLH-RULE-CONFLICTS F4) |
| S007 | 23-25 | lane/rule | @L2:extraction | verbatim | one round, one lane: belongs in round.toml [lanes.extraction], rendered into that lane's L2 | - |
