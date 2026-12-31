# PAI quickstart

English | [简体中文](QUICKSTART.zh-CN.md)

**You need:** Linux, macOS or WSL; Python 3.11+, `git`, `tmux` and, for the one-line install,
[uv](https://docs.astral.sh/uv/) (or the archive in section 1); Claude Code or Codex installed
and logged in (not for `pai guide`); a Git checkout that has a remote (for example a clone from
GitHub), or an empty folder to practise in (`pai init` makes the repository and a local remote). On native Windows only `pai edit` (section 5) and PAI's context commands
run: use WSL (Ubuntu) for everything else, in a folder under the Linux file system.

## 1. Install

```sh
uv tool install git+https://github.com/WorldVanquisher/personal-ai-workbench@v1.1.2
```

If uv says its bin folder is not on your PATH, run `uv tool update-shell` (or the
`export PATH=…` line it prints) and **open a new terminal**. Then `pai --version` answers
`pai 1.1.2`. No uv? The [release page](https://github.com/WorldVanquisher/personal-ai-workbench/releases/tag/v1.1.2)
has the same pai as a `.tar.gz` and a `.zip`, each with a `.sha256`; verify and install the `.tar.gz` (no sudo,
nothing piped into a shell; Python 3.11+ is all it needs):

```sh
sha256sum -c pai-workbench-1.1.2.tar.gz.sha256     # macOS: shasum -a 256 -c …; it must say OK
tar -xzf pai-workbench-1.1.2.tar.gz
pai-workbench-1.1.2/bin/pai install                # copies it to ~/.local/share/pai-workbench
export PATH="$HOME/.local/bin:$PATH"               # only if install said ~/.local/bin is not on PATH
pai --version                                      # pai 1.1.2
```

[INSTALL.md](INSTALL.md) has the details.

**Try the whole flow first, offline:** `pai guide` makes a disposable demo folder with a
synthetic project, one task note and a FAKE worker (no account, credentials or network), and
walks through plan, dispatch, status and handoff with the normal `pai` commands. It prints where
everything landed; `pai guide --cleanup DIR` removes the folder. Needs git and tmux.

## 2. Check your machine

```sh
cd ~/code/myapp      # your Git checkout; or, to practise: mkdir -p ~/code/myapp && cd ~/code/myapp
pai doctor           # changes nothing; every problem comes with the command that fixes it
```

Before `pai init` it reports this folder as not set up yet: that is the next step. A missing
`claude` (or `codex`) is listed under `FOR YOUR FIRST RUN` (once `pai init` has named your agent, under
`ESSENTIAL`): install and log in before `pai run`.
In an empty folder `pai init` makes the repository and a local remote for you. On a new machine
git must know who you are or `pai init` stops before its first commit and prints the two
`git config --global user.name` / `user.email` lines to run. Missing
`git`, `tmux` or `gh`? `pai setup --install-missing` installs them with your system's package
manager. Agent logins stay yours (`claude`, then `/login`; or `codex login`).

## 3. Your first task

```sh
pai init             # Enter keeps each suggested value; type claude or codex when asked for the agent
pai task new "Add a contributing note" --body "Create CONTRIBUTING.md with three lines on how to run the tests." --write
pai run --workers 1 --dry-run   # shows what would happen; changes nothing
pai run --workers 1 --yes       # one worktree, branch and agent window for this task
pai status
```

Without `--workers 1` pai plans two lanes, and the second one has no task. Without a terminal
(a script) `pai init` cannot ask: give it `pai init --yes --new --default-agent claude --check
'test=test -f CONTRIBUTING.md'`. For the practice folder, use `test -f CONTRIBUTING.md` as the review
check when `pai init` asks. To stop the run when you are done: `pai cleanup --apply --stop-running`.

**No tests, or not Python?** pai needs neither. The review check is any command you approve that
exits 0 when the work is fine: `pai init --update --check 'test=make build'` (or `npm run build`,
`go build ./...`, `sh -n scripts/deploy.sh`). Keep the name `test`. pai runs the words as a program,
not as a shell line: a `&&` or a pipe must be wrapped in `sh -c '...'`. If your folder already holds
files but is not a Git repository, run `git init`, write a `.gitignore` (secrets, `node_modules/`, build output) and commit your files first: the first commit that
`pai init` makes holds only its own starting files, so the agent's worktree would not have yours. After `pai init`, commit the files
it wrote (`git add AGENTS.md CLAUDE.md .env.example .gitignore`, `git commit -m "pai init"`). Only if it printed
`created local remote … as origin` (check with `git remote -v`), also push your branch there (`git push -u origin main`,
or your branch's name); otherwise the first round stops with "the remote has no branch main". If `origin` is your own
remote, skip that push: pai never pushes for you, and whether to push is your decision (docs/FIRST-USE.md, step 2a).

`pai init` lists every file before it writes it: the configuration, a short `AGENTS.md`, `CLAUDE.md`, `.env.example` and
`.gitignore` where missing, and the untracked `CLAUDE.local.md` (the mastermind manual). It never overwrites a file of yours.

`pai status` exits with 1 when a lane waits for you, has no task yet, or its agent has exited (a finished worker looks like that too); 0 while every agent runs with its task.
If it says **waiting for folder trust**, the agent is asking whether to trust its folder: read
the question and answer it yourself (`pai trust` opens it in this terminal, or type it in
`pai web` below); pai then sends the task. A worker cannot commit (pai's guard refuses git writes in a
lane), so its work waits uncommitted in the lane's worktree (`pai status` prints the path): read it, then
commit it yourself with `git -C WORKTREE add -A && git -C WORKTREE commit -m "Add a contributing note"`.
When the agent is done, `pai pr plan a` shows what
would be published and what is still missing (it needs a review check, which `pai init` asks
for); nothing is pushed until you run `pai pr open a`. `pai pr plan` ends with BLOCKED lines
while the lane has no commit yet, and always in a practice folder (its remote is a folder on this
machine): pai cannot open a GitHub PR there, and that is expected.

## 4. Watch and talk to the agents in your browser

```sh
pai web              # opens your browser on this run; Ctrl-C stops it
```

- Every lane's screen, live, with its colours. Select text to copy it, as on any web page.
- **Click the screen to type into the lane:** letters, Enter, Esc, Ctrl-C, the arrow keys and
  your input method all go to the agent. The buttons below the screen send the same keys.
- **Pasting** (Ctrl-V, Cmd-V) or the **Message** box sends the text as one piece, however
  long: nothing is submitted until you choose **Paste and Enter** or press Enter yourself.
- **Shell:** a shell in the lane's worktree (`git status`, the tests). **Task note:** opens
  the note in the Markdown editor; **Notes** lists all of them.
- A folder-trust prompt is shown as such; pasting stays off until you have answered it.
- On a server without a desktop: `pai web --no-browser --port 8766` there, then
  `ssh -N -L 8766:127.0.0.1:8766 YOU@SERVER` on your laptop, and open the printed link.

From a terminal, `pai paste a message.md` sends a file into lane `a` the same way (add
`--enter` to submit it).

## 5. Open one Markdown file in your browser

```sh
pai edit README.md   # an editor with a live preview; Save shows the diff and asks you to confirm
```

It serves only that file, on this machine only, and never writes over a version that changed
on disk meanwhile. It also runs on native Windows. On a server, add `--no-browser --port 8765`
and use an SSH tunnel as above.

## 6. After your PR is merged: a fresh worktree

A merge on GitHub changes nothing on your machine, and a fetch alone only moves
`origin/main`: your worktree keeps its old files. pai prints the commands; you run them.

```sh
pai worktree refresh     # in your repository; prints Bash and PowerShell commands and changes nothing
```

After a squash merge (GitHub's usual choice) it proposes a **new** worktree from the fetched main:

```bash
git -C ~/code/app fetch origin +refs/heads/main:refs/remotes/origin/main
BASE=$(git -C ~/code/app rev-parse origin/main) && echo "fetched origin/main = $BASE"
git -C ~/code/app worktree add -b postmerge/20261120 ~/code/app-20261120 "$BASE"
pai worktree verify ~/code/app-20261120 --base "$BASE"
```

```powershell
git -C 'C:\code\app' fetch origin +refs/heads/main:refs/remotes/origin/main
$BASE = git -C 'C:\code\app' rev-parse origin/main; "fetched origin/main = $BASE"
git -C 'C:\code\app' worktree add -b postmerge/20261120 'C:\code\app-20261120' $BASE
pai worktree verify 'C:\code\app-20261120' --base $BASE
```

- **Check the SHAs before giving the worktree to an agent.** `pai worktree verify` prints the
  worktree's HEAD next to the base you fetched and exits with 1 unless HEAD contains it.
- **Uncommitted changes are never touched:** no reset, stash or overwrite. For such a worktree
  (`pai worktree refresh --worktree PATH`) pai proposes a new worktree beside it; the old one
  keeps its files and branch until you decide what to do with them.
- A clean worktree that is only behind main gets a fast-forward instead (`git merge --ff-only`,
  which refuses rather than merges).
- `pai worktree list` shows every worktree, its branch, its uncommitted paths and whether it
  contains the last fetched main. `pai worktree web` shows the same in your browser, with the
  worktree's AGENTS.md, a split plan and a PR preview (experimental).

## 7. Upgrade and uninstall

- **Upgrade:** the install line with the new version (for example `@v0.4.1`). Your
  configuration and task notes stay.
- **Uninstall:** `uv tool uninstall pai-workbench`. It removes pai itself; your configuration
  and notes stay.

More: `pai --help`, [INSTALL.md](INSTALL.md), and `swarm/WORKBENCH.md` (the full guide).
`pai web`, `pai paste` and `pai edit` are experimental.
