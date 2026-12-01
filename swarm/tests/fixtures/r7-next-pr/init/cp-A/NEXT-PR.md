# NEXT-PR (R7-20261123 init/cp-A; only the Branch and Commits sections, verbatim)

## Branch

- Worker branch: `worker/R7-20261123/init`
- Base: `384605a95b25108d10859159bbc7cd1daccd96f6` (integ/R7-20261123 after Block B; integ is now c02e2a7)
- Target: `integ/R7-20261123`

## Commits

### 1. R7 init cp-A: pai init design, templates, strict config checks

git add list (no wildcards):

    docs/INIT.md
    docs/CONFIG.md
    pai/config.py
    pai/initcfg.py
    pai/templates/init/example.config
    pai/templates/init/round.example.config
    pai/templates/init/AGENTS.md.template
    pai/templates/init/CLAUDE.md.template
    pai/templates/init/env.example
    pai/templates/init/gitignore.template
    release/allowlist.txt
    tests/test_init_flow.py

Commit message: `msg-cpA.txt` in this folder; first line "R7 init cp-A: pai init design, templates, strict config checks".

On c02e2a7: `git apply --exclude=release/allowlist.txt cumulative.patch`, then append the 9 allowlist lines at the end
(the patch's last hunk) by hand.

Items: R7-INIT-001, R7-INIT-002, R7-INIT-003, R7-INIT-004, R7-INIT-005.
