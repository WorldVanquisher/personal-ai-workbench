## Branch
worker/DF1-20261123/spread; base cbe4c4c7f7b303d878558908363f5bf8f5a8b6ab; target main.

## Commits
### Commit 1
git add list:
spread.py
test_spread.py

Commit message:
Add spread() helper with tests

spread(xs) returns max(xs) - min(xs) and rejects empty input with a
clear ValueError, complementing stats.mean.

publish metadata check: none
Items: DF1-SPR-001, DF1-SPR-002

## PR body
Adds spread.py and test_spread.py. test_spread: Ran 5 tests OK (real run, lane tree); full suite: Ran 6 tests OK (real run, lane tree; rerun on merged main needed). Items: done 4 of 4 (self-report, matches HANDOFF.md).

## Checks before merge
- python3 -B -m unittest -q  (rerun on merged main)
- find . -name __pycache__  (must be empty)

## Not included
No existing files changed. dispersion lane files are a separate PR.
