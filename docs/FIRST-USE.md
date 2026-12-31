# First use: from nothing to a finished first round

English | [简体中文](FIRST-USE.zh-CN.md)


This page takes you from an empty machine to one finished round with one worker. Every step gives
the command, what you should see, and what to do if you see something else. New users with no
background walked sections 1 to 5 from the pai 0.5.0 archive in an empty home folder, on Linux
without Claude Code or Codex installed (2026-11-23). Sections 2a and 5 were then rewritten for the
one-step `pai init`, which now creates the repository, its local remote and every configuration
file itself (R7, 2026-11-24; checked by an automated test from an empty folder, not yet walked by a
person).

Words like *lane*, *worker*, *handoff* and *trusted root* are in the [glossary](GLOSSARY.md). Which
platforms this has really run on: [FIRST-USE-PLATFORMS.md](FIRST-USE-PLATFORMS.md).

> **Only a human does this.** pai prepares everything else, but it never does these five things
> for you, and a worker must not either:
>
> 1. **Answer folder-trust prompts.** When an agent asks whether to trust a folder, you read the
>    question and answer it (`pai trust`). See [step 6](#6-your-first-round-one-worker).
> 2. **Log in.** `claude` then `/login`, or `codex login`. pai only checks that you did.
> 3. **Merge.** pai can open a PR after its checks pass (`pai pr open`); merging it on GitHub is yours.
> 4. **Set the budget.** How many workers, which model, how much paid usage per round. pai shows
>    the cost it can see; it never raises a limit.
> 5. **Answer the decision sheet.** Questions with options and a recommendation; you tick one.

## 1. What you need

- Linux, WSL (Ubuntu), or macOS (the workbench on macOS has not been run yet; see the
  platform page). On native Windows, install pai inside WSL.
- Python 3.11 or newer, `git`, `tmux`. Check with:

  ```sh
  python3 --version && git --version && tmux -V
  ```

  Expected: three lines, such as `Python 3.12.3`, `git version 2.43.0`, `tmux 3.4`. You need Python
  3.11 or higher, any git 2.x and any tmux 3.x.

  **tmux below 3.8** (Ubuntu and WSL ship 3.6) works for everything on this page. Only `pai round`
  (section 9) notices: tmux before 3.8 cannot report whether the agent asked for bracketed paste,
  so `pai round launch`, `inject` and `next --send` paste only into a pane running Claude Code or
  Codex and refuse any other program ([`docs/ROUND.md`](https://github.com/WorldVanquisher/personal-ai-workbench/blob/v0.5.0/docs/ROUND.md) § tmux version and bracketed
  paste).

  If one is missing (`command not found`) or too old:

  - Ubuntu or WSL: `sudo apt-get install -y python3 git tmux`
  - Fedora: `sudo dnf install -y python3 git tmux`
  - Arch: `sudo pacman -S python git tmux`
  - macOS: `brew install python git tmux`

  Then run the check line again. After step 2, `pai setup --install-missing` can do the same for git
  and tmux. A Python older than 3.11 makes `pai` stop with a message that names the version it found.
- **From section 6 on**: Claude Code or Codex, installed and logged in. Sections 1 to 5 work
  without either: the rehearsal in step 4 uses a fake worker, and `pai doctor` lists a missing agent
  under `FOR YOUR FIRST RUN` without failing. Section 6 says how to install one.

## 2. Install pai

Pick **one** of the two paths. Not sure which? Take path A: it needs no network after the
download and keeps the previous version for a rollback. If you already use uv, path B1 is the
README's one-line install.

### Path A: the release archive (no network after the download, no Python packaging)

Download `pai-workbench-<version>.tar.gz` and its `.sha256` from the
[release page](https://github.com/WorldVanquisher/personal-ai-workbench/releases), or with these
commands. A Git clone of the repository can also build them (`tools/` is not in the archive):
`python3 -B tools/build_bundle.py --out dist`.

```sh
mkdir -p ~/Downloads && cd ~/Downloads
U=https://github.com/WorldVanquisher/personal-ai-workbench/releases/download/v1.1.2
curl -fLO "$U/pai-workbench-1.1.2.tar.gz" && curl -fLO "$U/pai-workbench-1.1.2.tar.gz.sha256"
sha256sum -c pai-workbench-1.1.2.tar.gz.sha256     # macOS: shasum -a 256 -c …
tar -xzf pai-workbench-1.1.2.tar.gz
pai-workbench-1.1.2/bin/pai install
```

Expected: `pai-workbench-1.1.2.tar.gz: OK`, then `install` prints `N files match SHA256SUMS` (N depends on the version), the
version folder (`~/.local/share/pai-workbench/versions/1.1.2`) and the launcher (`~/.local/bin/pai`).

If it says **`~/.local/bin is not on PATH`**, run the two lines it prints:

```sh
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc    # for every new terminal
export PATH="$HOME/.local/bin:$PATH"                          # for this terminal, now
```

If `sha256sum -c` prints `FAILED`, delete both files and download them again; do not install. If
`bin/pai install` stops with an error, nothing was changed: the message names the file or folder
(for example an unwritable `~/.local/share`). Fix that and run the same line again.

The manuals (README, QUICKSTART, INSTALL, this page) stay in the extracted folder and in the
installed version folder.

### Path B: the Python package

The package has **no local copy of these manuals**: read them on GitHub, under `docs/`. First see
whether you have uv: `uv --version`. If it prints a version, use B1; if `command not found`, use B2.

**B1, with [uv](https://docs.astral.sh/uv/):**

```sh
uv tool install git+https://github.com/WorldVanquisher/personal-ai-workbench@v1.1.2
```

Success: `Installed 1 executable: pai`. If uv warns that its bin folder is not on your PATH, run
`uv tool update-shell` and open a new terminal.

**B2, without uv (a virtual environment and pip):**

```sh
python3 -m venv ~/.venvs/pai
~/.venvs/pai/bin/pip install git+https://github.com/WorldVanquisher/personal-ai-workbench@v1.1.2
mkdir -p ~/.local/bin && ln -s ~/.venvs/pai/bin/pai ~/.local/bin/pai
```

Success: pip's last line is `Successfully installed pai-workbench-1.1.2`, and `ln` prints nothing.
`~/.local/bin` must be on your PATH: use the two `PATH` lines from path A. Nothing prints them for
this path.

If B2 fails:

- `python3 -m venv` says `ensurepip is not available`: install the venv module
  (`sudo apt-get install -y python3-venv` on Ubuntu or WSL), then repeat.
- pip says `Cannot import 'setuptools.build_meta'`: pip could not download setuptools, which it needs
  to build the package. Connect to the network, or run `~/.venvs/pai/bin/pip install setuptools`,
  then repeat the install line.
- `ln` says `File exists`: an older `pai` is already there. Look at it with `ls -l ~/.local/bin/pai`,
  remove it if it is yours, and repeat the `ln` line.

### Check the install

```sh
pai --version
```

Expected: `pai 1.1.2`. If you get **`pai: command not found`**, open a new terminal, or run the
`export PATH=…` line above.

## 2a. A Git checkout with a remote

pai works inside a Git checkout whose `origin` has a base branch (usually `main`), because each run
starts from it. You do not have to prepare that by hand: `pai init` (step 5) creates what is
missing.

- **Your own project**: use a clone of it.

  ```sh
  git clone https://github.com/YOU/yourproject.git ~/code/yourproject
  cd ~/code/yourproject
  ```

- **To practise without touching a real project**: an empty folder is enough. In step 5, `pai init`
  makes it a Git repository, gives it a "remote" that is a folder on this machine, writes the
  starting files and makes the first commit.

  ```sh
  mkdir -p ~/code/practice && cd ~/code/practice
  ```

- **A folder of files that is not a Git repository yet** (a static site, a Go or JavaScript
  project, scripts): run `git init` yourself, then write a `.gitignore` (secrets such as `.env`, `node_modules/`, build
  output), look at `git status`, `git add` only what you want to keep, and `git commit`. If you let
  `pai init` create the repository instead, its first commit holds only its own starting files
  (`AGENTS.md`, `CLAUDE.md`, `.env.example`, `.gitignore`), and the agent's worktree is made from
  that commit, so it would not contain your files. pai needs neither Python nor tests in your
  project.

  Then, after `pai init` (step 5) and before the first round, commit the files it wrote (`pai init`
  prints these two lines):

  ```sh
  git add AGENTS.md CLAUDE.md .env.example .gitignore
  git commit -m "pai init"
  ```

  Push only if `pai init` printed the line `created local remote … as origin`: then `origin` is a
  folder on this machine that pai made, and in a folder that already has commits it is empty, so the
  first `pai round new` stops with
  `cannot read origin/main with git ls-remote: the remote has no branch main`. Check with
  `git remote -v` (that folder is under `~/.local/share/pai/remotes/`), then give it your branch
  (if your branch has another name, push that name):

  ```sh
  git remote -v
  git push -u origin main
  ```

  If `origin` is your own remote (GitHub or another server), skip this push. pai never pushes for
  you: if the first round then says the remote has no branch `main`, whether and when to push `main`
  there is your decision, and the round cannot start until that branch is on the remote.

On a new machine, make sure git knows your name, or `pai init` stops before the first commit and
prints these two lines. Each line prints the value you already have, or sets one (use your own):

```sh
git config --global user.name  || git config --global user.name "Your Name"
git config --global user.email || git config --global user.email "you@example.com"
```

With a remote on this machine, pai cannot open a GitHub PR. Everything else in this page works.

## 3. Check your machine: `pai doctor`

```sh
cd ~/code/practice        # your checkout, or the empty practice folder
pai doctor
```

Expected: an `ESSENTIAL` block whose lines say `ok` (pai, pai on PATH, git, tmux, ps), an
`OPTIONAL` block (gh), a `FOR YOUR FIRST RUN` block if claude or codex is missing, and at the end:

```
info           project                …/practice is not inside a Git checkout   -> cd /path/to/your/checkout && pai init
doctor changed nothing. (No pai project here: `pai init` in your checkout.)
Next: …/docs/FIRST-USE.md, section 5 "Save this checkout's defaults: pai init".
中文：…/docs/FIRST-USE.zh-CN.md 第 5 节「保存这个仓库的默认设置」。
```

(In a clone of your own project the `project` line says `… is a Git checkout without pai defaults
yet   -> pai init` instead.)

The `Next:` line names the installed copy of this page, and the `中文：` line below it the Chinese
one. It skips the rehearsal in step 4, which is
optional. `pai doctor` changes nothing and exits with 0. A missing `claude` or `codex` is fine until
section 6: doctor lists it under `FOR YOUR FIRST RUN`, with its install command in `REPAIR`
(marked `# before pai run`), and does not count it as a failure. Leave it for now. A
`NOT LOGGED IN  gh login` line under `OPTIONAL` is fine too: only `pai pr open` needs it (step 7).

If a line in `ESSENTIAL` is not `ok`, it ends with `->` and the command that fixes it. Run that
command, then `pai doctor` again, until the `ESSENTIAL` block is all `ok`. The usual ones:

- `tmux` or `git` missing: `pai setup --install-missing`.
- the "pai on PATH" line points to another pai: fix PATH as in step 2.
- the `pai` line itself is not `ok` (its files no longer match SHA256SUMS or the package
  RECORD): the installed copy changed. Install again (step 2).

## 4. Rehearse offline: `pai guide`

```sh
pai guide
```

This takes about 5 seconds. pai builds a disposable demo under `/tmp/pai-guided-demo-…` with a
synthetic project, one task note and a **fake** worker, and walks through dry-run, run, status,
the worker's handoff, and cleanup with the normal commands. Expected last lines:

```
Done: the guided run went plan -> dispatch -> delivered -> completed, with a fake worker.
Next, with your own project: …/docs/FIRST-USE.md, section 5 "Save this checkout's defaults: pai init", then section 6 …
中文：…/docs/FIRST-USE.zh-CN.md 第 5 节「保存这个仓库的默认设置」，然后第 6 节「第一轮：一个 worker」。…
Remove this demo: pai guide --cleanup /tmp/pai-guided-demo-XXXX
```

Run the printed `--cleanup` line when you have looked around. It takes **one** folder; two demos
need two commands.

If it does not end with `Done:`:

- `pai guide needs tmux (the run itself uses them). Nothing was created.` (or `git`): install it
  (step 1), then run `pai guide` again.
- It stops at step 3 (dispatch) after about 20 seconds: run `pai doctor` and fix every line that is
  not `ok`, then `pai guide` again. Before the retry, remove the half-made demo with the
  `pai guide --cleanup …` line it printed.
- Anything else: keep the demo folder, and report the last 20 lines of the output together with the
  output of `pai doctor`.

## 5. Save this checkout's defaults: `pai init`

```sh
cd ~/code/practice
pai init
```

`pai init` sets up the folder for pai in one go. It asks a few questions; Enter keeps the value in
`[brackets]`. Nothing is written until you have seen the list of files and said yes. Answer like
this:

| Question | What to type |
| --- | --- |
| `No Git repository here (…). new here / clone URL / cancel [new]` | Enter. (Only in a folder that is not a repository yet; `clone URL` clones one instead, after asking `Clone … into …?`) |
| `Project name [practice]` | Enter |
| `No origin remote. local (a bare repository at …) / url / none [local]` | Enter: a remote in a folder on this machine. (Only when there is no `origin`) |
| `Base branch [main]` | Enter |
| `Default agent (claude, codex, none) [none]` | `claude` (or `codex`). Not installed yet is fine; you install it before section 6 |
| `Review check NAME=COMMAND (- for none) [-]` | the practice folder: `test=test -f CONTRIBUTING.md`; your own project: the command that runs its tests, for example `test=make test` (see below) |
| `Notes folder: own (pai's own folder …) or the absolute path of your Obsidian vault [own]` | Enter. Obsidian is **not** needed; notes are plain Markdown |
| `Where to keep the JEV key (optional): none, store, file, env [none]` | Enter. JEV is an optional second opinion ([glossary](GLOSSARY.md#jev)) |
| `Write these? (y/n) [y]` | Enter, after reading the list above it (see below) |
| `Make the first commit with AGENTS.md, CLAUDE.md, .env.example, .gitignore and push it to the local remote? (y/n) [y]` | Enter. (Only in a repository `pai init` just created) |

Before `Write these?` it shows every file it would write, in three groups, each marked `new`,
`exists` (left alone) or `update` (only the named lines are added):

```
repository  …/practice
  new      AGENTS.md                    constitution skeleton (L0)
  new      CLAUDE.md                    @AGENTS.md
  new      .env.example                 variable names only
  new      .gitignore                   ignores .env
  new      CLAUDE.local.md              mastermind manual (untracked; .git/info/exclude)
  update   .git/config                  [pai] config, roundconfig, workbenchhome
configuration  ~/.config/pai
  new      config.toml                  core: [projects.practice]
  new      round.toml                   round: [project.practice]
  new      ~/.config/pai-workbench/projects/practice.toml workbench project practice
vault  ~/.local/share/pai/vault   (pai's own folder)
  new      Agent Inbox/                 folder
  …
```

- `AGENTS.md` is a short skeleton of rules for every agent; fill in its "Goal" yourself.
  `CLAUDE.md` contains only `@AGENTS.md`, so Claude Code reads it. `.env.example` holds variable
  names, never values; `.gitignore` keeps `.env` out of Git. A file that already exists is never
  overwritten.
- `CLAUDE.local.md` holds the mastermind manual. It is not committed, and lane worktrees do not
  get it, so only the session you open in this folder reads it.
- The three configuration files are explained in [CONFIG.md](CONFIG.md). Each one names the other
  two at its top.
- With your own Obsidian vault, pai writes only below `PAI/` in it, and asks once more before it
  does.

**Set a review check now.** `pai pr` refuses to publish anything without one
(`BLOCKED no approved check is configured`). A run copies the checks when it starts, so a check
added later only applies to the **next** `pai run`. Name it `test` (step 7 expects that name).
The practice repository has no tests, so `test=test -f CONTRIBUTING.md` checks only that the
worker created the file step 6 asks for. In your own project, use the command that runs its tests
(`make test`, `npm test`, `pytest`, …).

**No tests in your project?** The check does not have to be a test: it is any command you approve
that exits 0 when the worker's change is acceptable. Keep the name `test` and give it the
strictest command your project has, for example `test=make build`, `test=npm run build`,
`test=go build ./...`, or `test=sh -n scripts/deploy.sh` (a syntax check of one script). pai runs
the words you give as a program with arguments, **not** as a shell line: `pai init` accepts
`test=make build && sh -n x.sh` without a warning, but stores `&&` as one more argument of `make`.
For two commands or a pipe, wrap them: `--check "test=sh -c 'make build && sh -n scripts/deploy.sh'"`.
Answering `-` (none) at the `Review check` question, or giving no check, leaves `pai pr` BLOCKED;
`--check -` on the command line is not accepted (`pai init` answers "a review check looks like NAME=COMMAND"). The `Tests:` line that `pai init` writes into
`AGENTS.md` and the sentence under it ("A change is done when its tests pass") then say "tests"
for a check that is not one: edit that line to name your command; `AGENTS.md` is yours.

Expected end:

```
config      core      ~/.config/pai/config.toml
config      round     ~/.config/pai/round.toml
config      workbench ~/.config/pai-workbench/projects/practice.toml
Edit any of them with nano; `pai doctor practice` checks every field (docs/CONFIG.md).
JEV key: none (change it with `pai init --api`).
Next: pai doctor practice; then open Claude Code here (`claude`) and say what you want in one sentence.
```

The last line is the shortest way in: a Claude Code session opened in this folder reads the
mastermind manual and plans the work with you. This page goes the step-by-step way instead
(section 6). `pai init` also saves `workers = 2` as this project's default; `pai run --workers N`
overrides it for one run (step 6 uses 1).

Then check it, twice:

```sh
pai doctor practice
pai doctor
```

`pai doctor practice` checks every field of the three configuration files and that they agree. It
ends with `NO PROBLEMS FOUND`. A mistake is one `PROBLEM` line with the file, the line number and
the field, and a `→` line that says how to fix it; doctor then exits with 1.

`pai doctor` checks your tools again. It now also shows `ok  remote access` and
`ok  project  practice: …`. From now on the agent you chose is `ESSENTIAL`: if it is not installed
or not logged in yet, doctor exits with 1 and its last line is `Next: install and log in to
claude …`. That is the step before section 6.

If `pai init` stops instead:

- `… is a linked worktree. Run pai init in the main clone (…)`: `cd` to the folder it names.
- `git does not know who you are, so pai init made no commit.`: run the two `git config` lines of
  step 2a, then `pai init` again. What it already wrote is kept and shown as `exists`.
- `... Agent Inbox exists and is not a folder`: your vault has a file of that name; rename it, then run `pai init` again
  (a missing `Agent Inbox/` folder is created, and listed before anything is written).
- `not a terminal, so pai init cannot ask`: add `--yes` (below).

Later:

- See where the three files are: `pai init --where`. Open the main one: `pai init --edit` prints
  the path and the `nano` line.
- Change one answer: `pai init --update` with only that value, for example
  `pai init --update --check "test=make test"`. `pai config edit` opens the whole workbench file.
- Add or change the JEV key: `pai init --api` (a hidden prompt; the key is never printed or
  written into a configuration file).

Without a terminal (scripts), take every default and say only what differs (here for the
practice folder):

```sh
pai init --yes --default-agent claude --check "test=test -f CONTRIBUTING.md"
```

For an existing remote repository, `pai init --clone URL` in an empty folder clones it first; in a
repository without `origin`, `pai init --remote-url URL` adds that one (pai never pushes to it).

## 6. Your first round: one worker

**First, install and log in to the agent you chose in step 5.** `pai doctor`'s `REPAIR` lines show
how on this machine (for Claude Code, Anthropic's installer script: doctor downloads nothing and runs
nothing, you run the line). Then log in: run `claude` once and use `/login`, or `codex login`. Run
`pai doctor` again until it ends with `section 6 "Your first round"`. Without the agent,
`pai run --dry-run` prints `REFUSED lane a: claude is not installed or not on PATH` and stops.

**What `(rc)` means.** The dry run prints `lane a  claude (rc)`. By default a Claude lane starts in
Remote Control mode, so that you can also follow it and type into it from claude.ai. That needs a
claude.ai subscription login (doctor's `claude remote control` line says whether you have one). With
another login, run lanes locally instead: add `--mode local` to `pai run`. Codex lanes always run
locally.

```sh
pai task new "Add a contributing note" --body "Create CONTRIBUTING.md with three lines on how to run the tests." --write
pai run --dry-run --workers 1
pai run --workers 1 --yes
pai status
```

What each one shows:

- `task new … --write`: the note, then `saved. Next: pai run --dry-run --workers 1   (then pai run --workers 1)` while one note is todo (with two or more todo notes it suggests plain `pai run --dry-run`). Without `--write` it is
  only a preview. It never overwrites an existing note.
- `run --dry-run`: `lane a  claude (rc)  worktree …/practice-pai-lanes/a (new directory: the agent
  will ask for folder trust)` and `DRY RUN: nothing was fetched, created, written or started`. The run ID
  it prints is not reused; the real run gets a new one.
- `run --workers 1 --yes`: `--yes` accepts the plan the dry run showed, instead of asking you to
  confirm it; it never answers an agent's folder-trust prompt. Prints `started a …`, then per lane one of:
  - `task: delivered`: the worker has the task. Go to step 7.
  - `waiting for folder trust`: the agent asks whether to trust the new lane folder, and
    `pai run` exits with 1. Continue below.
- `status`: one block per lane: `lifecycle`, `trust`, `input`, `dispatch`, `rc`. It exits with 0
  while every lane's agent runs and has its task, even while it works. It **exits with 1** when a
  lane needs a look: it waits for you (a trust prompt, a task not delivered yet), or its agent has
  exited, which is also how a finished worker looks. Read the `lifecycle` line.
  So exit 1 is not an error, and neither code says the work is finished: you judge that from the
  result (step 7). In a script, read `pai status --json` instead: per lane, `lifecycle.state`
  (`running`: still working; `delivered`: it has the task and is idle again; `exited` or `stopped`:
  the agent is gone) and `lifecycle.attention` (true when a person should look).

**When a lane waits for folder trust**, do these in order:

1. Run `pai trust`. It opens the waiting prompt in your terminal. Read it, move to
   **"Yes, I trust this folder"** (the cursor starts on "No, exit"), and press Enter. You return to
   your shell, and `pai trust` itself sends the waiting task: it prints
   `Delivering tasks to lanes that are ready now:`.
2. Run `pai status`. Expected: `dispatch  delivered: task add-a-contributing-note delivered`.
3. Only if it still says `queued` (for example because you answered the prompt elsewhere, in
   `pai attach a`, `pai web` or the claude.ai session, after `pai run` had returned), send it:

   ```sh
   pai resume
   ```

To avoid this prompt in later rounds, keep worktrees under one folder that you have trusted once
(a [trusted root](GLOSSARY.md#trusted-root)). `pai init --update --worktree-root DIR` sets it.

## 7. Finish the round

**How to tell the worker is done.** `pai status` showing `input ready` only means the agent is
waiting for input, not that the task is finished. Look at what it produced:

```sh
git -C ~/code/practice-pai-lanes/a log --oneline -3     # the lane's commits
pai pr plan a                                           # what would be published, and what is missing
```

`pai pr plan a` changes nothing. It lists the commits, the PR title, the configured checks, and
any `BLOCKED` line with its reason. It exits with 1 while anything is blocked. Then:

```sh
pai pr check a      # runs the review checks; expected: check test PASSED … review checks passed at <sha>
pai pr open a       # pushes the branch and opens the PR (GitHub remotes only; needs `gh auth login` once); you merge it on GitHub
```

With the practice repository's local remote, `pr plan` says
`BLOCKED cannot ask GitHub about existing PRs: the remote is not a GitHub repository`. That is
expected: stop after `pai pr check a`.

Stop the worker and close its window. Worktrees, branches and notes are kept:

```sh
pai cleanup                        # preview: what would be stopped
pai cleanup --apply --stop-running
```

If `pai pr check a` prints `FAILED` for a check, the worker's change does not pass. Look at the
check's output above that line. Either send the worker a follow-up in its window
(`pai attach a`, or `pai paste a fix.md --enter`), or fix it yourself in the lane folder and
commit. Then run `pai pr check a` again. If `pai cleanup` says `keep: the worker is live`, it
needs `--apply --stop-running` as shown.

You have finished a round. What next:

- **Every following round**: [REFRESH.md](REFRESH.md): upgrade pai, start from the merged main,
  new worktrees, prompts, restarts.
- **Words**: [GLOSSARY.md](GLOSSARY.md). **Everything else**: [docs/README.md](README.md).
- **Several workers**: `pai run --workers 2` with two task notes; `pai web` shows all lanes in
  your browser. A whole two-lane round to copy from, with its terminal transcript:
  [examples/two-lane-round/](https://github.com/WorldVanquisher/personal-ai-workbench/blob/v0.5.0/examples/two-lane-round/README.md).

## 8. When something goes wrong

Find the first line of the message you got in the **Symptom** column, run the command in **Fix**,
then repeat the step that failed. Each row was hit for real while this page was being tested.
If your symptom is not here, run `pai doctor`; most failures show up there with their fix. If
not, keep the full output and `pai doctor`'s output, and report both.

| Symptom | Cause | Fix |
| --- | --- | --- |
| `pai: command not found` right after install | `~/.local/bin` is not on PATH in this terminal | `export PATH="$HOME/.local/bin:$PATH"`, and add it to `~/.bashrc` (step 2) |
| `sha256sum: WARNING: 1 computed checksum did NOT match` | incomplete or damaged download | download both files again; never install an archive that fails this |
| `pai round launch` refuses: `this tmux cannot tell whether … asked for bracketed paste` | tmux below 3.8, and the pane runs neither Claude Code nor Codex | start the agent in that pane first; to paste into another program anyway, `pai round launch LANE --allow-unbracketed` |
| pip: `Cannot import 'setuptools.build_meta'` | building without network or without setuptools (`--no-build-isolation`) | let pip build in isolation (needs network once), or `pip install setuptools` in the venv first |
| `pai install`: "an installed Python package …, not an extracted release archive" | you installed with uv or pip (path B) | upgrade the same way you installed ([REFRESH.md](REFRESH.md#a-upgrade-pai)) |
| `pai doctor`: `-> pai init` | this checkout has no pai defaults yet | step 5 |
| `pai doctor PROJECT`: `WARNING … instructions source MISSING: AGENTS.md (not found; optional …)` | the repository has no AGENTS.md | nothing to do: it is optional, and doctor still says `NO PROBLEMS FOUND`; `pai context` uses it when it exists |
| `pai init --no-input`: `the base branch of origin is not recorded locally. Pass --base BRANCH.` | the clone was empty when made, so `origin/HEAD` is unknown | add `--base main` |
| `pai task new …`: `no pai project here … Run pai init` | `pai init` has not been saved for this checkout, or you are in another folder | `cd` into the checkout; step 5 |
| lane shows `waiting for folder trust` | the agent is asking about the new lane folder | `pai trust` (step 6); pai never answers it for you |
| lane shows `queued: … the next pai resume … sends it` | the trust prompt was answered after `pai run` returned | `pai resume` |
| `pai status` exits 1 | a lane waits for you, its task is not delivered yet, or its agent has exited (finished or stopped) | read the `lifecycle` line; a finished worker is normal: go to step 7 |
| `pai pr plan`: `BLOCKED no approved check is configured` | no review check, or it was added after this run started | `pai init --update --check "test=make test"`, then the next `pai run` uses it |
| `pai pr plan`: `BLOCKED … the remote is not a GitHub repository` | `origin` is a local or non-GitHub remote | expected for practice; for real work clone from GitHub |
| `pai next` → `error: the following arguments are required: lane` | `pai next` gives one lane its next task note | `pai next a` (add `--dry-run` to see which note first) |
| `pai guide --cleanup …`: `unrecognized arguments` | more than one folder given (for example a `*` glob) | one `pai guide --cleanup DIR` per folder |
| cleanup mentions `rc up MANIFEST --resume` | an internal command name | use `pai resume` |
| `pai doctor` shows `linux (arch ), …` | the distribution has no version number (Arch is rolling) | harmless |


## 9. Optional: Obsidian as the console

Once you run rounds with several lanes, PAI can keep the round's state as notes in your vault:
`PAI/Home.md`, one board per round, one note per lane and one per decision. Obsidian (or any
editor) then becomes the place where you look, approve and choose. This is new in pai 0.5.0 and
belongs to `pai round` (REFRESH part (b)). The full guide is [OBSIDIAN.md](OBSIDIAN.md).

`PROJECT` below is a PAI project key, registered once with
`pai init PROJECT --repo PATH --vault PATH --memory DIR --inbox "Agent Inbox" --write`.
An installed `pai` writes it to `~/.config/pai/config.toml`. Run from a checkout (`python3 -B bin/pai.py`),
the same command writes `pai.local.toml` in that checkout (git-ignored) instead, so look there, not in
your home folder. `pai doctor PROJECT` checks it. `--vault` is your notes folder; `--memory DIR`
and `--inbox` are folders inside it (for example `PAI/memory` and `Agent Inbox`), and the inbox
must exist. `ROUND.json` in the commands below is the file `pai round new --write` creates for a
round, in `<vault>/Agent Inbox/<round>/` ([REFRESH.md](REFRESH.md#b-every-round), part (b)).

1. On the machine that runs the round, write the notes:

   ```sh
   pai round status ROUND.json --write-vault
   ```

   Success: `PAI/Home.md` exists in the vault. Its `updated:` field shows the time of this run.
2. Open `PAI/Home.md`. It has four blocks: open rounds, lanes that need you (with the reason),
   open decisions, unapproved handoffs. Without plugins you see plain tables; with Dataview, live ones.
3. **Answer a decision.** In `PAI/decisions/<round>-<ID>.md`, set `choice:` in the front matter to
   one of the `options`. Then run `pai decide answer --from-note "PAI/decisions/<round>-<ID>.md" --write`.
   Success: the note says `status: answered`.
4. **Approve a handoff.** Read `Agent Inbox/<round>/<lane>/cp-X/HANDOFF.md`, set `approved: true` in its
   front matter, then run `pai handoff approve PROJECT "Agent Inbox/<round>/<lane>/cp-X" --from-vault`.
   Success: `approval: approved` and a `DECISION.json` beside it. A body edited after sealing is refused,
   and the note is marked `approval: stale`.

If a command refuses, nothing was written. The message names the reason: an edited note, a
choice that is not an option, or a decision text that changed. [OBSIDIAN.md](OBSIDIAN.md) section 5
says what to do for each.

## 10. See the rules and approve one proposal

Rules live in `AGENTS.md` (the constitution) and `docs/contracts/` (contracts). A worker never edits them: it
**proposes** a change, and you approve it on one page. This section rehearses that with no agent and no account,
in about 5 seconds. It needs only git and Python (no tmux).

1. Make a demo round: two lanes and one proposal waiting for you.

   ```sh
   pai guide --round
   ```

   Success: the last lines are `Done: two lanes, one sealed proposal waiting for you.` and
   `Remove this demo: pai guide --cleanup /tmp/pai-guided-demo-XXXX`. Above them you saw `pai round new` list two
   lanes (each with an `l2 claude -> CLAUDE.local.md` line: the instructions for that lane only) and
   `pai agents inbox` list `DEM-A-P001  sealed  alpha`.
2. Start the page. Copy the `pai worktree web --repo … --round … --no-browser` line from the output and run it.

   Success: it prints `open: http://127.0.0.1:PORT/open?t=…`. Open that link once (it signs you in), then open
   `http://127.0.0.1:PORT/rules`. On a remote machine, forward the port first: `ssh -N -L PORT:127.0.0.1:PORT you@host`.
3. Read the page. At the top is a table with one row per lane: is it done, can you accept it, what is yours to do.
   Under it, **Pending**: the card `DEM-A-P001` shows the change as a diff (the "no git commands" rule becomes "read-only
   git"), the lanes it affects, and its sha256. The right-hand panel shows the rules a worker in that worktree really
   loads.
4. Click **Approve** (批准) and confirm the dialog. The button approves exactly the bytes whose sha256 the card shows:
   if the proposal changed meanwhile, it refuses and you reload. Success: the status line says
   `DEM-A-P001: approved` and the card leaves the list. Approving changes no rule file by itself; a PR plan
   (`pai agents prplan`) does that later, one commit per proposal, for you to review.
5. Optional: write a note on a sealed handoff (the **Notes** box on its card). It is a separate Markdown file in the
   round folder; it never changes the handoff.
6. Remove the demo with the `pai guide --cleanup …` line, and stop the page with Ctrl-C.

If the page shows no proposal, you started it without `--round`; use the printed line. If `pai guide --round` stops
early, it keeps the folder and names the failing step; report that line.

In a real round, `pai round new` writes each lane's rule file for you, and the same page lists every decision of the
round: proposals, sealed handoffs and decision-sheet questions ([RULES-PAGE.md](https://github.com/WorldVanquisher/personal-ai-workbench/blob/main/docs/RULES-PAGE.md)).
