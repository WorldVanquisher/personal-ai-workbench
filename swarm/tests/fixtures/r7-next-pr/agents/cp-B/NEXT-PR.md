# NEXT-PR (R7-20261123 agents/cp-B; only the Branch and Commits sections, verbatim)

## Branch

- Worker branch: `worker/R7-20261123/agents`
- Base: `384605a95b25108d10859159bbc7cd1daccd96f6` (integ/R7-20261123, includes agents cp-A)
- Target: `integ/R7-20261123`

## Commits

### 1. R7 agents cp-B: mastermind manual in CLAUDE.local.md, stale text, routing

git add list (no wildcards):

    pai/mastermind_local.py
    tests/test_mastermind_local.py
    docs/research/tools/verify_mastermind_local.py
    swarm/agents_plan.py
    swarm/tests/test_agents_plan.py
    swarm/workbench.py
    release/allowlist.txt

Commit message: `msg-cpB.txt` in this folder (publish_check: OK, no AI attribution).

Items: R7-AGT-012, 013, 014 (owner-only: real agent by the mastermind), 002, 003, 004, 005, 008.
