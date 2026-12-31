# pai release notes

## 1.1.3 (released 2027-01-01; tag v1.1.3)

A guard hook that times out or crashes now refuses the call; before, Claude Code ran the command as if the hook had
allowed it. Each guard hook has `"onFailure": "block"` and `"timeout": 120` (seconds). This needs Claude Code 2.1.295 or
newer: `pai round launch` (with or without `--headless`, the preview too), `pai run`, `pai next` and `pai recover
--apply` ask `claude --version` first and start nothing when it is older or cannot be told (`claude update` upgrades
it). A lane launched by 1.1.2 keeps its old hooks (no `onFailure`; `pai round status` shows `guard old`) until it is
stopped and launched again with `pai round launch LANE --write`.

What counts as a refusal is unchanged: the guard's own checks are those of 1.1.2.

Known limits: a guard that ends normally but prints something Claude Code cannot read still lets the command run. The
version is asked from PAI's folder, not the lane's worktree, so a login shell whose profile picks another `claude` by
folder can start a version that was not checked. `pai round launch` refuses to start a window when the login shell's
profile prints text without a line end or leaves a background program writing to its output ("could not tell which
Claude Code this is"). A lane started by `pai run` before this version keeps its old hooks and still shows `guard on`.

## 1.1.2 (released 2027-01-01; tag v1.1.2)

The guard refuses everything 1.1.1 refused, with the same reason, and refuses a few more commands. It does not refuse
less: replayed through the guard with each lane's own settings, 232 commands that the
guard refused in real lanes are refused 194 times by 1.1.1 and 195 times by this version, and each of the 194 is
refused here with 1.1.1's reason. The one more is a write to a relative path in the lane's own folder after `cd $W/scratch` and
`. $W/env.sh` (`cd $W/scratch; . $W/env.sh; ... > web.out`): an ordinary write the guard can no longer place, not a
dangerous one. It needs the `cd $W` first: `. $W/env.sh; echo a > src/x` is still allowed. This version does not
reduce false refusals.

- How: the hook first runs all the checks of 1.1.1 exactly as 1.1.1 runs them; only when they allow are the checks
  run once more with the readings added since, which can then only add a refusal.
- Closed (only more refusals): lines after a `<<` that bash does not read as a here-document are now checked: in
  arithmetic (`x=$((1<<y))`, nested ones too), in an array subscript (`a[1<<y]=2`), inside quotes, after a backslash
  or in a comment. So are pkill, `tmux kill-server` and `kill $PID` after a here-document with a delimiter such as
  `E-1` (these three under `pai round` only; `pai run` checks them as 1.1.1 does); scripts run as `timeout 5 bash f.sh`, `nice -n 10 bash f.sh`, `time -p bash f.sh`, `if bash f.sh; then`,
  `{ bash f.sh; }` or `! bash f.sh`; and, with task paths set, a write after `. file`, `source file` or `eval`, which
  can change a variable (it is checked once more as if the variables were unknown).
- Unchanged from 1.1.1: a delete or kill target must be a literal path; a variable is not read for it
  (`W=/path/to/work; rm -rf $W/orig` is still refused). A write through a relative value (`F=src/x.py; echo > $F`)
  is judged as in 1.1.1. The words of a comment are read, as in 1.1.1.
- Checking takes a little longer: an ordinary command 0.06 s → 0.07 s; in the worst case, a command written to be slow,
  10.2 s → 22.9 s.
- `pai run --dry-run` next to a task note that is not UTF-8 now names that note ("cannot be read: fix or move it")
  instead of stopping with a traceback.

Known limits (allowed, as in 1.1.0 and 1.1.1): a write through a variable whose value the guard cannot see
(`echo x > $W/f`) when no task paths are set, also after `. file`; `$(git log ...)` and, under `pai run`,
`git log --format=... | sh`, whose output bash runs; `GIT_TRACE=f git status` and `GIT_EXTERNAL_DIFF=prog git diff`; what
`python3 x.py`, `node x.js`, make or any other program that is not a shell does; when no task paths are set, a script
that the same command writes and then runs (`printf pkill > o; sh o`); and a script started through `coproc`,
`exec -a x`, `env -u X`, `setsid`, `stdbuf` or `ionice`. Also still allowed: `cat <<<abc` followed by `pkill a` on the
next line, and `${a:1<<y}`.

New false refusal: with two here-documents in one command, if the first contains an unclosed `((`, `$[` or `x[y[0]`
(a regular expression such as `foo[^[]+` is enough), the text of the second is read as commands, so prose in it that
says "git push" is refused.

## 1.1.1 (released 2026-12-31; tag v1.1.1)

Fixes and a smoother first run after 1.1.0: the QUICKSTART shows the archive install inline, the first-run hints suggest
one worker, the guard reads scripts with the rules of typed commands, and a lane that is `DONE` with queue items still
`doing` is no longer counted as finished. There are no new commands and no files to migrate, but a worker may now be
refused a script that 1.1.0 let it run: see "Upgrading from 1.1.0".

### Upgrading from 1.1.0

The guard now reads the scripts a worker runs (one the same command writes with a here-document, or an untracked one in
the worktree or the lane's folders run with `bash F`, `sh F`, `. F`, `source F` or `./F`) with the rules of a typed
command, not only the git rules. Ordinary scripts can therefore be refused where 1.1.0 ran them, for example a script
with:

- `trap 'rm -rf "$TMP"' EXIT`, `kill $PID` or `rm -f *.pyc` (lanes started by `pai round launch`, which use
  `--strict-destructive`: a delete or kill target must be a literal path or pid, not a variable or a glob);
- when the task has paths set: `> "$OUT"` (the guard cannot tell where a variable points) and `mkdir -p build` (outside
  the task's paths).

When a worker is refused, the message names the script and, when the guard can tell, the line. What to do:

- In the worker: write the literal path or pid instead of the variable or glob (`rm -rf /opt/x/work/tmp.1`, `kill 12345`),
  write inside the task's paths, or run the step as a typed command the guard can read.
- As the owner: run the script yourself, add the folder it writes to to the task's `paths:`, or commit the script (a
  script tracked by git is not read: it is the repository's own).

A file run as `./F` whose first line names a program that is not a shell (`#!/usr/bin/env python3`, `#!/usr/bin/node`) is
not read as shell: it gets only the git rules, as in 1.1.0.

`#` comments are read as in 1.1.0: the guard does not cut them. A refused command named in a comment at the end of a line
is still refused, as in 1.1.0 (`ls # then git push` typed, or in a script). In a script, a line that starts with `#` is
skipped, as in 1.1.0. Because scripts now also get the write, delete and kill rules, a script line with such a command
after a `;`, `&&` or `|` in its comment, such as `make # done; pkill the old server` or
`ls # tidy; rm -rf /opt/x/old`, can now be refused where 1.1.0 ran the script (the words of the comment are read as a
command). What to do: put the comment on a line of its own (`# done; pkill the old server`, then `make`), or word it
without the command. A script that the write, delete and kill rules cannot parse as a whole (an apostrophe in a comment
at the end of a line: `ls # it's done`) is read by them line by line, and the git rules then also read its `#` lines
(a quote left open across a `#` line hides the commands after it from 1.1.0): such a script with a line like
`# git commit is the owner's job` can be refused. Reword the comment or close the apostrophe.

Everything 1.1.0 refused is still refused: the guard first runs the checks of 1.1.0 on the same text 1.1.0 read, and
the 1.1.1 checks only after those allowed, so they can only refuse more.

### Changed

- **First-run hint.** `pai task new … --write`, `pai task list` and `pai init` suggest `pai run --dry-run --workers 1`
  (then `pai run --workers 1`) while at most one note is todo. Before, they suggested a bare `pai run --dry-run`, which
  plans two lanes and reports `NO TASK` for the second. With two or more todo notes the hint is unchanged. When no note is
  todo after `pai task new --write`, it says there is nothing for `pai run` to take. README, FIRST-USE (English and
  Chinese) and the two-lane example transcript say the same.
- **Guard: scripts get the rules of typed commands.** A script that the same command writes with a here-document and runs,
  and an existing script in the worktree or the lane's folders that a command runs, used to get only the git rules. Now
  they are also checked for where they write (`echo x > /etc/hosts`, `sed -i`, `cp` outside the task's paths) and, with
  `--strict-destructive`, for what they delete and kill (`pkill`, `tmux kill-server`, `rm` outside the lane). The refusal
  names the script and, when it can tell, the line. A script is allowed where the same commands typed would be: with no
  task paths, writes inside the worktree, the lane's folders or a temporary folder; with task paths set, writes only
  inside those paths, the lane's folders or a temporary folder, to a path the guard can read (`> "$OUT"` and
  `mkdir -p build` outside the paths are refused). Relative paths are read from the hook's working folder; a `cd` inside
  a script is followed inside that script only. A file run as `./F` is read as shell when its first line names a shell or
  it has no `#!` line; with `#!/usr/bin/env python3`, node or another program it gets only the git rules, as in 1.1.0.
  Not read: a script tracked by git, a link, one over 16 KiB or 300 lines, one outside the worktree and the lane's
  folders, and what `python3 x.py`, `node x.js` or make does. See "Upgrading from 1.1.0".
- **QUICKSTART (English and Chinese).** The install section shows the archive install inline (sha256 check, unpack,
  `bin/pai install`), says an empty folder is enough for a first try, that git needs a name and email, that `pai doctor`
  lists a missing `claude` under ESSENTIAL after `pai init`, and that `pai pr plan` is expected to end with BLOCKED lines
  in a practice folder. The first `pai run` examples use `--workers 1`. A test keeps the two QUICKSTART files in step,
  including the `pai` commands written inline. It also says that you, not the worker, commit the first task's work.

### Fixed

- A headless lane that has `DONE` but whose queue still has an item `doing` is no longer counted as finished:
  `pai round pause`, `wait`, `report`, `brief` and `night` say "DONE is there, but N item(s) in its queue are still marked
  doing".
- In a round where a lane ran headless, `pai round pause`, `resume`, `status --json` (`resume_plan`) and `brief` print
  `pai round launch LANE --headless --detach --write` for a lane that never started, not the window launch with
  `--paste-prompt`.
- The guard refuses two kinds of command that 1.1.0 let through although bash runs the refused part: a comment that
  ends in a backslash (`echo ok # note \` then `pkill -f claude`: the backslash in a comment does not join the next
  line), and a comment line whose apostrophe made the guard read the following lines as quoted (`V=$(cat VERSION)`,
  `# it's the tag`, `git push`, `# won't retry`). After a here-document delimiter with more after the word
  (`cat <<E-1`, which 1.1.0 read as `<<E` and so skipped the lines after the real end), a write outside the allowed
  folders and `rm` in the lines after the real end are now refused too. **Known limit:** other commands there are still
  allowed, as in 1.1.0: after `cat <<E-1`, `x`, `E-1`, a line `pkill -f claude`, `tmux kill-server` or `kill $PID` is
  allowed, typed and in a script. These are extra checks that run
  after those of 1.1.0; a test keeps a table of commands and scripts with the verdict 1.1.0's guard gave each one, and
  another compares this guard with 1.1.0's on a few thousand seeded random commands and scripts: nothing 1.1.0 refused
  is allowed.
- `pai task list` names a note it cannot read (for example one that is not UTF-8, or a folder named `x.md`) and lists the
  others, instead of stopping with a traceback.
- `pai round new`: when the core configuration cannot be written, the `pai init ...` line it prints now runs
  (`pai --config PATH init ...`, every word quoted).
- `pai round review`: the hint for a lane without `DONE` names `--max-budget-usd`; in a `LANES.toml` round the `--spec`
  refusal names the lane's own prompt file.
- `pai round prplan` reads the `NEXT-PR.md` a headless lane hands in beside `DONE`.
- The rules page no longer shows a `pai round answer ... --choice` command, which does not exist, for a lane stopped at a
  dialog.
- `pai round launch --stop-at-5h 92%` (and `--stop-at-week`) accept the percent sign.
- `pai round next` on a lane that has no `RESTART.md` says to launch it.
- `ROUND.md` and `ROUND.zh-CN.md` list every `pai round new` option, give a `web` synopsis and match the commands.

### Tests and CI

- CI: an unrelated apt source failing (for example a 403 from a third-party repository) no longer fails the tmux install
  step. `.github/workflows/ci.yml`, `swarm/examples/ci-swarm-tests.yml` and `swarm/tests/container_check.sh` retry
  `apt-get update` once and carry on if it fails again; the install itself and `tmux -V` still fail the step. The tests
  pin the order and form of the `apt-get` lines.

## 1.1.0 (released 2026-12-13; tag v1.1.0)

Pausing a round, headless lanes that run in the background and can be waited for, a review in one command, claude's
usage limits in `pai round status`, a summary of a night's rounds, a spending line that pauses the round, a stricter
guard for round lanes, review notes that can be taken back, a warning for lanes that may write one file, helper
commands, and a number of fixes. There are no files to migrate, but headless runs and the guard behave differently
from 1.0.0: read "Upgrading from 1.0.0" below.
<!-- The commit numbers in these comments are commits of pull request 18, which reached main as one squash commit. -->

### New

- `pai round review-input LANE REVLANE [--round-file ROUND.json] [--spec FILE] [--write]` builds the read-only
  `input/` of a review lane from a finished lane's `patches/` and `commit-messages/`: the code after the patches, one
  diff, the commit messages, the patches, the proposals and the lane's task. It refuses when the lane has no `DONE`,
  the patch numbers have a gap, a patch does not apply or names a path outside the copy, the result differs from the
  lane's worktree, or `input/` exists. It changes no Git repository. See docs/ROUND.md.
- `pai round integrate --with-reviews` (off by default; without it the output is unchanged) applies the
  `proposals/*.patch` of a lane's review lane right after the lane's own patch and before the next lane. The review lane
  of `X` is the lane of the round named exactly `Xrev`; it counts once its handoff folder has `DONE`. No such lane, no
  `DONE` or no patch is one plan line, not an error. Each review patch gets a line (result, files, earlier patches on the
  same files, who it conflicts with); a patch that is empty, binary, a rename or copy, a symbolic link or names a path
  outside the repository is `REFUSED` with the reason, counted with the conflicts (exit 1), and the rest goes on. A
  `REVIEW.md` that mentions a blocker gets a "read it first" line; nothing is concluded from it. A review lane's patches
  are not applied a second time by `--proposals all`. See docs/ROUND.md.
- `pai round status`, `pai round budget` and `pai round wait` now show how much of claude's 5-hour and weekly usage
  limit is used, as claude itself reports it in the rate-limit events of its headless logs: one line with both
  percentages, when each window resets, when the log the reading came from was last written, and which lane's log it
  was. (`wait` prints it when it ends because the lanes are done, not after a `--timeout`.) The figure is claude's for
  the whole account, not what the round spent. It is read only from the logs already on disk, so it can be hours old;
  nothing asks claude for a fresh one. A window whose reset time has passed is marked expired, and a window that is
  missing or has a value that cannot be right is shown as unknown. `pai round status --json` and `pai round budget
  --json` gain a `quota` key when there is a reading; with no headless log, or no usable reading in it, the output is
  unchanged. `pai round launch --headless` accepts `--stop-at-5h PERCENT` and `--stop-at-week PERCENT` (above 0, up to
  100): a launch is refused when the newest unexpired reading is at or above PERCENT, and goes ahead, saying the usage
  is unknown, when there is no reading or it has expired. When several lanes are launched together with one of these
  options, the line is checked again before each lane; the lanes after the point where it is reached are not started
  and the output names them, and runs that are already going are not touched. A run whose last rate-limit event from
  claude has a status (the event's own or a window's) other than `allowed` or `allowed_warning` now ends with a `USED
  UP` line that gives the reset time and the `pai round launch LANE --headless --resume` command to continue; the
  words of the result text are not used for this. The real logs this was checked against (451 `allowed` and 4
  `allowed_warning` events) contain no used-up event, so that case is covered only by events made up from the meaning
  of the fields.
- `pai round night [ROUND ...] [--since YYYY-MM-DD] [--vault DIR] [--json]` sums up a night in one read-only command:
  it reads every round under the vault's `Agent Inbox` created on `--since` or later (default: yesterday and today),
  or the rounds you name (a round name, a state folder or a ROUND.json), and writes nothing. The `pai round night`
  output is Markdown that can be pasted into Obsidian as it is: one table per project with a row per lane (state, the
  review lane's state, the review's conclusion line, patches, cost), then "Not finished", then totals (rounds, lanes,
  known cost, runs of unknown cost). `pai round night` quotes the conclusion of a review as the first line of the
  review lane's `REVIEW.md` that states it, as written (a `|` is escaped so the table holds), or says `没找到结论行 (no
  conclusion line found)`; it does not summarise the review text. `pai round night` lists under "Not finished" the
  lanes that are not done (ended without DONE, failed, sign-in expired, killed, running or not started), lanes that
  are done and have no review, and lanes whose conclusion line names a blocker or a major with a number above 0
  (`blocker 0, major 1`, `1 个 major`); only the review's own sentence is quoted, and it does not judge whether the
  finding was fixed. A conclusion line that says blocker or major with no number is not flagged. `pai round night`
  takes lane states from `round_wait.hl_state` and costs from `round_collect.lane_usage` and
  `round_collect.round_total`, as `pai round report` does; a round it cannot read is one line in the output and the
  exit code is 1, while the other rounds are shown as usual.
- `pai round review LANE [REVLANE] [--round-file ROUND.json] [--spec FILE] [--max-budget-usd N] [--timeout SECONDS]
  [--resume] [--write]` runs the four manual steps of a review in one command: `pai round wait LANE`, `pai round
  review-input LANE REVLANE --write`, `pai round launch REVLANE --headless --detach --write` and `pai round wait
  REVLANE`. Each step calls the function of that command. `REVLANE` defaults to the lane that `review = true` created
  for `LANE`; without one, the command says so and exits 2. Without `--write` it prints one line per step, what the
  step would do and where things stand, and writes and starts nothing. With `--write` it prints one line per step and
  ends with a summary: how the two lanes ended, what their headless runs cost, where `REVIEW.md` is, and whether the
  review left patches. It stops and says which step, why and how to go on when the lane has no `DONE`, a patch does
  not apply, the round is paused, claude is not signed in, there is no budget, or the review ended without `DONE`
  (including when it reached its budget). The same command can be run again: a lane that has `DONE` is not waited for,
  an `input/` that matches the lane's current patches is kept, an `input/` that differs stops the command and is never
  replaced, a review that is running is waited for and not started twice, and a review that has `DONE` only prints the
  summary. `--max-budget-usd`, `--timeout` and `--resume` go to `launch --headless` unchanged. Exit code 0 means the
  review is handed in (it has `DONE` and `REVIEW.md`), 1 means the command stopped at a step, 2 means wrong use.
  Without `--write`, 0 only means that nothing would stop the steps now (no review exists yet) and 1 means a step
  would stop. When a step stops, the command prints the command to run again, quoted for the shell and with `--spec`,
  `--max-budget-usd`, `--timeout` and `--resume` as you gave them. It merges nothing and changes no Git repository,
  branch or worktree. See docs/ROUND.md.
- `review = true` in a lane of `LANES.toml` (optionally `review_template = "FILE"`) makes `pai round new` also create a
  review lane `<lane>rev` with its own worktree, queue and prompt. Its guard allows writes in its own handoff and work
  folders, and under one placeholder folder in its worktree that names nothing in the repository. pai does not start the
  review lane or merge its patches, and `--lane alpha` alone does not bring `alpharev`. Files without `review` behave as before. See docs/LANES.md.
- `pai round pause [--now] [--write]` and `pai round resume [--write]`. While a round is paused, `launch --write`,
  `inject`, `next --send` and `new --write` into it are refused, and `status`, `report`, `brief`, the board and the
  round's vault note say so; `status --watch` holds once no lane is working. `--now` also runs `pai round stop`, so only
  sealed, idle sessions end; a working lane is never interrupted. `resume` prints the order to continue in and starts
  nothing itself. <!-- e993ecc c6850e3 -->
- The commands that start or send something, and `pause` / `resume`, share a lock per round
  (`ROUND.json.dispatch.lock`): a command already in the middle is waited for, and after `--lock-wait` seconds
  (default 60) the pause gives up, writes nothing and names the holder. <!-- 8331d68 -->
- `pause --write` asks each lane that is working to finish its current Block, seal it and stop: one fixed message, sent
  once per pause through the same checks as `pai round inject`; the pause record says which lane got it. It is a
  request that nothing enforces, and it has not been tried with a real Claude. A lane that cannot take it gets nothing
  and the exit code is 1; the pause holds. `--no-stop-message` sends nothing. The prompt templates tell a worker to obey
  it. <!-- 8331d68 30d73b6 -->
- `pai round web` shows headless runs: per lane whether one is running (since when, how long ago anything moved, and "quiet
  too long"), the runs and cost so far (runs of unknown cost counted apart), the last run's result, the refused calls,
  claude's own words when a run ended with an error and the sign-in hint, and whether `DONE` is there; one line gives the
  cost of the round and the `[budget] pause_at_usd` line. It reads the same functions as `pai round status`, stays
  read-only, and a round without headless runs looks as before. A headless lane without a tmux window is no longer shown
  as a red `no-window`, and the page can be used on a phone-width screen.
- `pai round web` is readable on a phone: at 640 px wide or less, each row of the lane, headless-run and check tables
  becomes a card, with the lane name and state on top and every other value labeled by its column name. On a headless
  lane's card the state word comes first, then whether `DONE` is there, the last run and the cost; long text (refused
  calls, claude's words, tmux window, worktree, branch, session name, notes) is folded under a summary that opens with
  a tap, or with Tab and Enter or Space. The cards are drawn again on every refresh; what you opened
  stays open.
  A headless lane's state is now said in words, taken from the same `hl_state` judgment as `pai round wait`: "已交" when
  the lane's last run ended cleanly and `DONE` is there, and a highlighted "⚠ 跑完了，但没有 DONE" (with a red card edge on a
  phone) when it ended without `DONE`; the other states are "⚠ 失败", "⚠ 登录失效", "⚠ 中途被杀", "在跑" and "没开始". `GET
  /api/round/status` carries it as `headless.hl`. Wider than 640 px the tables stay tables (up to 760 px they still
  scroll inside their own box), with one added state column in the headless-run table and the state word appended to a
  headless lane's state in the lane table; the page follows the system's light or dark setting, stays read-only, loads
  nothing from outside and keeps its Content-Security-Policy.
- `pai round web` keeps the folds you opened or closed when you press "refresh": a fold is remembered by its table,
  lane and column, a lane that is gone loses its record, and the keyboard focus returns to the same summary if it was
  on one. The state lives only in the page's memory and nothing is written to browser storage; a reload of the page,
  or crossing the phone/wide breakpoint, resets every fold to the default. `pai round web` shows one line with the
  5-hour and weekly usage of claude's limits above the headless runs: it is the line `pai round status` prints, built
  by the same function. The figure comes from logs already on disk, so it can be hours old (the line says when it was
  read); nothing asks claude for a new one. The line is not shown when there is no reading. `GET /api/round/status`
  has a new key `quota_text` (the same line as a string, or `null` without a reading); the existing keys are
  unchanged.
- `pai round report`, `brief`, `budget`, `close` and `metrics` describe headless lanes by how their last run ended and
  whether `DONE` is there, instead of asking for windows and checkpoints they never had. BOARD.md and the notes of
  `pai round status --write-vault` do the same, with new `headless_*` front matter fields. A round without headless lanes
  reads as before.
- The worker guard refuses `git apply --check` with an option built by the shell (`$X`, `$(...)`, backquotes), which could
  have turned into `--apply`; a patch file kept in a variable needs `--` before it
  (`git apply --check -- "$P"`), as the refusal says; `$DIR/x.patch` works as before.
- The worker guard reads a shell script in two cases: when one command writes it with a here-document and then runs it,
  and when a shell runs a file that exists, is at most 16 KiB and under 300 lines, lies in the worktree or the lane's own
  folders and is not tracked by git. The refusal names the script and the line. It does not read scripts run by
  `python3`, `node` or `make`, or a script reached in another way (a variable, `cd` first, `if`, `timeout`, `xargs`,
  a copy under another name): it guards against slips and is not a sandbox.
- `pai agents notes withdraw` appends a withdrawal mark to a review note, `pai agents notes add --replaces` writes a
  corrected note and withdraws the old one, and `pai agents notes add ROUND _round` writes a note on the round as a
  whole. Notes are still never attached to a message by themselves. <!-- 968080e -->
- `[run] add_round_docs = true` in `round.toml` adds the round's state folder and the prompt library to every lane
  `pai round launch` starts. It is off by default: the state folder also holds the other lanes' handoffs and the review
  notes. <!-- 7a488da -->
- `review.integrate_copy_dirs` in the workbench project file names folders (for example installed dependencies) that
  `pai round integrate --test` copies from the main clone into the merged copy before the project's check. They are
  copies, not links; nothing is installed or fetched. <!-- 48cc19a -->
- `pai round new` warns when two lanes of `LANES.toml` may write one file: the same path in `scope.write`, or in
  `scope.write` and `scope.append_only`, also spelled with `./` or repeated slashes or differing only in case, and a
  folder holding another lane's path. Files that are `append_only` in both lanes are not listed. The preview prints the
  lines, `--json` has them as `lane_warnings`; nothing is refused and the exit code does not change. Paths are compared
  as text: `*`, `?` and `[` are not expanded, so an overlap through a pattern is not reported. <!-- e557549 2261f91 -->
- Both `pai doctor` forms name the JEV usage ledger and what decided its place (`PAI_JEV_USAGE_LOG`, `PAI_SWARM_HOME`
  or the default). At the default place the line also says to set one of the two before tests and rehearsals. The file
  is not opened. <!-- 7d36f0e -->
- `swarm/publish_check.py --repo R --range BASE..HEAD --release-notes FILE` finds commit numbers in release notes that
  are no longer in the history of `HEAD`, as they are after a rebase. For a stale number it names the new one when
  exactly one commit in `BASE..HEAD` has the same subject; `--fix` writes those into the file. It is a check of its
  own (no attribution check in that run), it is not part of `tools/verify.py`, and it exits 1 while a stale number is
  left. If `--fix` cannot write a later file, the error names the files it already rewrote. <!-- 212230c 57ca512 -->
- `python3 -B swarm/squash_base.py --repo PATH --branch BRANCH --onto MAIN` plans the rebase after a squash merge. It
  finds a commit on main's first parents whose tree is identical to a commit of the branch, prints the
  `git rebase --onto` command, the number of commits it replays, the commits main has since, and the first commit where
  the replay will conflict, with the files; it warns when the branch merged main after the squash. It changes nothing
  and does not run the rebase. It is not a `pai` subcommand. The trial merge reads merge attributes from the checkout
  in `--repo`, not from the commits being replayed, so the prediction can be wrong in either direction; and Git may
  refresh the modification time of an object that already exists, so it is not true that no object is touched.
  <!-- 5166f47 9244a4d 318ec83 525eb25 -->
- `python3 -B tools/full_checks.py --repo REPO --base BASE --ref REF` runs the full local checks of one commit in one
  command, on a `git archive` copy of it and in a clean environment: the publication check, `tools/verify.py`, both
  test folders through `tools/strict_unittest.py`, `tests/` without git on PATH, the command inventory, the fake-agent
  smoke, the worktree rehearsal, the manual check and `git diff --check`, plus test modules named with `--tests`. Each
  step is reported as passed, failed or skipped with the reason. Linux and macOS; the repository is only read.
  <!-- 0ab6dec -->

- `pai round launch LANE --headless --detach --write` runs a lane in the background, in a session of its own, so it goes on
  when the terminal closes. Several lanes can be started with one call: every lane is checked first and none is started
  when one would be refused. `pai round wait [LANE ...]` waits for the runs without writing anything, prints how each
  ended, its cost and whether the handoff has its `DONE` file, and exits 1 for a failed run and 2 at `--timeout`.
  <!-- a84c2c5 4c9b8a2 f95401c b6e77a9 -->
- When claude ends a headless run with an error, the report quotes what it said (masked, one line), and an expired
  sign-in is named as such, with the command that fixes it. Before, such a run read `exit 1, success`.
- `pai round launch --headless` asks `claude auth status` before it starts anything (preview and `--write`; a batch asks
  once). If claude says in so many words that it is not signed in, nothing starts, the exit code is 1 and the line names
  `claude auth login`. If the question cannot be answered (no such subcommand, a timeout of 5 s, an output it does not
  know) it only warns and starts. A set `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY` or similar variable is looked at by
  name only and is never refused; the preview also notes a lane whose last run ended on the sign-in. It has been tried
  with a stand-in claude only: how the real `claude auth status` answers for a login that has expired and cannot be
  renewed is not known, so this does not stop every expired login.
- A headless run counts the tool calls claude was refused, by who refused them (the guard, claude's permission layer, its
  classifier, its built-in safety check). `pai round wait --refusals` lists them and `--full` shows whole commands;
  credentials are masked by pattern, so read the list before you share it. <!-- 6f075f3 88e277b 0bd677c -->
- `wait` also checks the files a lane's handoff names and says which of them are missing. <!-- 88e277b f7f6b7e 6cb3b1b -->
- `[budget] pause_at_usd = N` in `round.toml` pauses the round, as `pai round pause --write` does, once its recorded
  spending reaches N US dollars. It is off when unset, fires once per line, and counts recorded cost only. <!-- 37b4a00
  ae7395c 65f10e2 2e1afda -->
- `pai round status` shows the heartbeat of a running headless run and marks one that has been quiet for longer than
  `[headless] quiet_after_s`. <!-- 21ef811 929e5ba 394276e -->
- `[headless] mcp_config` names the one MCP configuration file that headless runs load, and `[headless] disallowed_tools`
  adds deny rules. `pai doctor` checks both, and `allowed_tools`, the way launch does. <!-- 4e2a4d9 515476c cbcf4a8 -->
- A headless run that times out is ended in two steps (SIGTERM, then SIGKILL after `--grace`) and leaves a partial report:
  Git status and diff, the newest checkpoint, and what claude had done. <!-- 84cd97e d54a5e7 -->
- The `pai round` commands that read a round take `ROUND.json` both as an argument and as `--round-file`. <!-- 3af4697 -->
- `python3 -B tools/claim_check.py --repo . --range BASE..HEAD` checks by experiment what a commit says about its tests: it
  puts the product files back to the parent's version in a copy and the tests must fail. Linux and macOS.
  <!-- b3e7c94 af8ad82 6c778e2 -->
- `swarm/publish_check.py` also rejects experiment leftovers in the lines a commit adds (`--no-leftovers` turns it off).
  <!-- e87b11f af8ad82 -->
- `tools/full_checks.py` has an `env-matrix` step: the changed test modules run in three unclean environments.
  <!-- bfa2e2f 1ab16b9 -->

### Upgrading from 1.0.0

Install the new archive the way docs/REFRESH.md describes (verify it, extract it, run its `bin/pai install`); 1.0.0 stays
in `versions/` for a rollback. Configuration files, notes, run state and rounds are not touched by the install and need
no migration, and the read-only `pai round` commands change none of them. A command that writes does write them: for
example `pai round pause --write` rewrites `ROUND.json` (it adds a `pause` key and writes the keys sorted). What is
different in use:

- **Headless runs load no MCP server** unless `[headless] mcp_config` names a file, whatever your own Claude settings list.
  <!-- c3664da -->
- **Headless runs always pass a deny list**: web fetch and search, `git push`, `git remote`, `curl`, `wget`, `ssh`, `docker`,
  `sudo`, `pip install`, `npm install` and others, and the forms of `git apply --check` that write. `round.toml` can add to
  it, not remove from it. It is not a sandbox: an interpreter you allow can still reach the network. <!-- c3664da -->
- **Headless runs allow four read-only Git commands by default**: `git apply --check`, `git status`, `git log` and
  `git show`. <!-- 2caa7c5 e77d4bc -->
- **The headless claude no longer gets your `PAI_*` variables or `VAULT`.** It gets a private `PAI_SWARM_HOME` and an empty
  private `XDG_CONFIG_HOME`, and the pai it runs does not follow the `pai.*` keys of the lane's own repository. `HOME` is
  unchanged. Other tools that follow `XDG_CONFIG_HOME` see the empty folder too. <!-- 76be996 2e0e631 -->
- **Processes and tmux servers a headless run leaves behind are ended** when it ends, and its private `TMPDIR` is removed.
  <!-- 92e62c0 90757ea -->
- **`--timeout` and `--grace` refuse values that make no sense** (`--timeout` 0, negative, not finite or above 2000000 s;
  a negative or not finite `--grace`) before anything starts. <!-- 9782071 a2b249e -->
- **The output of a headless run is `<time>.jsonl`**, one event per line, instead of `<time>.json`. Old files are still read.
  <!-- d54a5e7 -->
- **The guard of round lanes refuses more**: deletes whose target it cannot verify, kills by name, writes through links, shell
  standard input or a changed folder, `git diff`, `log` and `show` with `--output`, and unpacking or applying outside the
  lane's folders. It also stopped refusing several kinds of read-only work. It remains a filter for the usual ways of
  writing a command, not a sandbox. <!-- 8a6c96a 6ef0b6b a1255f0 18ec37b 41d73cb caa7443 dbf4b33 -->
- **`round.toml` is looked for under `$XDG_CONFIG_HOME/pai/`** when that variable is set; it was always `~/.config/pai/`.
  Move the file if you have the variable set to another folder. Until you do, `pai doctor` only prints an `info` line
  (`no round configuration at …`) and the round runs on the built-in default: your `[headless] allowed_tools` and
  `disallowed_tools`, `[budget]` and the other settings are not applied. <!-- 2e0e631 -->

Going back to 1.0.0 after you used the new version: run `bin/pai install` from the 1.0.0 folder. Rounds, handoffs and
notes still read. 1.0.0 does not know the new `round.toml` keys (`[run]` and `add_round_docs`, `[budget] pause_at_usd`,
`[headless] quiet_after_s` and `disallowed_tools`): its `pai doctor` reports each as a PROBLEM and exits 1, so delete
those lines first. It also does not know the `pause` key of `ROUND.json`: a round that is paused is not paused for
1.0.0, and its `launch` does not refuse it. Run `pai round resume --write` before you go back.

### Changed

- The first line of a worker prompt no longer prints the path of a local or mirror origin: it shows the folder name and
  `git remote get-url origin`. A prompt that uses `{{REPO_URL}}` as an address to clone from needs
  `--set REPO_URL=...`. <!-- 775cc06 -->
- `pai round integrate --test` warns when a folder named in `review.integrate_copy_dirs` resolves to a place outside the
  repository, and refuses a destination that a patch itself turned into a link. <!-- 6927628 5b119ab -->

### Fixed

- `pai round integrate --with-reviews` now gives the "read it first" line for a `REVIEW.md` that counts the other way
  round (`1 blocker, 0 major`); the 0 of the next count was taken for "no blockers".
- `pai round pause` / `resume` and the budget pause list a headless lane that ended cleanly with `DONE` as "accept"
  (`pai round collect --accept --lane X`), not as "restart" with a launch command; its row in the pause summary is
  "finished". A lane that never started in a headless round still gets the interactive launch command (not changed).
- The `USED UP ... continue with:` command and the `wait` lines that `pai round launch --headless` prints quote the
  round path (the real vault folder is `Agent Inbox`, with a space).
- `pai round brief` and `report` no longer say a headless lane has no `DONE` when it has and only a later run failed.
- `pai init` and `pai doctor` quote paths with spaces in the commands they print (`rm -rf`, `nano`); a control
  character in a path is refused with a message instead of a traceback.
- `pai handoff new --preview` now shows the same draft the write makes (round, lane, checkpoint, SHAs, queue items,
  sources) and refuses what the write refuses.
- `pai round close --write` on an already closed round writes nothing.
- `pai round launch --write` exits 1 with NOT RUNNING when claude is not running after the start.
- `pai init` with a home folder whose path has a space makes its local origin as a `file://` URL; before, every run
  ended with a PROBLEM.
- `pai doctor` no longer reports `[headless] quiet_after_s` as an unknown field.
- A remote URL's user name, password or token is removed also when it contains characters such as `@`. <!-- e20f268 -->
- `pai round pause --now` no longer ends an idle session whose lane has an item in progress in its queue; a lane that was
  sent a message after its newest checkpoint was sealed is sent the stop request too; of two overlapping
  `pai round launch` commands for one lane, the second starts nothing. <!-- 6782866 9525f45 b89a22b -->
- A paused round shows as paused in `pai round status`, the vault notes and `pai round web`; the summary at resume says
  which lanes are finished and which have work left; `l2`, `prompt render`, `new` and `close` keep the pause record
  when they rewrite ROUND.json. <!-- 70f50b7 14d893d 4996e30 -->
- `pai round status` shows notes on the whole round, and the rules page shows withdrawn review notes as withdrawn.
  <!-- 705720a b5e7b79 -->
- A new task record (`pai-swarm`) is now complete from the moment it appears; it was created empty and written
  afterwards, so a command reading it in between could fail on it. <!-- 32890a6 -->
- `pai next` (`rc next`) no longer takes a handed-off note from the queue, also not by name with `--task`, and no
  longer rolls a handed-off lane over to a new task. The headless runner `pai-swarm run` no longer dispatches a
  handed-off note either. The refusal of `pai run` for a handed-off note now names the note, not the continuation
  marker, in the `pai run --continue` command it suggests. <!-- 0b1427e d11e2a3 -->
- `pai cleanup --stop-running` could report `NOT STOPPED: still the pane runs pid 0, not the recorded worker pid N`
  and keep the window and the lock, when tmux briefly reported no pid for a pane after SIGTERM. Now, when the worker
  has exited, is a zombie, or is already inside exit (Linux: `PF_EXITING` set in `/proc/<pid>/stat`), cleanup waits for
  tmux to mark the pane dead. A worker that is still running is refused as before. Without `/proc` only the "process
  is gone" case is recognised. The race is not fully closed: on a real tmux the pane was seen in that state four times
  in 200 seconds during review. <!-- b273caa a674125 -->
- `pai next` (and `rc up`): a handed-off note whose continuation was already used by `pai run --continue` and that was
  then put back to `status: todo` by hand is no longer sent back to `pai run --continue`, which refuses it. The message
  says the note was already continued in that run, and that both `handed_off_from` and the `## Continuation from`
  section (down to its `<!-- pai-continuation` line) have to be removed from the note to queue it again.
  <!-- 745a3a4 -->
- A task record of `pai-swarm` that does not parse is read again only while the file is younger than 2 seconds; an old
  broken record is skipped at once instead of making every listing wait about 0.8 s at that file. <!-- 4bb29c5 -->
- `pai round status` said nothing when the round's review notes folder could not be read (for example no read
  permission), so a round with notes looked like one without. It now prints a line, and `--json` has
  `review_notes_error`. <!-- 17c4c99 -->
- `pai round launch --headless`: if the lane's work folder was moved while claude ran, the run ended with a
  `FileNotFoundError`, its cost was not recorded in ROUND.json and its result was lost. The result is now read from the
  open output file, the folder is made again for `usage.jsonl`, and a log that cannot be written no longer stops the
  summary from being recorded. <!-- ed0ddbc -->
- `pai round pause --now` told you to ask an idle lane that never sealed to seal, although a message to it is refused
  while the round is paused. The line now says so and names the ways out: resume, ask it to seal, pause `--now` again,
  or stop the session yourself. <!-- a032beb -->
- `docs/frontmatter.schema.json` and the schema in `pai/vault.py` list the `paused` and `paused_at` keys of lane and
  round notes, and the `headless_*` keys of lane notes. <!-- d824ff7 -->
- `tools/full_checks.py` removes the short folder it makes under `/tmp` for a long working path when the run ends.
  <!-- 5af434c -->

### Tests and CI

- `tools/strict_unittest.py` and every step of `tools/verify.py` run behind an isolation guard: `HOME` and
  `PAI_SWARM_HOME` are empty temporary folders, and `claude`, `codex` and `gh` on `PATH` are sentinels. A test or step
  that leaves a file in either folder, or calls one of the three, now fails and is named. It does not see a program
  started by its full path, or a process that drops `HOME` or `PATH`. <!-- 787e947 c2c6d76 45a5265 -->
- The acceptance run (`tools/onboarding_acceptance.py`) works under a long `TMPDIR`: when `WORK/tmux.sock` would be
  too long for a Unix socket, its socket goes in a private folder under `/tmp`, removed at the end. <!-- 501c1d5 -->
- Tests that check clipped output keep their paths short under a long `TMPDIR`, and the dispatch tests pass ordinary
  tmux commands through a shell instead of starting Python for each. <!-- 009ea56 f3172ed -->
- `tools/strict_unittest.py` in serial mode names the module and class that own a leak made by a module or class
  fixture (`setUpModule`, `setUpClass`, `tearDownClass`, `tearDownModule`) or at import time, instead of reporting it
  as "between" two tests; an exception for the module before no longer excuses it, and a row that cannot be attributed
  is excused by neither side. <!-- 787bfd9 -->
- Two timing-dependent tests were made less sensitive to a busy machine, with the assertions unchanged: the fake
  claude's start record is awaited before it is read in `test_round_l2` (the same race was in two sibling tests), and
  the held lock in `test_round_pause_dispatch` is released one second after the pause has asked for it. Under load,
  reverting these two made the tests fail in 8 of 10 runs and the fixed ones passed 10 of 10 (review of the lane).
  <!-- b020999 d4848c6 -->
- The lane hold in `test_dispatch`'s concurrent resume test is widened from 4 to 10 seconds. This is a wider window
  only: the original failure could not be reproduced, and reverting the change also passed 10 of 10 runs under load,
  so it is not shown to fix anything. <!-- 723bd6f -->
- New tests pin behaviour that no test held before: the ancestor filter, no lazy fetch, the shallow / `updateRefs` /
  operation-in-progress warnings, the replay and candidate caps and the "NOT PREDICTED" ending of
  `swarm/squash_base.py` (each guard was removed and a test turned red) <!-- 525eb25 -->; which commit numbers
  `publish_check.py --release-notes` skips (a number against a letter, digit or `_`) <!-- 8c04cb6 -->; that
  `tools/onboarding_acceptance.py` takes its tmux socket from `socket_path()` <!-- 9483609 -->; that overlaps made only
  by wildcards are not reported by the lane warning <!-- 19e2168 -->; and that a `tools/full_checks.py` step that
  exits leaves no process of its group running <!-- 899069b -->.
- The `SocketPath` docstring of the onboarding tests now says which checks fail under a long `TMPDIR` (on a rebuilt
  base 27 of 32 passed; the five that failed need the tmux session). <!-- b00fcb0 -->

### Documentation

- `docs/ROUND.md` and the mastermind manual (both languages) describe pause and resume, the stop request and the
  dispatch lock; the review notes manual says when a lane can read notes by itself; `docs/LANES.md` and
  `docs/LANES.zh-CN.md` describe the overlap warning and that overlaps made only by wildcards are not reported;
  `REFERENCE.md` describes `tools/full_checks.py`; ROUND (both languages) says that a folder of
  `review.integrate_copy_dirs` that resolves outside the repository is copied all the same, with a warning.
  <!-- c6850e3 d5bfe02 79db26a 872f3f5 201d3c2 8a1f6e5 19e2168 dfbfd3f 4f33815 -->

### Known limitations

- The private `XDG_CONFIG_HOME` was tried with a real Claude (Code 2.1.332) on one Linux machine only: sign-in, Git
  and file edits worked, and `go` and `npm` started. The tests use a stand-in.
- The deny rules for the writing forms of `git apply --check` were checked with a pattern matcher that reads `*` as any
  text, not with a real Claude. The guard refuses the same forms by itself.
- Pause covers `pai round` on one machine only: `pai paste`, `pai run`, keys you type into tmux and your own timers are
  not held. Pausing on a usage threshold is not implemented.
- A lane that is idle when the pause is written is not asked to stop; if something of its own wakes it, it goes on as
  its prompt says (not tried with a real Claude). A message sent before a final checkpoint was sealed, and still
  queued at the seal, does not make that lane get the stop request.
- `--release-notes` cannot tell a commit that this clone does not hold from a typo: it lists such a word as a possible
  typo and does not count it as stale. A matching subject does not show that two commits have the same content. A
  number written directly against a letter, digit or `_` (`_abc1234_`, the `gabc1234` of `git describe`) is not seen.
- `pai run --continue NOTE` accepts a handoff of lane `a` only. A note handed off from another lane is held back by
  `pai run` and `pai next`, and the command their messages suggest refuses it. A handed-off note whose continuation
  was already used is also held back until you remove `handed_off_from` yourself.
- `swarm/squash_base.py` matches identical trees only: when main had moved before the squash merge, it usually finds
  no pair and offers no command.

### Also in 1.1.0: the 1.0.1 draft, never released on its own

Small additions and one fix after 1.0.0. There is nothing to migrate.

#### New

- `pai round status` flags each lane that has review notes no step has used yet, with their number and the
  `pai agents notes draft` command for this round's folder; `--json` gives the number as `notes_open`. <!-- c56948f -->
- When a lane has open review notes, `pai round next LANE` says on stderr how many and gives the same command. The notes
  are not added to the message, and nothing is blocked. <!-- adfafac -->

#### Fixed

- `pai round route --jev` wrote each request's usage to `~/.cache/pai-round-jev-usage.jsonl` as well as to the usage
  ledger, even when `PAI_SWARM_HOME` pointed elsewhere. At the default location `pai jev usage` then counted one
  request twice. It now writes the ledger only (kind `route`), plus `$PAI_ROUND_JEV_USAGE` when that is set. Lines
  already in the old file are left as they are and are still read at the default location, so earlier requests of this
  kind can still show twice. <!-- 1b001fc -->

#### Tests and CI

- The Debian userspace job installs git, so the tests under `tests/` that need git also run in one container, as the
  unprivileged user; the Ubuntu, Fedora and Alpine jobs still install python3 only and skip them. No userspace job runs
  the workbench tests (`swarm/tests`). <!-- c214ae5 -->
- `tools/verify.py` gives every step one flat log file name, so a step for a nested test folder no longer stops the
  run when its log is opened. <!-- 941396a -->
- Two workbench tests no longer write to the user's JEV usage ledger: they name their own ledger, and
  `tools/strict_unittest.py` gives every run a temporary `PAI_SWARM_HOME`. <!-- 22e32b2 -->

#### Documentation

- A held-out evaluation of the `pai round` acceptance checker, in English and Chinese, with its derived data and a
  script that recomputes its numbers from that data: `docs/benchmarks/acceptance-checker-holdout.md`. <!-- 994d7ee -->

#### Known limitations

- Review notes are still only shown: nothing attaches them to a message by itself, and an open note blocks nothing.

## 1.0.0 (released 2026-12-03; tag v1.0.0 at ee2c250)

1.0.0 sets a project up with one `pai init`, installs a manual that lets a mastermind session open and drive a round
itself, shows the owner what agents will read and what they propose to change, adds acceptance checks for checkpoints,
and keeps budget and release decisions for the owner. Configuration files, task notes, run state and rounds from 0.5.0
are meant to stay; read "Upgrading from 0.5.0".

### New

- **One-step `pai init`** (`docs/INIT.md`): from an empty folder, a clone or an existing checkout. It lists every file
  before writing, writes `AGENTS.md`, `CLAUDE.md`, `.env.example` and `.gitignore` where missing, the three
  configuration files, the vault folders (also `Agent Inbox/` in your own vault) and the mastermind manual in the main
  clone's untracked `CLAUDE.local.md`; it takes the project's own test entry point as the `test` review check.
  `--yes`, `--where`, `--api`, `--edit`.
- **Strict configuration** (`docs/CONFIG.md`): every field has a type, a rule and an error with its line;
  `pai doctor PROJECT` checks all three files; the files are found from `PAI_HOME` or the repository's `git config pai.*`.
- **The mastermind manual** (`docs/MASTERMIND.md`, version 10): cold start from `AGENTS.md` and one sentence; how often
  to ask the owner (`pai prompt ask`); reports of at most 10 lines; when not to open a round at all; test receipts and
  `pai round collect --accept` before a lane is reported ready; a time limit for a headless run put in the background.
- **Lane instructions (L2) from `LANES.toml`** (`docs/LANES.md`): `pai round l2`, checked by `status` and `launch`.
- **`pai round new` prepares each defined lane**: worktree, queue, rendered worker prompt (`pai round prompt render`),
  with unfilled placeholders and a rule stated two ways refused.
- **Running lanes**: a guard on launched lanes; `pai round launch --headless --max-budget-usd N`; `pai round answer`,
  `pai round stop`, `pai round inject --clear-draft`, `pai round report --short`.
- **Acceptance checks**: `pai round collect --accept` sorts a checkpoint's problems into "reject" and "owner reads this",
  `pai round receipt` records the test runs, `pai round prplan` refuses what it cannot read, and the seal check also
  compares `handoff_sha256`. See "Known limitations" for how well they work.
- **Rules**: `pai agents` (propose, approve, reject, revert changes to instruction files by sha256), `pai rules show`,
  a `/rules` page in `pai worktree web`; `pai agents plan` splits a large `AGENTS.md` into layers (suggestions only).
- **Developer notes** on sealed handoffs, from the review page or `pai agents notes add|list|draft|done`.
- **Manuals**: Chinese twins of the new manuals, `docs/COLD-START.md` with `tools/cold_start_kit.py`.

### Changed behaviour

1. **`pai init` is now the one-step setup.** A bare `pai init` (and `--name`, `--default-agent`, `--check` without
   `--no-input`) asks the one-step questions and writes repository files and the manual. Invocations with `--no-input`,
   `--update`, `--tasks`, `--worktree-root`, `--workers`, `--remote` or `--jev ask|skip` still run the workbench's own
   init. Without a terminal and without `--yes` it stops. `--project` is refused with the command to type.
2. **`pai decide answer`**: in an agent session only `--by mastermind --quote "..."` is accepted, and budget, paid use
   and the manual's section 6 decisions are refused for a mastermind altogether; the owner ticks them or answers at a
   terminal.
3. **`pai round integrate` applies no proposal patch** unless `--proposals all`. A file a lane declares
   `scope.append_only`, to which both sides only added lines, is merged keeping both and named in the report.
4. **Launched Claude lanes run under a guard** (git and gh writes and writes outside the lane refused) and get
   `--add-dir` for their handoff and work folders; `--no-guard` turns it off once.
5. **`pai handoff seal`** also seals the lane's `proposals/AGENTS-*.md`; `seal` and `round collect` warn about drafts
   left unsealed in the handoff folder (`--strict` refuses).
6. **`pai trust`** without a terminal opens no window and prints the commands to run.
7. **`pai logs`** shows the last answer from a Claude lane's own transcript (`--screen` for the scrollback).
8. **Completion without GitHub**: `pai next LANE --confirm-merged`; origins that are not GitHub are accepted.
9. **Obsidian templates** are installed to `<vault>/PAI/templates/`, no longer `99 Templates/PAI/`.
10. **A small round gets a hint**: `pai round new` says when one lane with at most 5 items could be done without a round.

### Fixes

- `pai init` without git says "git is not installed"; its earlier check could never fire.
- `pai init` says a vault path that is a file is not a folder.
- Values in `.git/config` are read as git writes them (a Windows path came back with doubled backslashes), and git's
  `C:/x` paths are normalised.
- In a checkout without `pai.local.toml`, the core file is looked up where one-step init writes it
  (`~/.config/pai/config.toml`) on every platform. An installed package keeps its Windows place.
- After `pai round new`, the open round is found again from the vault named in `round.toml`.
- The cold-start kit no longer counts the `round.toml` that `pai init` wrote.

### Upgrading from 0.5.0

1. Install the new version the same way as before.
2. Scripts that call `pai init`: see change 1. `pai init --update ...` is unchanged.
3. Prompts in your vault: `pai prompt diff --dest DIR`, then `pai prompt init --dest DIR --write` (manual 10,
   worker-base 5, intake 4, checkpoint 7, decision-sheet 3, and the new `lane-l2`). A vault that keeps the old
   `worker-base` keeps its old wording, including its git rule.
4. The installed manual is a copy: run `pai init` again in the main clone (or see `docs/MASTERMIND.md`) to update it;
   `pai doctor PROJECT` reports a stale one.
5. Obsidian: point the Templates plugin at `PAI/templates/`. Nothing in `99 Templates/PAI/` is moved or deleted.
6. A configuration field that 0.5.0 ignored may now stop a command: run `pai doctor PROJECT`.

### Known limitations, and what has not been tried with a real agent

- **Headless lanes may be unable to do their work.** In one real run (2026-12-01, `acceptEdits`, no allow rules) a
  headless lane was refused its test commands, `pai queue` and `pai handoff seal`, and finished no item. Give the lane
  permission rules in your own Claude settings before relying on `--headless`.
- `--max-budget-usd` is not a hard cap: in two small trials Claude Code stopped only after the call that crossed it.
- A headless run put in Claude Code's background without a timeout is ended after 10 minutes, cost recorded as unknown.
- **The cold start (one sentence, nothing else) has not passed:** run on 2026-11-30 and again on 2026-12-01, both on
  earlier states than this one; the second ended without a code change, because of the permissions above.
- **Not tried with a real Claude Code:** `pai round answer --trust` and `inject --clear-draft` against the real
  screens; manual versions 8 to 10; the permission allow list in `docs/COLD-START.md`. The lane guard was seen refusing
  a `git commit` once; that is the only real check of it.
- **The acceptance checks are uneven.** They were measured on independent held-out samples that were generated, with
  simulated receipts, by the same model family that wrote the checks. They catch weakened tests 20 of 24 (the previous
  version 2 of 24) and newly written tests that were weakened 10 of 12, but stay weak on three kinds of defect:
  swallowed exit codes 7 of 12, tests not run 6 of 12, count mismatches 4 of 12. They do not rerun tests, and nearly
  every checkpoint also has lines the owner has to read.
- **Two later versions of the checks were measured and left out.** Neither met all the targets written down before it
  was measured on fresh samples. One missed three, among them tests not run (9 of 12 against a target of 10) and false
  alarms on harmless test changes; the other, on a third independent set, missed two, tests not run (8 of 12) and one
  more. 1.0.0 ships the version described above.
- The guard sees tool calls, not what a script does inside. Killing `pai` with SIGKILL leaves a headless child running.
- Owner-only decisions are recognised by keywords and the `类别` field; it stops an agent that follows instructions,
  not a program set on getting around it.
- The prompt conflict check knows a few rules and their wording; another wording passes.
- `integrate` takes a lane's `cumulative.patch` as it is: a file left out of it is left out of the rehearsal.
- Developer notes (`docs/REVIEW-NOTES.md`) are minimal: a note targets a sealed handoff, nothing sends it by itself, and an
  open note blocks nothing.
- Codex lanes' `AGENTS.override.md` is written but not verified by a real Codex run.
- Benchmarks on small synthetic tasks (Sonnet, one evening, an earlier commit) found rounds and the full manual cost
  several times more than one session, with no measurable gain in results; large tasks were not measured.
- Native Windows runs the context and handoff commands only; the workbench needs tmux (WSL).

### Tested, and not yet

- **CI**: all 12 jobs passed on `14dc212`, the same code as this release apart from the version number, the install
  lines and these notes: Linux, macOS and Windows on Python 3.11 and 3.13 (unit tests, `doc_check`, both release
  archives built twice and compared, the downloaded-bundle smoke, the Windows launchers from cmd and PowerShell,
  `uv tool install`), the workbench suite under tmux on Python 3.11 and 3.13, and four containers (Debian, Ubuntu,
  Fedora, Alpine) where git is not installed.
- **Linux** (real run, Arch, Python 3.14.9) on `7ef4611`, which differs from `14dc212` in one test: `tools/verify.py`
  9 passed, 0 failed, 5 skipped (uv, zsh, fish, PowerShell and setuptools are not installed there); 118 command examples;
  the strict runners CI uses (`tests` 531, `swarm/tests` 1056); the headless smoke with a fake agent; the worktree
  rehearsal against a local remote; `doc_check`.
- **Not yet (owner):** a cold start that passes with a real agent; the quickstart walked by a person with uv; zsh, fish
  and PowerShell PATH advice; macOS by hand; real agents (`docs/1.0/REAL-AGENT-SMOKE.md`).

## 0.5.0 (released 2026-11-23; tag v0.5.0 at 82dbbb3)

Rounds of parallel lanes run from files, with handoffs and decisions you approve in Markdown or Obsidian.
Configuration files, task notes and run state from 0.4.x stay; read "Upgrading from 0.4.x" below.
Chinese: [docs/0.5.0/RELEASE-NOTES-DRAFT.zh-CN.md](https://github.com/WorldVanquisher/personal-ai-workbench/blob/v0.5.0/docs/0.5.0/RELEASE-NOTES-DRAFT.zh-CN.md).

### In one sentence

0.5.0 runs a whole round of parallel agent lanes from files: it opens the round, tells you which
lane waits for you, hands work and decisions back and forth through Markdown notes you can read in
any editor or in Obsidian, and collects the result for one PR that you merge.

### New

#### Rounds: `pai round`

One command family for a round of parallel Claude Code lanes. The round lives in `ROUND.json`,
`BOARD.md` and a coordinator log, all Markdown or JSON in the vault's `Agent Inbox/`.

- `pai round new PROJECT ROUND --lane L --prompt FILE --write` finds your main clone of the
  project, reads the base from its remote, makes one worktree per lane and fills each lane's
  prompt. Without `--write` it is a preview.
- `pai round status` shows one line per lane: session, window, state (running, idle, waiting on a
  dialog, a draft typed but not sent, queued, exited), worktree, last checkpoint, queue totals.
- `pai round launch LANE --paste-prompt --write` starts a lane and pastes its prompt only when that
  is safe; `pai round next` and `pai round inject` send a resume or a message the same way. Every
  send is recorded.
- `pai round collect` and `pai round integrate` gather the lanes' handoffs and rehearse the merge
  on a scratch copy.
- `pai decide answer` answers a decision sheet, approving exactly the text you read.

Full reference: [ROUND.md](https://github.com/WorldVanquisher/personal-ai-workbench/blob/v0.5.0/docs/ROUND.md). A complete two-lane example with its transcript:
[examples/two-lane-round/](https://github.com/WorldVanquisher/personal-ai-workbench/blob/v0.5.0/examples/two-lane-round/README.md).

#### The prompt library: `pai prompt`

The prompts that start and steer workers are versioned files with declared placeholders
(`pai-prompts/2`; files in the older `/1` format are still read). `pai prompt list` shows them,
`pai prompt lint` checks them, and `pai prompt init --dest DIR --write` installs them into your
vault; `pai prompt diff --dest DIR` shows what an upgrade would change. Only text inside the
managed markers is ever rewritten. The library is written in Chinese (owner decision PRM-D1). See
[PROMPTS.md](https://github.com/WorldVanquisher/personal-ai-workbench/blob/v0.5.0/docs/PROMPTS.md).

#### Handoff v2

One handoff format, `pai-handoff/2`, with a State table, per-item rows and totals checked against
the queue. `pai handoff seal PROJECT FILE` checks a handoff, prints the sha256 of its body and files
it in the round's inbox. You approve exactly that version with
`pai handoff approve PROJECT DIR --expect-sha SHA`, or from Obsidian with `--from-vault`; a body
edited after sealing is marked stale and cannot be approved. See [HANDOFF-V2.md](https://github.com/WorldVanquisher/personal-ai-workbench/blob/v0.5.0/docs/HANDOFF-V2.md).

#### Vault notes, with Obsidian as an optional console

PAI writes the round's state as plain Markdown notes with front matter: a home page, one note per
lane and one per decision. Generated notes carry managed markers; PAI never rewrites a note you
wrote or edited. `pai vault lint` checks the notes, `pai vault wait FILE --sha SHA --timeout 120`
waits until a synced copy has arrived. Obsidian is optional: every note reads the same in any
editor. See [OBSIDIAN.md](docs/OBSIDIAN.md) and [FRONTMATTER.md](https://github.com/WorldVanquisher/personal-ai-workbench/blob/v0.5.0/docs/FRONTMATTER.md).

#### Lane instructions in `CLAUDE.local.md` (layer L2)

`pai worktree init PATH --target claude-local --write` writes a lane's own instructions into a
git-ignored `CLAUDE.local.md` in its worktree, so the worktree stays clean. A real Claude Code
session reads it (mastermind real run, Claude Code 2.1.330: 10 of 10 checks). `pai context
--worktree PATH` shows what a lane will read. Why the layers matter:
[AGENTS-LAYERS.md](docs/AGENTS-LAYERS.md).

#### The JEV ledger

When JEV is enabled, every request is logged with its token counts. `pai jev usage` sums them for
a time range (`--since`, `--until`), split by kind of request. JEV stays optional and advisory: it
never overrides a check.

#### Also new since 0.4.0

Continuing a lane in a fresh session (`pai recover --continue LANE`), transfer packets between
machines, numbered work queues (`pai queue`), a guard that refuses shell writes outside a task's
paths, and CI that runs the workbench suite and the documentation check. Details:
[CHANGELOG-CANDIDATE.md](https://github.com/WorldVanquisher/personal-ai-workbench/blob/v0.5.0/docs/0.5.0/CHANGELOG-CANDIDATE.md).

### Upgrading from 0.4.x

1. **Install** the same way as before with the new version: `uv tool install` of tag `v0.5.0`, or
   the new archive with `bin/pai install`. Configuration, task notes and run state stay.
   Rollback: install 0.4.x the same way ([REFRESH.md](docs/REFRESH.md#a-upgrade-pai)).
2. **Scripts that read `pai status --json`**: it is now an object (`pai_status_v1`); the lane rows
   are under `lanes`. Replace `.[0]` with `.lanes[0]`. See [MIGRATION.md](https://github.com/WorldVanquisher/personal-ai-workbench/blob/v0.5.0/docs/1.0/MIGRATION.md).
3. **`pai doctor` exit code**: 1 now means only an essential gap (`gh` missing is no longer one).
   Before `pai init` has chosen an agent, a missing claude or codex is listed under
   `FOR YOUR FIRST RUN` and is not a gap either; once chosen, that agent is essential. In
   `pai doctor --json` those rows carry `need: later`.
4. **Headless workers now default to `acceptEdits`** (owner decision D-R6-1 = A): a headless worker
   (`swarm/pai_swarm.py run`) can write the files its task asks for, and the guard still refuses
   shell writes outside the task's `paths:`. `manual` stays available with
   `--permission-mode manual`, for a session with a person present; headless, it blocks even the
   task's own writes ([PERMISSION-MODES.md](https://github.com/WorldVanquisher/personal-ai-workbench/blob/v0.5.0/docs/0.5.0/PERMISSION-MODES.md)).
5. **If your repository has both `CLAUDE.md` and `AGENTS.md`**: Claude Code reads only `CLAUDE.md`.
   Put the line `@AGENTS.md` into `CLAUDE.md` so both agents read the same rules
   ([AGENTS-LAYERS.md](docs/AGENTS-LAYERS.md#l0-the-constitution)).
6. **Prompts in your vault**: run `pai prompt diff --dest DIR` first, then `pai prompt init --dest DIR --write`.
   Your own edits outside the managed markers stay.
7. **tmux below 3.8** (Ubuntu and WSL ship 3.6): `pai round` pastes only into a pane running
   Claude Code or Codex ([FIRST-USE.md § 1](docs/FIRST-USE.md#1-what-you-need)).

### Tested, and not yet

- **Tested on the merged candidate:** `tools/verify.py` 9 passed, 0 failed, 5 skipped (the skipped
  steps need uv, zsh, fish, PowerShell or an offline setuptools), on WSL Ubuntu with tmux 3.6
  (reported-by-mastermind) and on Arch Linux with tmux 3.8 (real run). The round tests that had
  failed on tmux 3.6 pass there now. The package step (wheel, upgrade from 0.4.0, interrupted
  install, uninstall) passed 36 of 36 on Arch Linux, offline; the core tests (`tests/`) passed on
  Python 3.11, the oldest version supported (core lane, before its last wording fixes).
- **Real runs** (reported-by-mastermind, WSL): a headless Claude Code smoke with the default
  `acceptEdits`, 7 of 7, with the write outside the task's paths refused; the `CLAUDE.local.md`
  loading check, 10 of 10; `pai jev check`. Prompt experiment E3 (haiku, n = 16 runs per opening;
  score = mean of the first-reply contract checks and four task checks): the opening with a filled
  example scored 0.994 (sd 0.023), the one without 0.955 (sd 0.081). That holds for these 16 runs
  each; it is not a measured improvement.
- **A new user's walk:** a session with no background installed the 0.5.0 candidate archive in an
  empty home folder and followed the Chinese FIRST-USE through section 5 (reported-by-mastermind);
  its 19 findings were fixed in the manuals, `pai doctor` and `pai --help`, and the same walk from
  the fixed archive, with no agent installed, matched the pages (real run).
- **Not yet (owner):** CI green on the release commit; the package step on WSL; the workbench on
  macOS; a real Codex lane; a whole round driven by `pai round` against real agents.

Platform detail: [FIRST-USE-PLATFORMS.md](docs/FIRST-USE-PLATFORMS.md).

## 0.4.0 (released 2026-11-18; tag v0.4.0 at b02acec)

pai in your browser, and long prompts that arrive whole. Configuration files, task notes and
every 0.3.0 command are unchanged.

### Install

- **uv:** `uv tool install git+https://github.com/WorldVanquisher/personal-ai-workbench@v0.4.0`
  (tag `v0.4.0`, pushed 2026-11-18). The package now also carries the
  browser pages (`pai/_workbench/mdserver`).
- **Archives:** `pai-workbench-0.4.0.tar.gz` / `.zip` with their `.sha256`; 55 files, now with
  `QUICKSTART.md`, `QUICKSTART.zh-CN.md`, the editor and the console.

### New (experimental)

- **`pai web`**: one run in your browser on 127.0.0.1, behind a sign-in link that works once.
  Each lane's screen live with its colours (select to copy); live typing into a lane (keys,
  Ctrl/Alt combinations, arrows, input methods); clipboard pastes and a message box sent as one
  piece; a shell in each lane's worktree (tmux session `<run session>-shell`); the task folder
  and lane worktrees in the Markdown editor. The browser names a lane, never a tmux pane.
- **`pai paste LANE [FILE|-]`**: a long or multi-line message into a lane's agent through a
  tmux buffer and a bracketed paste (no file on disk, no shell); Enter only with `--enter`.
  Shared with `pai web`: refused while the agent's folder-trust prompt shows; control
  characters removed (no early end of the paste); a final newline is never Enter; several
  lines only to a program that tmux says asked for bracketed paste, otherwise only after
  `--allow-unbracketed` or a confirmation (tmux 3.8 can tell, 3.5a cannot); 1 MB at most.
- **`pai edit FILE.md`** (from PAI-009): one Markdown file in a browser editor with a live
  preview and confirmed saves that never overwrite a newer file. Runs on native Windows too.
- **`QUICKSTART.md` / `QUICKSTART.zh-CN.md`**: install, doctor, first task, `pai web`,
  `pai edit`, upgrade and uninstall, in English and Chinese.

### Changed

- The editor's server takes its port exclusively on Windows (no `SO_REUSEADDR`), saves report
  a write error instead of dropping the connection, and accepts a file at a drive or
  file-system root.
- `pai server` / `pai setup --experimental server` (the long-running Markdown server) stay
  checkout-only: an archive or uv install says so and changes nothing, although the editor
  module now ships for `pai edit` and `pai web`.

### Tested environments

- **CI: not run yet for 0.4.0.** It runs when the branch is pushed: the unit tests, both
  archives with a `pai edit` session in the bundle smoke (Ctrl-Break on Windows), and the
  uv-installed `pai` with a full `pai edit` session (`pai.exe` on Windows), on Ubuntu, macOS
  and Windows with Python 3.11 and 3.13, plus Debian, Ubuntu, Fedora and Alpine containers.
  Until it has passed, macOS and native Windows are unverified for this release.
- **Linux host (Arch, Python 3.14, tmux 3.8), fake agents, isolated tmux:** core suite 108 OK
  (7 skipped: 6 Windows-only, 1 needs an installed `pai`); workbench suite 166 OK (13 new:
  paste byte for byte against a recording terminal program, `pai web` and `pai paste` end to
  end, `pai edit`); headless run tests 23/23; bundle smoke 57/57 on both archives;
  new-user acceptance from the archive 32/32 in a folder with spaces and non-ASCII characters
  (now including `pai paste`, `pai web` and `pai edit` from the installed copy); the
  QUICKSTART walkthrough 17 steps, none stuck; CI's uv step run by hand (wheel, `uv tool
  install`, RECORD check of 50 files, a `pai edit` session through the installed `pai`).
- **Clean Debian 13 container** (Python 3.13.5, tmux 3.5a, uv 0.13.9, unprivileged user):
  the paste, console and editor tests 21/21 on a tmux that cannot report bracketed paste;
  the core suite; `uv tool install` of a local stand-in for the `v0.4.0` tag through a first
  delivered task and the browser tools, 25/25; the QUICKSTART walkthrough, none stuck.
- **Real browser** (headless Chromium 156 in a Debian 12 container, Python 3.11, tmux 3.3a):
  `pai edit` 17/17 and `pai web` 26/26: one-time link; live typing, an input-method commit and
  Ctrl-C reach the pane; a clipboard paste is held until Enter; several lines ask first when
  tmux cannot tell; a trust prompt refuses Paste and is never answered; a lane shell with
  colours; the task note opens in the editor; 390 px phone width at zoom 1 without
  horizontal scrolling; no script errors.
- **Not tested:** real Claude Code or Codex with `pai paste` / `pai web`; a desktop browser on
  macOS or Windows; native Windows and macOS (CI pending); WSL by hand.

## 0.3.0 (prerelease)

The workbench (`pai run`, `status`, `task`, ...) now ships with the core, and pai installs in
one line with uv or from the archives. Configuration files and core commands are unchanged
from 0.2.0.

### Install

- **uv:** `uv tool install git+https://github.com/WorldVanquisher/personal-ai-workbench@v0.3.0`
  (new `pyproject.toml`; console script `pai`; the workbench inside the package as
  `pai/_workbench`). Upgrade with the same line and a newer tag; `uv tool uninstall
  pai-workbench` removes it and leaves configuration and task notes.
- **Archives:** `pai-workbench-0.3.0.tar.gz` / `.zip`, each with a `.sha256`. They now include
  the workbench runtime (`swarm/*.py`, `swarm/WORKBENCH.md`; not its tests, examples or the
  Markdown server). New `bin/pai install`: re-checks the extracted files against
  `SHA256SUMS`, copies them to `~/.local/share/pai-workbench/versions/0.3.0` and switches the
  `~/.local/bin/pai` launcher in one atomic step. It prints the PATH line instead of editing
  shell profiles. A failed upgrade leaves the previous version working.

### New

- **First run:** bare `pai` and `pai --help` show doctor → init → task new → run --dry-run → run.
  `pai init` explains that Enter keeps each default, suggests the only installed agent, offers
  a managed task folder and ends with the next commands. `pai task new` previews a task note
  (`--write` saves it, never overwriting; `--from FILE` imports one Markdown file).
  `pai task list` shows the queue.
- **`pai doctor`** also checks pai itself: the archive's `SHA256SUMS` or the package's RECORD,
  whether `pai` is on PATH (with the exact fix), and whether this is a configured checkout.
- **Native Windows** runs the core; workbench commands exit 2 and point to WSL.

### Fixed

- **Dispatch after folder trust** (PAI-008). Claude counts as ready when its own session record
  says idle, so it no longer stays `pending` after trust. Every lane must stay ready, with no
  trust prompt on screen, for 3 seconds before anything is typed, and Enter is never pressed
  when a trust prompt appeared after the paste. `delivered` now requires the task in the
  agent's own transcript (Claude session log, Codex rollout). Anything else is `unknown`, with
  recovery steps, and is never resent automatically. `pai status` reports process, trust,
  input, dispatch and Remote Control separately.
- POSIX PATH advice used the host's path separator when computed on Windows.

### Tested environments

- **CI** ([run 44233348494](https://github.com/WorldVanquisher/personal-ai-workbench/actions/runs/44233348494),
  commit `076bf57`; the release commit adds only documentation): all 10 jobs passed on Ubuntu,
  macOS and Windows (Python 3.11 and 3.13) and in Debian, Ubuntu, Fedora and Alpine containers.
  The jobs ran the unit tests, both archive builds (byte-identical rebuild), the bundle smoke
  with `pai install`, and a wheel installed with `uv tool install` (version, doctor's RECORD
  check, first screen, workbench loading; on Windows the WSL messages).
- **Linux (Arch host, Python 3.14), fake agents and an isolated tmux server:** the core suite,
  the workbench suite (153 tests, 17 of them new for dispatch) and the headless run tests
  (23/23). The new-user acceptance (`tools/onboarding_acceptance.py`) ran from the built
  archive and from `uv tool install` of the release tag in a clean Debian 13 container, up to a
  first task delivered to a fake agent.
- **Not tested:** real Claude Code, Codex, GitHub or SSH; the workbench's run and dispatch path
  on macOS; `pai install` and the uv install run by hand on a Windows PC (CI only).

## 0.2.0

Portable release for **Windows, macOS and Linux**, now under the **MIT
License**. Same commands and configuration format as 0.1.0: doctor → init →
context → handoff new → handoff list.

### New

- **Windows support.** `bin/pai.cmd` runs from PowerShell and cmd.exe. It
  finds Python through the py launcher (`py -3`), then `python.exe`, then
  `python3.exe`, searching PATH only, never the current folder. `PAI_PYTHON`
  selects an interpreter explicitly.
- **ZIP archive** for Windows beside the tar.gz for Linux and macOS. Both are
  built from one allowlist, hold byte-identical files (including `MANIFEST.json`
  and `SHA256SUMS`), and each has a `.sha256` sidecar.
- **`bin/pai.py`**, a script entry point for any platform
  (`python3 bin/pai.py …`, `py -3 bin\pai.py …`). It passes arguments exactly,
  without cmd.exe in between.
- **`LICENSE`** (MIT, copyright Sirui Liu), named in `MANIFEST.json`.

### Changed

- **Launchers never import code from the working directory.** 0.1.0's
  `bin/pai` ran `python3 -m pai`, which put the current folder first on the
  import path: running it from a folder containing another `pai/` package ran
  that package. Both launchers now run `bin/pai.py`, which pins the bundle.
- `bin/pai` follows symlinks to itself (for example from `~/.local/bin`), falls
  back from `python3` to `python`, and reports a missing interpreter or a wrong
  `PAI_PYTHON` with an actionable message.
- **Path containment** compares path components (case-insensitively on
  Windows) instead of string prefixes; paths on different drives are never
  inside each other.
- **Windows paths:** `--repo` and `--vault` need a drive or UNC share (a
  rooted `\folder` is refused), and registered relative paths reject drive
  forms (`C:notes`) and alternate data streams (`note.md:stream`).
- **Handoff discovery on Windows** uses path-based checks: symlinks, junctions
  and other reparse points are refused at each Inbox component, task folder and
  file, and a file or folder swapped between check and open (device and file id)
  is refused. Linux and macOS keep the descriptor-relative no-follow reads.
  Limits, ordering, labels and diagnostics are unchanged.
- **CRLF:** notes and handoffs saved with Windows line endings keep their front
  matter and headings. Configurations and handoffs are written with LF on every
  system, so synchronized files are identical across devices.
- **Permissions are described honestly:** POSIX mode 0600 on Linux and macOS;
  on Windows `init` says the file inherits its folder's ACLs.
- On Windows, piped or redirected output is UTF-8.
- `doctor` shows the interpreter path and platform.
- Release builds refuse to overwrite any existing artifact and check line
  endings (`.cmd` CRLF, all else LF).

### Upgrading from 0.1.0

Extract 0.2.0 into a new folder; keep your configuration where `PAI_CONFIG`
points (or move the old bundle's `pai.local.toml` there once); run `doctor`.
The 0.1.0 archive and its checksum are unchanged. See `INSTALL.md`.

### Tested environments

The evidence below distinguishes local Linux checks from the passing PR CI
run. It does not establish universal distribution, architecture or filesystem
compatibility.

- **Run locally (Linux):** the full suite, both builds and the bundle smoke on
  an Arch Linux host (Python 3.14), and in a Debian 13 container with Python
  3.11 (`/bin/sh` is dash), offline and unprivileged.
- **Verified PR CI:** PR #6 passed all **10 jobs** in
  [run 39325458683](https://github.com/WorldVanquisher/personal-ai-workbench/actions/runs/39325458683),
  testing PR head `b8a9b0f33ced4639ba5d64044bd8419dc1e2f923`.
  Passing environments were Windows, macOS and Ubuntu runners with Python
  **3.11 and 3.13**, plus Debian, Ubuntu 24.04, Fedora and Alpine userspaces.
  The workflow checks unit/synthetic tests, release builds, reproducibility
  and extracted-bundle smoke. Windows also exercises cmd.exe, PowerShell and
  explicit Python 3.10 refusal.
- **Post-merge status:** PR #6 merged as
  `49c2e71e884d82d81e5bd465dde6429b8400cc0b`. The
  [post-merge main run 39325609161](https://github.com/WorldVanquisher/personal-ai-workbench/actions/runs/39325609161)
  was still running when this evidence was supplied; a successful result is
  not established here. The passing PR run does not establish that 0.2.0 has
  been tagged or published.
- **Not verified:** installation on the user's actual Windows and Mac
  devices; ARM Linux, network shares, FAT/exFAT, and distributions and
  filesystems beyond those covered by the evidence above.

## 0.1.0

First portable release of the personal AI workflow tool. Download one archive,
extract it anywhere on Linux or macOS, point it at your project and notes, and
use it to prepare agent sessions and record their results.

### What it does

| Command | Purpose |
| --- | --- |
| `pai init` | Creates the local configuration from paths you give it. It previews by default, writes only with `--write`, and never overwrites |
| `pai doctor [PROJECT] [--agents]` | Read-only checks: Python version, bundle integrity (`SHA256SUMS`), configuration, project folders and sources; with `--agents`, which agent programs are on PATH (looked up, never started) |
| `pai check PROJECT` | Lists each registered source and its status |
| `pai context PROJECT --task "…"` | Task context in Markdown, within a size budget. Human decisions and limitations come first, proposals are kept separate and unapproved, and anything missing or omitted is named |
| `pai handoff new PROJECT --task-id ID …` | A new draft handoff in the vault inbox: never overwrites; implementation, validation, commit, merge and deployment are separate fields that stay UNKNOWN unless you state them |

### Installation and migration

See `INSTALL.md`:
- verify the checksum;
- extract into any directory, including one whose path has spaces;
- run `bin/pai init`, then `bin/pai doctor`.

**Updates** go into a new directory; keep your configuration with
`PAI_CONFIG`. **Another machine** needs its own `pai init` with its own paths.

### Contents

The tool, an example configuration, the handoff template, `SESSION_START.md`,
`INSTALL.md`, a `bin/pai` launcher, `MANIFEST.json` and `SHA256SUMS`.

### Safety and limits

- **No network, no model, no commands:** pai makes no network or model calls
  and runs no other programs. It reads only the files you register, refuses
  symlinks that leave a registered folder, and never reads dotfiles or files
  named like secrets.
- **Not authority:** context output is not authorization; it never approves a
  proposal or marks work complete.
- **External prerequisites:** agents and their logins, Syncthing, the vault
  and the repositories are not bundled. pai does not install, configure,
  launch or authenticate them.
- **Context selection is plain word matching** (no AI ranking). Important
  material may sit outside the budget; it is then listed as omitted.
- **Tests and platforms:**
  - Linux: tested locally.
  - macOS: covered only by the CI configuration. **No real-Mac run has been
    performed** for this release unless a CI run or a person on a Mac
    confirms it.
  - Windows: not supported.

### Verifying a download

```sh
sha256sum -c pai-workbench-0.1.0.tar.gz.sha256    # macOS: shasum -a 256 -c …
tar -xzf pai-workbench-0.1.0.tar.gz
pai-workbench-0.1.0/bin/pai doctor                 # bundle files are checked against SHA256SUMS
```
