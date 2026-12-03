# NEXT-PR (R7-20261123 rules/cp-B; only the Branch and Commits sections, verbatim)

## Branch

- Worker branch: `worker/R7-20261123/rules`
- Base: `46ce793a71ac4ee740bf7c343f669abfa2466dcd` (integ/R7-20261123 after Block A: RUL cp-A + count patch + INB cp-A)
- Target: `integ/R7-20261123`

## Commits

### 1. R7 rules cp-B: L2 in pai round new, l2, status and launch

git add list (no wildcards):

    swarm/lane_l2.py
    swarm/round.py
    swarm/round_launch.py
    swarm/round_status.py
    swarm/round_vault.py
    swarm/agentsmd.py
    swarm/refresh.py
    swarm/rules_view.py
    pai/prompts/lane-l2.md
    pai/prompts/contracts/lane-l2.json
    docs/LANES.md
    docs/ROUND.md
    swarm/tests/test_lane_l2.py
    swarm/tests/test_round_l2.py
    swarm/tests/test_r7_day0.py

Commit message: `msg-cpB.txt` in this folder; first line "R7 rules cp-B: L2 in pai round new, l2, status and launch"
(58 characters).

Publish metadata check: `python3 -B swarm/publish_check.py --squash-message-file msg-cpB.txt` → "publication check: OK, no AI
attribution in 1 item(s)" (real run).

Items: R7-RUL-021, R7-RUL-009, R7-RUL-010, R7-RUL-011, R7-RUL-012, R7-RUL-013, R7-RUL-014, R7-RUL-022.
