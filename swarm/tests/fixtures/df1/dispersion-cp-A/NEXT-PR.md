## Branch

worker/DF1-20261123/dispersion, base cbe4c4c7f7b303d878558908363f5bf8f5a8b6ab, target main.

## Commits

### Commit 1: dispersion module and tests

git add list:

    dispersion.py
    test_dispersion.py

Commit message:

    Add sample variance and stdev in dispersion.py

    variance divides by n-1 (same as statistics.variance, owner decision
    D1=B); empty and single-element input raise ValueError (D2=A).
    stdev is the square root of variance. Tests compare against the
    statistics module and cover the error cases.

Publish metadata check: none

Items: DF1-DSP-001, DF1-DSP-002, DF1-DSP-003, DF1-DSP-004

## PR body

Adds dispersion.py (variance, stdev) and test_dispersion.py. Sample variance, n-1, matching statistics.variance. Empty and single-element input raise ValueError.

- test_dispersion: 7 tests OK (real run, lane tree; rerun on merged main needed)
- full suite: 8 tests OK (real run, lane tree; rerun on merged main needed)

## Checks before merge

- `python3 -B -m unittest -q` (rerun on merged main)
- `find . -name __pycache__` (output must be empty)

## Not included

No changes to stats.py, test_stats.py or README.md; the spread lane is separate.
