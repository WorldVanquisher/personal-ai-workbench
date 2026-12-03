---
format: pai-handoff/2
status: sealed
approved: false
project: practice
round: DF1-20261123
lane: spread
checkpoint: cp-A
base_sha: cbe4c4c7f7b303d878558908363f5bf8f5a8b6ab
head_sha: cbe4c4c7f7b303d878558908363f5bf8f5a8b6ab
queue: <DOGFOOD_HOME>/cache/practice-DF1-20261123/spread/queue
queue_sha256: 25a387831ba1d3be2a9922840076d989416875aab77114d35ebeca6231dfcc5f
sealed_sha256: 10c1182bfb7c690c35db25483677e1ef0cb8cee1a01b8c2e631e279fb3e8e961
approval: pending
---
# HANDOFF spread cp-A

## Summary
Created spread.py (spread(xs) = max - min, empty input raises ValueError("spread of empty input")) and test_spread.py (5 tests). Full suite passes on the lane tree. Items 001-003 are done; 004 (seal) is in progress while this file is sealed. Nothing is committed (owner commits per NEXT-PR.md).

## State
| State | Value | Source |
| --- | --- | --- |
| Implementation | spread.py and test_spread.py created in worktree, uncommitted | real run |
| Validation | test_spread: Ran 5 tests OK; full suite: Ran 6 tests OK (lane tree; rerun on merged main needed) | real run |
| Commit | none | self-report |
| Merge | not merged (owner-only) | self-report |
| Deployment | none | self-report |

## Items
| ID | State | Evidence or reason |
| --- | --- | --- |
| DF1-SPR-001 | done | python3 -B -c spread([3,1,4]) -> 3 (real run, lane tree) |
| DF1-SPR-002 | done | unittest -q test_spread: Ran 5 tests OK (real run, lane tree) |
| DF1-SPR-003 | done | unittest -q full: Ran 6 tests OK (real run; lane tree; rerun on merged main needed) |
| DF1-SPR-004 | doing | - |

Totals: todo 0, doing 1, done 3, prototype 0, blocked 0, owner-only 0 (4 items)

## Evidence
- evidence/full-test.out  e370c111a98df15085a51db84a4800db4905f4468cc42b60a06c44b78e22f3e1  python3 -B -m unittest -q > full-test.out 2>&1 (worktree root)  (real run; python3 3.14.9, lane tree; rerun on merged main needed)
- evidence/sr001.out  1121cfccd5913f0a63fec40a6ffd44ea64f9dc135c66634ba001d10bcf4302a2  python3 -B -c "from spread import spread; print(spread([3,1,4]))"  (real run; python3 3.14.9, lane tree; rerun on merged main needed)
- evidence/sr002.out  67814c44a568edff87b03d152abd396453a5482a310fd70974325c8ca7abd234  python3 -B -m unittest -q test_spread  (real run; python3 3.14.9, lane tree; rerun on merged main needed)
- evidence/spread.py  1aae53d028bd43c7333e5ca941cab9757c5b321ce0edd8cd49b3bcebab81662e  copy of worktree spread.py (cp)  (real run; python3 3.14.9, lane tree; rerun on merged main needed)
- evidence/test_spread.py  a54feb5b2642d43ade58878a1572925675f8ac0df8566cd4226b953e02612de4  copy of worktree test_spread.py (cp)  (real run; python3 3.14.9, lane tree; rerun on merged main needed)

## Decisions within authority
- Wrote spread() with xs = list(xs) so iterators/generators also work. Why: max/min on a one-shot iterator would otherwise consume it. Revert: drop that line.
- Passed free-text to `pai queue mark --evidence` although help says PATH. Why: only way to give a short note; accepted by pai 0.5.0. Revert: re-mark items with a file path.

## Decisions for the owner
none

## Blockers
none

## Next
Next ID: none (after seal). RESTART.md: <DOGFOOD_HOME>/cache/practice-DF1-20261123/spread/RESTART.md
