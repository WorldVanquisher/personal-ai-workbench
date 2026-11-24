<!-- pai-prompts/2 begin name=lane-l2 version=1 kind=other vars=RUN_ID,LANE,GOAL,ITEMS,BRANCH,BASE,SCOPE,CONTRACTS,CHECKS,HANDOFF_DIR,DECISIONS,OVERRIDES -->
## This worktree (pai): lane {{LANE}}, round {{RUN_ID}}

- Goal: {{GOAL}}
- Lane: this is lane `{{LANE}}`; other lanes own their own scopes, do not edit them.
- Items: {{ITEMS}}
- Branch `{{BRANCH}}`, base `{{BASE}}`

### Scope
{{SCOPE}}

### Contracts for this lane
{{CONTRACTS}}

### Checks
{{CHECKS}}

### Where things go
- Handoffs: `{{HANDOFF_DIR}}/cp-<Block>/HANDOFF.md` (pai-handoff/2) and `NEXT-PR.md` next to it.
- Rule changes (L0 `AGENTS.md` and `CLAUDE.md`, L1 `docs/contracts/`): never edit them; write `{{HANDOFF_DIR}}/proposals/AGENTS-<topic>.patch` and `AGENTS-<topic>.md` (pai-agents-proposal/1).
- This file is generated and not committed: do not edit it; a change to it is a change to LANES.toml (a proposal).

### Decisions you own / owner only
{{DECISIONS}}

### Owner overrides for this round
{{OVERRIDES}}
<!-- pai-prompts/2 end -->
