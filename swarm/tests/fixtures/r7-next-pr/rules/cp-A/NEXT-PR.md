# NEXT-PR (R7-20261123 rules/cp-A; only the Branch and Commits sections, verbatim)

## Branch

- Worker branch: `worker/R7-20261123/rules`
- Base: `44ce50e245c4b812dba83c84dab239943ffb6a68` (integ/R7-20261123 = integ/0.5.0 @ 8a6990a + day-0 stubs)
- Target: `integ/R7-20261123` (the mastermind's integration branch; not main)

## Commits

### 1. R7 rules cp-A: L2 generation and the command registry

git add list (no wildcards):

    swarm/subcommands.py
    pai/launch.py
    swarm/workbench.py
    swarm/lane_l2.py
    swarm/agentsmd.py
    swarm/round.py
    pai/prompts/lane-l2.md
    pai/prompts/contracts/lane-l2.json
    docs/LANES.md
    docs/ROUND.md
    release/allowlist.txt
    swarm/tests/test_subcommands.py
    swarm/tests/test_lane_l2.py
    swarm/tests/test_round_l2.py
    swarm/tests/fixtures/lanes-R7-20261123.toml

Commit message: the text in `msg-cpA.txt` (copied into this folder), first line
"R7 rules cp-A: L2 generation and the command registry" (53 characters).

Publish metadata check: `python3 -B swarm/publish_check.py --squash-message-file msg-cpA.txt` → "publication check: OK, no AI
attribution in 1 item(s)" (real run, this machine).

Items: R7-RUL-001, R7-RUL-002, R7-RUL-003, R7-RUL-004, R7-RUL-005, R7-RUL-006, R7-RUL-007, R7-RUL-008.

### 2. (mastermind, at integration) prompt-library counts in two core tests

Apply `../proposals/tests-prompt-library-count.patch` (tests/test_prompt_lib.py: 9 → 10 library files; tests/test_prompt_eval.py:
`lane-l2` in the contract list). These are not this lane's files; without it core has 4 expected failures caused by the new
`lane-l2` library prompt and contract.

git add list:

    tests/test_prompt_lib.py
    tests/test_prompt_eval.py

Items: R7-RUL-004.
