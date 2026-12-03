# NEXT-PR (R7-20261123 agents/cp-D; only the Branch and Commits sections, verbatim)

## Branch

- Worker branch: `worker/R7-20261123/agents`
- Base: `c02e2a7df74d88c0e84fae2ef4e9bb5286e9a163` (integ/R7-20261123); cumulative.patch applies on it with `git apply`
- Target: `integ/R7-20261123`

## Commits

### 1. R7 agents cp-D: cold-start kit, mastermind manual state, B4 design

git add list (no wildcards):

    tools/cold_start_kit.py
    tests/test_cold_start_kit.py
    docs/COLD-START.md
    docs/COLD-START.zh-CN.md
    swarm/agents_plan.py
    swarm/tests/test_agents_plan.py
    docs/research/COLD-START-BENCH.md
    pai/mastermind_local.py
    tests/test_mastermind_local.py
    docs/AGENTS-PLAN.md
    docs/AGENTS-PLAN.zh-CN.md

Commit message: `msg.txt (cumulative: also the cp-C and cp-final changes)` in this folder. The two AGENTS-PLAN manuals carry the cp-final change (cumulative).
