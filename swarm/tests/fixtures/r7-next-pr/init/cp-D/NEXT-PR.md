# NEXT-PR (R7-20261123 init/cp-D; only the Branch and Commits sections, verbatim)

## Branch

- Worker branch: `worker/R7-20261123/init`
- Base: `384605a95b25108d10859159bbc7cd1daccd96f6` (the worktree was not moved overnight; integ is c02e2a7 or later)
- Target: `integ/R7-20261123`

## Commits

### 1. R7 init cp-A: pai init design, templates, strict config checks

As in cp-A/NEXT-PR.md (cumulative.patch here contains it).

### 2. R7 init cp-B: pai init in one step, strict doctor, FIRST-USE 2a-5

git add list (no wildcards; the whole cumulative patch, cp-A included):

    docs/INIT.md
    docs/CONFIG.md
    docs/FIRST-USE.md
    docs/FIRST-USE.zh-CN.md
    pai/cli.py
    pai/config.py
    pai/doctor.py
    pai/initcfg.py
    pai/templates/init/example.config
    pai/templates/init/round.example.config
    pai/templates/init/AGENTS.md.template
    pai/templates/init/CLAUDE.md.template
    pai/templates/init/env.example
    pai/templates/init/gitignore.template
    release/allowlist.txt
    tests/test_init_flow.py
    tests/test_doctor_strict.py

Commit message: `msg-cpB.txt` in this folder; first line "R7 init cp-B: pai init in one step, strict doctor, FIRST-USE 2a-5".

On a newer integ: `git apply --exclude=release/allowlist.txt cumulative.patch`, then append its 10 allowlist lines by hand.
Then the proposals: launch-init-routing-and-lookup.patch, workbench-doctor-config-rows.patch (fix),
round-core-config-shared-writer.patch (rules), pyproject-init-templates.patch (mastermind).

Items: R7-INIT-006, R7-INIT-007, R7-INIT-008, R7-INIT-009, R7-INIT-010, R7-INIT-011, R7-INIT-012, R7-INIT-013, R7-INIT-014.

### 3. R7 init cp-C: shared writers, newbie end-to-end test, final docs

Same add list as commit 2 (the files changed again; no new file). Commit message: `msg-cpC.txt`, first line
"R7 init cp-C: shared writers, newbie end-to-end test, final docs". Committing 2 and 3 as one is fine: the patch is
cumulative.

Items: R7-INIT-015 (and the cp-C changes to 003, 008, 009).

### 4. R7 init cp-D: Chinese twins and self-review fixes

The add list of commit 2 plus two new files:

    docs/INIT.zh-CN.md
    docs/CONFIG.zh-CN.md

Commit message: `msg-cpD.txt`, first line "R7 init cp-D: Chinese twins and self-review fixes". Commits 1 to 4 may be one
commit: the patch is cumulative.

Items: R7-INIT-016, R7-INIT-017, R7-INIT-018.
