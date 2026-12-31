#!/usr/bin/env python3
"""Safety guard for pai-swarm workers. Standard library only.

Three entry points, all fail-closed (a bug blocks the action instead of letting it through):

  guard.py bash  --root REPO [--allow PATH]   PreToolUse hook for the Bash tool.
                                              Blocks git/gh commands that change anything,
                                              any command that touches the .git directory,
                                              and writes (>, >>, tee, sed -i, cp, mv, rm, dd of=,
                                              touch, truncate, ...) outside the repository or,
                                              when --allow is given, outside the task's paths.
                                              With --strict-destructive [--lane-dir DIR ...] also the lane policy for
                                              deleting and killing (see "destructive commands" below).
  guard.py edit  --root REPO [--allow PATH]   PreToolUse hook for Edit/Write/MultiEdit/NotebookEdit.
                                              Blocks writes into .git, outside the repo,
                                              and (when --allow is given) outside the task's paths.
  guard.py shim  git|gh ARGS...               Runtime shim put first on the worker's PATH, so
                                              scripts that call git indirectly are checked too.

Hook protocol: Claude Code sends the tool call as JSON on stdin. Exit code 2 blocks the call
and the stderr text is shown to Claude as the reason.

What this is, and is not: a guard against slips, not a sandbox. It reads the text of one Bash command and refuses the
usual ways of doing damage by accident (a glob after `rm -rf`, `pkill`, a bare `tmux kill-server`, a write outside the
lane). A worker that wants to get around it can: the hook sees tool calls, not what a program does once it runs. Known
blind spots of the lane policy (--strict-destructive), seen by a reviewer and left open on purpose, because closing all
of them would also stop ordinary work:
  - other programs that run a command or a script: `busybox rm`, `perl -e`, `node -e`, `python -c`, `flock`, `watch`,
    `su -c`, `script -c`, `unshare`, `strace`, `chroot`, `parallel`, and any script file or build tool that deletes;
  - `tmux send-keys`, `tmux run-shell`, `tmux new-session CMD`: the command typed into tmux runs there, unseen;
  - a program name that is not a literal word: an `alias`, `a=rm; $a x`, `"$RM" x`, `${RM:-rm}`;
  - `kill <literal number>`: it cannot be told whether that pid was started by this lane (the policy only asks the
    number to be written out, not command substitution, a variable, 0 or 1; `kill $PID` is refused for that reason).
  - commands it does not read as deleters: `git clean -fdx` (also `git -C DIR clean`), `git worktree remove DIR`,
    `mv DIR ...`, `dd of=FILE`, `kill %1`, `kill -- -PGID`;
  - a symbolic link made earlier in the same command line (`ln -sfn /elsewhere wt/l && rm -rf wt/l/x`): the link does
    not exist yet when the command is checked, so the target still resolves inside the lane.
Scripts (PAIR24): a file that the same command writes with a here-document and then runs with a shell, and an existing untracked
file of the lane's own places that a shell runs, are read like typed commands: the git rules, where it writes and, with --strict-destructive, what it deletes and kills
(_written_scripts, check_written_scripts_extra, check_existing_scripts). Relative paths are read from the hook's cwd, a `cd` that the
script does is followed inside the script only. A file run as `./F` whose `#!` line names a program that is not a shell
(python3, node) gets only the git rules on its lines that do not start with `#`, as in 1.1.0 (_read_by_a_shell). Comments
(PAIR39): nothing is cut from a typed command, and a script loses only its lines that start with `#` (_script_text_v110), as in
1.1.0; the words of a comment at the end of a line are read. hook_main runs the 1.1.0 checks first, on the text 1.1.0 read,
and the 1.1.1 checks only when those allow, so 1.1.1 refuses everything 1.1.0 refused (swarm/tests/test_guard_vs_110.py and
test_guard_vs_110_random.py check it against 1.1.0's verdicts). The 1.1.1 checks also read the command without its `#` lines
and a script with a `#` line kept after a backslash, and a backslash after a comment not joining (_script_text_v111), and
once more with `<<E-1` read as the shell reads it (_whole_word_delimiters). PAIR40: a typed command that is provably simple
(provably_simple: no quotes, backslashes, substitutions, here-documents, brackets, braces, `!`, case) is read without its
comments (cut_simple_comments), any other is read whole; the command is read once more as bash reads its here-documents
(_bash_view: `<<` in arithmetic is a shift, a delimiter is a whole word), which only refuses more; a write after `.`,
`source` or `eval` is checked once more without the variables (only refuses more). PAIR42: deletes read no variable, as in
1.1.1, and the list forms of git tag/branch/stash/remote are read-only only in a command with no `$` or backquote. Still
unseen: what `python3 x.py`, `node x.js`, make or any program that is not a shell does, a script that is tracked by git, one
over 16 KiB or 300 lines, or outside the lane, and a script named through a variable or a glob.
The deterministic part is narrower than "everything is blocked": every deleter and killer it recognises must name literal
targets inside the lane. Anything beyond that is for the brief, the permission mode and a person to watch.
"""
import contextlib
import json
import os
import re
import shlex
import shutil
import stat
import sys
import tempfile

# git subcommands that only read. Everything else is treated as a write and blocked. `archive` (prints a tar or zip stream;
# not --remote, not --exec) and `apply` that only checks or describes a patch (--check, --stat, --numstat, --summary; not
# --apply, --index, --cached, --reject, -3) are read-only too: see _check_archive and _check_apply.
READ_ONLY_GIT = {
    "status", "diff", "log", "show", "blame", "ls-files", "ls-tree", "grep",
    "rev-parse", "describe", "shortlog", "cat-file", "diff-tree", "diff-files",
    "diff-index", "merge-base", "name-rev", "whatchanged", "rev-list", "help", "version",
}
# Read-only subcommands that take the diff option `--output FILE` (it writes FILE; see check_git_args).
DIFF_OUTPUT_GIT = {"diff", "log", "show", "diff-tree", "diff-files", "diff-index", "whatchanged"}
# Global git options that are safe and take no value / take one value.
SAFE_GIT_FLAGS = {"--no-pager", "-P", "--no-optional-locks", "--literal-pathspecs"}
# H2: a pager is a program git runs (`-p`/`--paginate`, GIT_PAGER, PAGER). `git -p` is refused; a command that names GIT_PAGER or
# PAGER makes every git in it a write, except the plain `GIT_PAGER=cat` / `PAGER=cat` / an empty value (no pager).
PAGER_FLAGS = ("-p", "--paginate")
PAGER_NAME_RE = re.compile(r"(?<![A-Za-z0-9_])(?:GIT_)?PAGER(?![A-Za-z0-9_])")
PAGER_HARMLESS_RE = re.compile(r"=(?:cat|'cat'|\"cat\"|''|\"\")?(?=$|[\s;&|)])")
SAFE_GIT_FLAGS_WITH_VALUE = {"-C"}
# Global options that can run arbitrary programs or redirect git elsewhere.
DANGEROUS_GIT_FLAGS = ("-c", "--config-env", "--exec-path", "--git-dir", "--work-tree", "--namespace")

SHELL_OPS = {";", "&", "&&", "|", "||", "|&", "(", ")", "<", ">", ">>", "<<", ";;", "\n"}
GIT_NAMES = {"git", "git.exe"}
GH_NAMES = {"gh", "gh.exe", "hub"}
# The dashed forms of git's own commands (`/usr/lib/git-core/git-commit`, `git-archive`) are the same programs: `git-X ARGS` is `git X ARGS`.
GIT_DASHED = {"archive", "upload-archive", "commit", "push", "add", "rm", "mv", "reset", "checkout", "merge", "rebase", "am", "clean",
              "stash", "tag", "branch", "pull", "fetch", "cherry-pick", "revert", "apply", "switch", "restore", "init", "clone",
              "config", "remote", "gc", "update-ref", "symbolic-ref", "commit-tree", "hash-object", "receive-pack", "worktree"}
TEXT_LIMIT_DEPTH = 4


def block(reason):
    sys.stderr.write("pai-swarm guard: " + reason + "\n")
    sys.exit(2)


# ---------------------------------------------------------------- git argument check

def check_git_args(args, env_assigned=False, lists_ok=False):
    """Return None if `git ARGS` is read-only, else a reason string. ENV_ASSIGNED: the command that holds this git assigns
    a GIT_* variable (see _check_archive). LISTS_OK: ARGS are the words git gets (no `$`, backquote or substitution in the
    command, git at the start of its command, no GIT_* variable set: _git_lists_ok), so the list forms of tag, branch, stash
    and remote (_lists) are read-only too; otherwise they are refused as in 1.1.1."""
    i = 0
    while i < len(args):
        a = args[i]
        if a in SAFE_GIT_FLAGS:
            i += 1
            continue
        if a in PAGER_FLAGS:
            return "git %s runs a pager, a program of the environment; use --no-pager or nothing" % a
        if a in SAFE_GIT_FLAGS_WITH_VALUE:
            i += 2
            continue
        if a.startswith(DANGEROUS_GIT_FLAGS):
            return "git option %r is not allowed for workers" % a
        if a in ("--version", "--help", "-h"):
            return None
        if a.startswith("-"):
            return "unknown git option %r (blocked to be safe)" % a
        break
    if i >= len(args):
        return None  # bare `git`, prints help
    sub = args[i]
    if sub == "archive":
        return _check_archive(args[i + 1:], env_assigned)
    if sub == "apply":
        return _check_apply(args[i + 1:])
    if sub == "config" and _config_reads(args[i + 1:]):
        return None
    if sub == "worktree" and _worktree_lists(args[i + 1:]):
        return None
    if lists_ok and sub in ("tag", "branch", "stash", "remote") and _lists(sub, args[i + 1:]):
        return None
    if sub in READ_ONLY_GIT:
        rest = args[i + 1:]
        # `git diff/log/show --output=f` write a plain file anywhere, which check_write_targets does not see; headless runs
        # allow `Bash(git log:*)` etc. (round_headless.DEFAULT_ALLOW, or the owner's rules), so claude does not ask. Refused:
        # `> f` does the same and its target is checked. git takes no abbreviation of it (`--outp` is ambiguous).
        opts = rest[:rest.index("--")] if "--" in rest else rest
        if sub in DIFF_OUTPUT_GIT and any(r == "--output" or r.startswith("--output=") for r in opts):
            return "`git %s --output` writes a file the guard cannot check; use `> FILE` instead" % sub
        # `git grep -O<cmd>` / `--open-files-in-pager` runs a program.
        if sub == "grep" and any(r.startswith(("-O", "--open-files-in-pager")) for r in rest):
            return "git grep -O runs a program; not allowed"
        if sub in ("diff", "log", "show") and any(r.startswith("--ext-diff") for r in rest):
            return "--ext-diff runs a program; not allowed"
        return None
    return ("`git %s` changes the repository. Workers must not run git write commands; "
            "the human reviews and commits. Read-only git (status/diff/log/show) is fine." % sub)


# `git config` only reads with one of CONFIG_READS and nothing but CONFIG_READ_MODS besides: no --add, --unset, --edit,
# --replace-all, --rename-section, --file (which file it reads does not matter, but it is not needed), no `NAME VALUE` to set.
# `--get NAME [VALUE-PATTERN]` takes at most two operands, `--list` none. The newer `git config get|list` is not read (refused).
CONFIG_READS = {"--get": 2, "--get-all": 2, "--get-regexp": 2, "--list": 0, "-l": 0}
CONFIG_READ_MODS = {"--global", "--system", "--local", "--worktree", "--show-origin", "--show-scope", "--null", "-z",
                    "--name-only", "--includes", "--no-includes", "--bool", "--int", "--path", "--bool-or-int"}
CONFIG_SUBCOMMANDS = {"get", "set", "unset", "list", "edit", "rename-section", "remove-section", "add", "replace-all"}
# `git worktree list` with its display options only (not --expire, which is about pruning)
WORKTREE_LIST_OPTS = {"--porcelain", "-v", "--verbose", "-z"}


def _config_reads(rest):
    reads = [a for a in rest if a in CONFIG_READS]
    if len(reads) != 1:
        return False
    operands = [a for a in rest if not a.startswith("-")]
    if operands and operands[0] in CONFIG_SUBCOMMANDS:
        return False  # newer git reads `config unset X` as a subcommand: not a name to read
    return (all(a in CONFIG_READS or a in CONFIG_READ_MODS or re.fullmatch(r"--type=(bool|int|bool-or-int|path|expiry-date|color)", a)
                or not a.startswith("-") for a in rest) and len(operands) <= CONFIG_READS[reads[0]])


def _worktree_lists(rest):
    return rest[:1] == ["list"] and all(a in WORKTREE_LIST_OPTS for a in rest[1:])


# PAIR40: the list forms of `git tag`, `git branch`, `git stash` and `git remote` (swarm/tests/test_guard_git_lists.py).
# PAIR42: only when the words the guard reads are the words git gets (check_git_args(lists_ok=True), _git_lists_ok): an
# unquoted `$S` (`S='refname -D victim'; git branch --sort=$S`), a `$(...)` or backquote in an argument, or git inside a
# substitution (`$(git tag --format='git push')`, whose output bash runs) make them refused again, as in 1.1.1.
# Only the options named here; a word that is not an option is a pattern only after -l/--list (else it names a tag or a
# branch to make). The options in *_VALUE take the next word as their value when it is not an option.
TAG_LIST_FLAGS = {"-l", "--list", "-i", "--ignore-case", "--column", "--no-column", "--no-color", "--omit-empty"}
TAG_LIST_VALUE = {"--contains", "--no-contains", "--merged", "--no-merged", "--points-at"}
TAG_LIST_PREFIX = ("--sort=", "--format=", "--color=", "--column=", "-n")
BRANCH_LIST_FLAGS = {"-a", "--all", "-r", "--remotes", "-l", "--list", "-v", "-vv", "--verbose", "--show-current", "-i",
                     "--ignore-case", "--column", "--no-column", "--no-color", "--no-abbrev", "--omit-empty", "--color"}
BRANCH_LIST_VALUE = TAG_LIST_VALUE
BRANCH_LIST_PREFIX = ("--sort=", "--format=", "--color=", "--column=", "--abbrev=")
STASH_LIST_SAFE = re.compile(r"-[pu]|--patch|--stat|--oneline|--name-only|--name-status|--no-color|--include-untracked"
                             r"|-n\d*|--max-count=\d+|\d+|stash@\{\d+\}|--(?:format|pretty|date)=[^\s]*")
REMOTE_LIST_FLAGS = {"-v", "--verbose"}


def _lists(sub, rest):
    if sub in ("tag", "branch"):
        flags, value, prefix = ((TAG_LIST_FLAGS, TAG_LIST_VALUE, TAG_LIST_PREFIX) if sub == "tag" else
                                (BRANCH_LIST_FLAGS, BRANCH_LIST_VALUE, BRANCH_LIST_PREFIX))
        words, i = [], 0
        while i < len(rest):
            a = rest[i]
            if a in value:
                i += 2 if i + 1 < len(rest) and not rest[i + 1].startswith("-") else 1
                continue
            if a.split("=", 1)[0] in value:
                i += 1
                continue
            if a in flags or (a.startswith(prefix) and (sub != "tag" or not a.startswith("-n") or a[2:] == "" or a[2:].isdigit())):
                i += 1
                continue
            if a.startswith("-"):
                return False
            words.append(a)
            i += 1
        return not words or bool({"-l", "--list"} & set(rest))
    if sub == "stash":
        return rest[:1] in (["list"], ["show"]) and all(STASH_LIST_SAFE.fullmatch(a) for a in rest[1:])
    if sub == "remote":
        if rest[:1] == ["get-url"]:
            names = [a for a in rest[1:] if a not in ("--push", "--all")]
            return len(names) == 1 and not names[0].startswith("-")
        return all(a in REMOTE_LIST_FLAGS for a in rest)
    return False


# PAIR42: what may come right before a `git` whose list forms are read-only: the start of a command, not an argument of
# xargs, env, find -exec, time... (`echo -D x | xargs git branch` deletes x).
_GIT_LIST_BEFORE = {";", "&", "&&", "|", "||", "|&", "(", "\n"}
_GIT_LISTS_TYPED = [True]  # hook_main: False when the typed command, comments and all, has `$`, a backquote or `<(`/`>(`


# PAIR42: what the output of a list may be piped into: programs that only print part of what they read. Not a shell,
# xargs, tee, sed or awk (`git tag --format=pkill | sh` runs pkill).
_GIT_LIST_PIPE_TO = {"head", "tail", "grep", "egrep", "fgrep", "sort", "uniq", "wc", "cut", "tr", "column", "nl", "cat"}


# PAIR42 review: sort and uniq also write and run: `sort -o F`/`--output=F` and `uniq IN OUT` write a file outside the
# check of writes, `sort --compress-program=P` runs P when its input is large (`git stash show -p | sort -S 1b
# --compress-program=pkill` runs pkill). After them only these options; uniq names no file, sort only files it reads.
_SORT_SHORT_RE = re.compile(r"-[bdfghiMnRrsuVz]+|-[kt].*")
_SORT_LONG = {"--ignore-leading-blanks", "--dictionary-order", "--ignore-case", "--general-numeric-sort",
              "--human-numeric-sort", "--ignore-nonprinting", "--month-sort", "--numeric-sort", "--random-sort",
              "--reverse", "--version-sort", "--stable", "--unique", "--zero-terminated"}
_UNIQ_WORD_RE = re.compile(r"-[cdDiuz]+|-[fsw]\d*|--(?:count|repeated|unique|ignore-case|zero-terminated"
                           r"|(?:skip-fields|skip-chars|check-chars)=\d+)")


def _git_pipe_words_ok(toks, k):
    """PAIR42 review: False when TOKS[K], a program the output of a git list is piped into, is sort or uniq with a word
    that may write a file or run a program (_SORT_SHORT_RE, _SORT_LONG, _UNIQ_WORD_RE); the others take no such word."""
    prog, words = toks[k], []
    for t in toks[k + 1:]:
        if _is_op(t):
            break
        words.append(re.sub(r"[\\'\"]", "", t))  # as bash gives it: `sort '-o' f` is `sort -o f`
    if prog == "sort":
        return all(w in _SORT_LONG or w.startswith("--key=") or w.startswith("--field-separator=")
                   or _SORT_SHORT_RE.fullmatch(w) or not w.startswith("-") for w in words)
    if prog == "uniq":  # a number only as the value of -f, -s or -w (`uniq 5 6` writes the file 6)
        return all(_UNIQ_WORD_RE.fullmatch(w) or (w.isdigit() and i and words[i - 1] in ("-f", "-s", "-w"))
                   for i, w in enumerate(words))
    return True


def _git_words_after(toks, k):
    """PAIR42: the words of git's simple command after toks[K], where a redirection stopped the words the guard took for
    its arguments: bash gives git the words after a redirection's target too (`git tag > f newb` makes the tag newb, as
    does `git tag &> f newb`). None when the command's output is piped into anything but _GIT_LIST_PIPE_TO, or it has a
    here-document or `(`."""
    extra, own = [], True
    while k < len(toks):
        t = toks[k]
        if t in ("|", "|&"):
            if k + 1 >= len(toks) or toks[k + 1] not in _GIT_LIST_PIPE_TO or not _git_pipe_words_ok(toks, k + 1):
                return None
            own, k = False, k + 2
            continue
        if t == "&" and k + 1 < len(toks) and toks[k + 1].startswith(">"):
            k += 1
            continue
        if t in (";", "&", "&&", "||", "\n", ")"):
            return extra
        if t.startswith("<<") or t.startswith("("):
            return None
        if _is_op(t) and set(t) & set("<>"):
            k += 2  # the redirection and its target
            continue
        if own:
            extra.append(t)
        k += 1
    return extra


def _git_lists_text(text):
    """PAIR42: True when TEXT has no `$`, backquote, `<(` or `>(` anywhere (so bash expands nothing in it and runs no
    substitution) and the typed command did not either (_GIT_LISTS_TYPED)."""
    return _GIT_LISTS_TYPED[0] and not re.search(r"[$`]|[<>]\(", text)


def _long_prefix(arg, names, least=3):
    """True when ARG (`--name` or `--name=value`) is one of NAMES or an abbreviation of one (git takes `--rem` for `--remote`)."""
    n = arg.split("=", 1)[0]
    return len(n) >= least and any(x.startswith(n) for x in names)


# Configuration that git reads from the environment. `git archive` runs the program of the config `tar.<format>.command`,
# and `git -c` (refused above) is not the only way to set it: these variables, and any GIT_* assignment in the command that
# could set them (GIT_CONFIG_COUNT/KEY_n/VALUE_n, GIT_CONFIG_PARAMETERS), do the same.
GIT_CONFIG_ENV = ("GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM")
GIT_ASSIGN_RE = re.compile(r"(?<![A-Za-z0-9_])(?:GIT_[A-Za-z0-9_]*\+?=|GIT_CONFIG)")
GIT_HOLE_RE = re.compile(
    r"(?:^|[;&|(\n{'\"`]|\b(?:then|do|else)\b)\s*(?:!\s*)?(?:(?:builtin|command|time)(?:\s+-\w+)*\s+)*(?:(?:source|eval)\b(?![\"'])|\.\s+\S)"
    r"|\benv(?:\s+(?:-[uC]\s+\S+|-\S+|\w+=\S*))*?\s+(?:-\w*S|--split-string)"
    r"|\benv(?:\s+(?:-[uC]\s+\S+|-\S+|\w+=\S*))*\s+[\"']?(?:\$[({\w]|`)"
    r"|\bxargs\b[^;&|\n]*\benv\b"
    r"|\b(?:export|declare|typeset|readonly|local)\s(?:[^;&|\n]*\s)?[\"']?(?:\$[({\w]|`)"
    r"|\b(?:declare|typeset|local)\s+(?:\S+\s+)*?-\w*n"
    r"|BASH_ENV|--rcfile|--init-file|(?<![\w])ENV="
    r"|(?<![^\s=;&|(<\"{])\$'")
# `$NAME=` / `${NAME}=` / `$a$b=`: a name built from a variable. Searched apart from GIT_HOLE_RE because it is the one rule that
# fires on plain text (`echo "$a=$b"`, `python3 -c "print('$x=1')"`): such a match does not count when the simple command that
# holds it starts with a program that only prints, tests or searches (DOLLAR_ASSIGN_TEXT_PROGS), which is not a carrier of
# assignments. Anything else (a program the guard does not know, a wrapper, a quoted nested command) still counts.
GIT_DOLLAR_ASSIGN_RE = re.compile(r"\$[\w{][\w${}]*[\"']?=")
DOLLAR_ASSIGN_TEXT_PROGS = {"echo", "printf", "grep", "egrep", "fgrep", "rg", "python", "python3", "cat", "test", "[", "sed", "awk",
                            "head", "tail", "wc", "sort", "date", "ls"}


COMMAND_START_RE = re.compile(r"[;&|\n]|(?<![^\s;&|(){}$])[({]")  # not the parenthesis of `print(`


def _dollar_assign_hole(text):
    for m in GIT_DOLLAR_ASSIGN_RE.finditer(text):
        start = max([0] + [d.end() for d in COMMAND_START_RE.finditer(text, 0, m.start())])
        words = text[start:m.start()].split()
        while words and VAR_ASSIGN_RE.match(words[0]):
            words = words[1:]
        if not words or os.path.basename(words[0]) not in DOLLAR_ASSIGN_TEXT_PROGS:
            return True
    return False


def _pager_set(command, bare):
    """H2: True when the command names GIT_PAGER or PAGER other than as `NAME=cat` or `NAME=` (no pager). Looked for in the text
    as written (`GIT_PAGER=cat\\;touch x` is the value `cat;touch x`) and without quotes and backslashes (`GIT_"PAGER"=x`)."""
    return any(not PAGER_HARMLESS_RE.match(t, m.end()) for t in (command, bare) for m in PAGER_NAME_RE.finditer(t))


def _git_env_hole(command, bare):
    return bool(GIT_HOLE_RE.search(command) or GIT_HOLE_RE.search(bare) or _dollar_assign_hole(command) or _dollar_assign_hole(bare))


# GIT_ASSIGN_RE is searched in the command without its quotes and backslashes (`G''IT_X=`, `env GIT_"CONFIG_COUNT"=1`): a GIT_
# assignment, or the bare name of a config variable (`read GIT_CONFIG_COUNT`, `printf -v`, `export NAME`, a name in a variable).
# GIT_HOLE_RE: ways to get such a variable in front of `git archive` without writing its name: a name built from a variable
# (`env $V=1`, `export ${a}_$b=1`), a word that is only a substitution after env/export (`env $(cat f)`), `env -S`/--split-string,
# `xargs env`, a file that is read in (`. f`, `source f`, `eval`, BASH_ENV, ENV=, --rcfile, --init-file), ANSI-C quoting.


def _check_archive(rest, env_assigned=False):
    """`git archive` prints a tar or zip stream of a tree: it reads. It may not reach another repository (--remote) or run a
    program: --exec, and the config `tar.<format>.command`, which only the environment can set (`git -c` is refused before
    this): no GIT_* assignment in the command (ENV_ASSIGNED), none of GIT_CONFIG_ENV in this process's environment. The
    file of -o/--output is a write target, which check_write_targets looks at."""
    if env_assigned:
        return ("`git archive` runs the program of a `tar.<format>.command` config, and a GIT_* assignment in this command "
                "(or a way to build or read one: a name from a variable, `env -S`, `.`/`source`/`eval`, BASH_ENV) "
                "may set it; with a GIT_* assignment `git archive` is not read-only")
    for var in GIT_CONFIG_ENV:
        if os.environ.get(var) is not None:
            return ("`git archive` runs the program of a `tar.<format>.command` config, and %s is set in the environment; "
                    "with it `git archive` is not read-only" % var)
    for a in rest:
        if a == "--":
            break
        if a.startswith("--"):
            if _long_prefix(a, ("--remote",)):
                return "`git archive --remote` connects to another repository; workers may not"
            if _long_prefix(a, ("--exec",)):
                return "`git archive --exec` runs a program on the other side; not allowed"
    return None


APPLY_READS = ("--check", "--stat", "--numstat", "--summary")
APPLY_WRITES = ("--apply", "--index", "--cached", "--reject", "--3way", "--intent-to-add", "--build-fake-ancestor")


def _built_by_the_shell(word):
    """True for a word whose option part the shell makes up (`$x`, `${x}`, `$(...)`, a backtick, `$@`): it can turn into
    `--apply` after the guard has looked at it. `$NAME/path` (a file under a variable) and `--option=$x` are values, not options."""
    head = word.lstrip("\"'").split("=", 1)[0]  # the lexer may leave the quote on
    if "$" not in head and "`" not in head:
        return False
    return head.startswith("-") or not re.fullmatch(r"\$\{?[A-Za-z_][A-Za-z0-9_]*\}?[\"']?/[^$`]*", head)


def _check_apply(rest):
    """`git apply` only reads when it is asked to check or to describe the patch and nothing else: one of
    --check/--stat/--numstat/--summary, and none of --apply, --index, --cached, --reject, -3/--3way (abbreviations too),
    and no option word that the shell builds (`git apply --check $x`, with x=--apply, writes). After `--` come file names."""
    reads = False
    for a in rest:
        if a == "--":
            break
        if _built_by_the_shell(a):
            reads = False
            break
        if a.startswith("--"):
            if a in APPLY_READS:
                reads = True
            elif _long_prefix(a, APPLY_WRITES):
                reads = False
                break
        elif a.startswith("-") and a != "-" and not a.startswith(("-p", "-C")):
            if "3" in a[1:]:
                reads = False
                break
    if reads:
        return None
    return ("`git apply` changes the working tree or the index unless it only checks (--check, --stat, --numstat or --summary, "
            "without --apply, --index, --cached, --reject or -3, and with no option made up by the shell such as `$x`; "
            "for a patch file kept in a variable write `git apply --check -- \"$P\"`). "
            "Workers must not run git write commands; the human reviews and commits.")


# `git apply` (without --check) writes the files of the patch under the current folder. In a git repository that changes the
# worktree or, with --index/--cached, the index, and workers do not do that. In a copy that is NOT in any repository
# (`git archive | tar -x` into the lane's own folder: the replay of a patch that the task asks for) it writes plain files under
# the cwd, like `patch -p1`: it is then the same as writing to the cwd, which the write check looks at. That holds only when
#   - the command is a plain sequence (`;` `&&` `||` and newlines; no ( ), { }, pipe, &, backtick, loop, function, if, eval),
#     so that the `cd` steps we follow are the ones the shell takes, and no `cd` is followed by `||` (it may fail);
#   - the folder the guard tracks is known (literal path, or a certain variable), neither it nor any parent holds a .git
#     (file or folder) or looks like a bare repository, and it is a place the worker may write (check_edit_path);
#   - `git apply` is the plain program (no `git -C`, no GIT_* in the command, none of GIT_REPO_ENV in the environment) and has
#     only the options of APPLY_SCRATCH_FLAGS: no --index, --cached, -3, --reject, --directory, --unsafe-paths, nothing unknown.
# Each `git apply ARGS` is judged by its exact words: the same words at two places are safe only when both are.
# the environment variables that move git to another repository, index or object store (what a harness sets for its own use,
# like an editor, does not matter here)
GIT_REPO_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR", "GIT_NAMESPACE",
                "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_PREFIX", "GIT_IMPLICIT_WORK_TREE", "GIT_CEILING_DIRECTORIES")
APPLY_SCRATCH_FLAGS = {"--check", "--stat", "--numstat", "--summary", "--apply", "-v", "--verbose", "-q", "--quiet", "-R",
                       "--reverse", "-z", "--ignore-space-change", "--ignore-whitespace", "--inaccurate-eof", "--recount",
                       "--no-add", "-"}
# what may run before a `git apply` that is trusted: nothing else can make a link or a repository appear under the folder, or change
# what `cd` or `git` mean (alias, builtin, command, ln, cp, tar, a script ...); an assignment of CDPATH, PATH, HOME and the like
# also ends the trust (SCRATCH_ENV_NAMES)
SCRATCH_OK_COMMANDS = {"cd", "git", "echo", "printf", "true", "false", ":", "test", "[", "ls", "cat", "diff", "wc", "grep", "head",
                       "tail", "pwd", "mkdir", "rm", "date", "sleep"}
SCRATCH_ENV_NAMES = re.compile(r"^(?:CDPATH|PATH|HOME|OLDPWD|PWD|IFS|ENV|BASH_ENV|SHELLOPTS|BASHOPTS|GIT_\w*)=")
APPLY_SCRATCH_PREFIX = ("--whitespace=", "--exclude=", "--include=")
SEQUENCE_BREAKERS = {"(", ")", "|", "&", "|&", ";;", "$", "{", "}", "if", "then", "else", "elif", "fi", "for", "while", "until",
                     "do", "done", "case", "esac", "select", "function", "eval", "source", ".", "exec", "pushd", "popd", "coproc"}


def _apply_args_ok(args):
    for a in args[1:]:
        if a == "--":
            return True
        if a in APPLY_SCRATCH_FLAGS or a.startswith(APPLY_SCRATCH_PREFIX) or re.fullmatch(r"-[pC]\d+", a):
            continue
        if a.startswith("-"):
            return False
    return True


def _in_git_repository(path):
    """True when PATH or a parent holds a .git (file or folder) or is a bare repository (HEAD and objects/)."""
    d = _real(path)
    while True:
        g = os.path.join(d, ".git")
        if os.path.lexists(g) or (os.path.isdir(os.path.join(d, "objects")) and os.path.exists(os.path.join(d, "HEAD"))):
            return True
        parent = os.path.dirname(d)
        if parent == d:
            return False
        d = parent


TAR_UNPACK_LONG = ("--no-same-owner", "--no-same-permissions")


def _archive_stage(words):
    """G4: WORDS are `git [-C DIR] archive ...` that only prints the tar stream (read-only, no -o, no redirection)."""
    return (bool(words) and words[0] == "git" and not any(set(w) <= set("<>&|") for w in words)
            and "archive" in words and check_git_args(words[1:]) is None and not _git_archive_output(words)
            and words[1:words.index("archive")] in ([], ["-C", words[2] if len(words) > 2 else ""])
            and _archive_opts_plain(words[words.index("archive") + 1:]))


def _archive_opts_plain(rest):
    """Only the options that cannot put a file the tree does not have into the stream (--add-file, --add-virtual-file
    could add a `.git` that makes the unpacked copy a repository; --prefix moves it)."""
    for a in rest:
        if a == "--":
            return True
        if a.startswith("-") and a not in ("--format=tar", "-v", "--verbose"):
            return False
    return True


def _untar_dir(words):
    """G4: the folder of `tar -x [-f -] -C DIR` (DIR literal), the only form trusted after `git archive |`; None otherwise."""
    if not words or words[0] != "tar" or any(set(w) <= set("<>&|") for w in words):
        return None
    for w in words[1:]:
        if w.startswith("--") and w not in TAR_UNPACK_LONG and not w.startswith("--directory="):
            return None
        if w.startswith("-") and not w.startswith("--") and w != "-" and not re.fullmatch(r"-[xCfvpm]+", w):
            return None
    if not any(w.startswith("-") and not w.startswith("--") and "x" in w for w in words[1:]):
        return None
    for k, w in enumerate(words[1:], 1):  # -f: only `-f -` (the stream of `git archive`); `-f FILE` unpacks a tar that may
        if w.startswith("-") and not w.startswith("--") and "f" in w and not (  # hold a .git (gitdir, core.worktree)
                w.endswith("f") and "C" not in w and k + 1 < len(words) and words[k + 1] == "-"):
            return None
    targets = _tar_targets(words)
    if len(targets) != 1 or set(targets[0]) & VAR_VALUE_BAD or not targets[0] or targets[0] == ".":
        return None
    return targets[0]


def scratch_applies(command, root, allowed, cwd):
    """The set of `git apply` argument tuples (the words after `git`) that the command runs only in a scratch copy: see above."""
    if "`" in command or GIT_ASSIGN_RE.search(command) or any(k in os.environ for k in GIT_REPO_ENV):
        return set()
    resolved = command if may_reset_variables(command) else resolve_variables(command, cwd or root)  # PAIR40 H5
    text = _strip_heredocs(resolved) if resolved is command else resolved
    lex = shlex.shlex(FD_REDIRECT_RE.sub(" ", text.replace("\n", " ; ")), posix=True, punctuation_chars=";&|()<>")
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        toks = list(lex)
    except ValueError:
        return set()
    seq, cur = [], []  # [(words, separator after)]
    for t in toks:
        if t in (";", "&&", "||"):
            seq.append((cur, t))
            cur = []
        elif t == "|" and "|" not in cur and _archive_stage(cur):
            cur.append(t)  # G4: `git archive ... | tar -x -C DIR`, checked below as one step
        elif t in SEQUENCE_BREAKERS and (not cur or t in "()|&$|&;;"):
            return set()
        else:
            cur.append(t)
    seq.append((cur, ";"))
    here, table, tainted, unpacked = cwd or root, {}, False, []
    for words, sep in seq:
        if not words:
            continue
        if "|" in words:
            p = words.index("|")
            d = _untar_dir(words[p + 1:])
            if d is None or (here is None and not os.path.isabs(d)):
                tainted = True
            else:
                unpacked.append(os.path.normpath(os.path.join(here or "/", d)))
            continue
        if words[0] in SEQUENCE_BREAKERS or SCRATCH_ENV_NAMES.match(words[0]) or re.search(r"\bCDPATH\b", words[0]):
            return set()
        if not re.match(r"^[A-Za-z_]\w*=", words[0]) and words[0] not in SCRATCH_OK_COMMANDS:
            tainted = True  # a program that may create a link, a .git or an alias: no `git apply` after it is trusted
        ops = [k for k, w in enumerate(words) if w and set(w) <= set("<>&|") ]
        plain = words[:ops[0]] if ops else words
        if plain[0] == "cd":
            operands = [w for w in plain[1:] if w != "--"]
            d = operands[0] if len(operands) == 1 else "~" if not operands else None
            if d is None or d == "-" or "$" in d or sep == "||" or CD_UNTRACKED(d, command):
                here = None
            elif here is not None or os.path.isabs(os.path.expanduser(d)):
                here = os.path.join(here or "/", os.path.expanduser(d))
            if here is not None and unpacked and (".." in d.split("/") or any(
                    _under(os.path.normpath(here), u) and os.path.normpath(here) != u for u in unpacked)):
                here = None  # below an unpacked tree: the archive may hold a symbolic link (G4)
        elif plain[0] == "git" and plain[1:2] == ["apply"]:
            redirects_ok = all(words[k] == "<" or (words[k] == ">&" and k + 1 < len(words) and (words[k + 1].isdigit() or words[k + 1] == "-"))
                               for k in ops)
            safe = (not tainted and redirects_ok and _apply_args_ok(plain[1:]) and here is not None and not _in_git_repository(here)
                    and not check_edit_path(here, root, allowed, here))
            key = tuple(plain[1:])
            table[key] = table.get(key, True) and safe
    return {k for k, ok in table.items() if ok}


# ---------------------------------------------------------------- Bash command text check

def _tokens(command):
    lex = shlex.shlex(command, posix=True, punctuation_chars=";&|()<>")
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        return list(lex)
    except ValueError:
        # Unbalanced quotes etc. Fall back to a rough split so we still look for git.
        return command.replace("`", " ").replace("$(", " ( ").split()


def _clean(tok):
    return tok.strip("`'\"").lstrip("$").strip("({")


def touches_dot_git(tok):
    t = _clean(tok).rstrip("/")
    return (t == ".git" or t.startswith(".git/") or t.endswith("/.git") or "/.git/" in t)


WRITERS = {"rm", "mv", "cp", "chmod", "chown", "ln", "touch", "truncate", "tee", "dd",
           "install", "rsync", "sed", "perl", "unlink", "rmdir", "mkdir", "shred"}
# `.git` as a word that does not touch .git (G2): the value of an exclude option of these programs, and an operand of a program
# that only reads. Not inside a command substitution (`cp x $(ls -d .git)/y`: the output names .git for a writer).
DOT_GIT_EXCLUDERS = {"diff", "tar", "gtar", "bsdtar", "rsync", "grep", "egrep", "fgrep"}
DOT_GIT_EXCLUDE_OPTS = ("--exclude=", "--exclude-dir=")
DOT_GIT_READERS = {"cat", "ls", "head", "tail", "stat", "find", "sed", "wc", "file"}
FIND_ACTIONS = {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"}


SED_READ_OPTS = {"-n", "--quiet", "--silent", "-E", "-r", "--regexp-extended", "-z", "--null-data", "-s", "--separate",
                 "-u", "--unbuffered", "--posix", "--debug"}


def _sed_reads(words):
    """True when `sed WORDS` surely only prints: no option outside SED_READ_OPTS and -e (so no -i, --in-place or any
    abbreviation of it, no -f script file), and a script without the commands that write a file or run one (`w`, `W`, `e`,
    the w/e flags of `s`). Anything the small reader below does not understand counts as a write (fail closed)."""
    scripts, i, explicit = [], 1, False
    while i < len(words):
        w = words[i]
        if w in ("-e", "--expression"):
            explicit = True
            scripts.append(words[i + 1] if i + 1 < len(words) else "")
            i += 2
            continue
        if w.startswith("--expression="):
            explicit = True
            scripts.append(w.split("=", 1)[1])
        elif w.startswith("-") and w != "-" and w not in SED_READ_OPTS:
            return False
        i += 1
    if not explicit:
        scripts = [w for w in words[1:] if not w.startswith("-")][:1]
    return bool(scripts) and all(_sed_script_reads(sc) for sc in scripts)


SED_SIMPLE = set("pdnNqQl=gGhHxzPDF{}")


def _sed_script_reads(sc):
    ok, files, runs = _sed_scan(sc)
    return ok and not files and not runs


def _sed_scan(sc, joined=False):
    """(OK, FILES, RUNS) of one sed script: OK is False when the small reader does not understand it; FILES the files of the
    `w`/`W` commands and of the w flag of `s` (to the end of the line); RUNS when it has the `e` command or the e flag of `s`
    (H3). JOINED: the newlines of the command were turned into ` ; ` (write_targets): that ends a line here too."""
    i, n = 0, len(sc)

    def eol(i):  # the index of the end of the line that holds i
        while i < n and sc[i] != "\n" and not (joined and sc.startswith(" ; ", i)):
            i += 1
        return i

    def regex(i, d):  # i is just after the delimiter: the index after the closing one, or None
        while i < n:
            if sc[i] == "\\":
                i += 2
            elif sc[i] == d:
                return i + 1
            elif sc[i] == "\n":
                return None
            else:
                i += 1
        return None
    files, runs = [], False
    while i < n:
        c = sc[i]
        if c in " \t\n;":
            i += 1
            continue
        while i < n and (sc[i].isdigit() or sc[i] in "$,!~+ "):  # an address
            i += 1
        if i < n and sc[i] in "/\\":
            d = sc[i + 1] if sc[i] == "\\" and i + 1 < n else "/"
            i = regex(i + (2 if sc[i] == "\\" else 1), d)
            if i is None:
                return False, files, runs
            while i < n and sc[i] in "IM,!$0123456789~+ ":
                i += 1
            continue  # a second address or the command follows
        if i >= n:
            break
        c = sc[i]
        i += 1
        if c in SED_SIMPLE:
            continue
        if c in "sy":
            if i >= n or sc[i] in "\\\n":
                return False, files, runs
            d = sc[i]
            i = regex(i + 1, d)
            i = regex(i, d) if i is not None else None
            if i is None:
                return False, files, runs
            flags = ""
            while i < n and sc[i] not in ";\n}" and not (joined and sc.startswith(" ; ", i)):
                if c == "s" and sc[i] == "w":  # the w flag: the file name is the rest of the line
                    j = eol(i + 1)
                    files.append(sc[i + 1:j].strip())
                    i = j
                    break
                flags += sc[i]
                i += 1
            if c == "s" and "e" in flags:
                runs = True
            elif c == "s" and set(flags) - set("gpiImM0123456789 \t"):
                return False, files, runs
            continue
        if c in "wW":
            j = eol(i)
            files.append(sc[i:j].strip())
            i = j
            continue
        if c == "e":  # runs the rest of the line, or the pattern space, as a command
            runs = True
            i = eol(i)
            continue
        if c in "aicrR#":  # text, a file to read or a comment: the rest of the line
            i = eol(i)
            continue
        if c in "btT:":  # a label: to `;` or the end of the line (GNU)
            while i < n and sc[i] not in ";\n" and not (joined and sc.startswith(" ; ", i)):
                i += 1
            continue
        return False, files, runs  # v and anything unknown
    return True, files, runs


def _sed_scripts(words):
    """The scripts of `sed WORDS`, or None when sed reads one from a file (-f/--file) the guard cannot see."""
    scripts, i, explicit, operands = [], 1, False, []
    while i < len(words):
        w = words[i]
        if w == "--":  # the end of the options: the rest are the script (when no -e) and files, `--sandbox` too
            operands += words[i + 1:]
            break
        if w in ("--expression", "-e"):
            explicit = True
            scripts.append(words[i + 1] if i + 1 < len(words) else "")
            i += 2
            continue
        name, eq, val = w.partition("=")
        if w.startswith("--") and len(name) >= 3 and "--expression".startswith(name):  # GNU takes `--e` for --expression
            explicit = True
            if eq:
                scripts.append(val)
            else:
                scripts.append(words[i + 1] if i + 1 < len(words) else "")
                i += 1
        elif w.startswith("--") and len(name) >= 4 and "--file".startswith(name):
            return None
        elif w in ("-l", "--line-length") or (w.startswith("--") and not eq and len(name) >= 3
                                                and "--line-length".startswith(name)):
            i += 1  # `-l N` / `--line-length N` / `--l N`: N is not the script
        elif w.startswith("-") and not w.startswith("--") and len(w) > 1:
            for k, ch in enumerate(w[1:], 1):  # a cluster: -ne SCRIPT, -nf FILE, -i.bak (the rest is the suffix)
                if ch == "f":
                    return None
                if ch == "e":
                    explicit = True
                    rest = w[k + 1:]
                    if rest:
                        scripts.append(rest)
                    else:
                        scripts.append(words[i + 1] if i + 1 < len(words) else "")
                        i += 1
                    break
                if ch == "l" and not w[k + 1:]:  # `-nl N`: N is the line length, not the script
                    i += 1
                if ch in "il":
                    break
        elif not w.startswith("-"):
            operands.append(w)
        i += 1
    if not explicit:
        scripts = operands[:1]
    return scripts


def _sed_writes(words, joined=False):
    """(FILES, RUNS, KNOWN) of `sed WORDS`: the files its scripts write, whether one runs a program, and False when a script
    is read from a file or not understood (H3). `--sandbox` turns w, e and r off."""
    if "--sandbox" in (words[:words.index("--")] if "--" in words else words):  # after `--` it is a file name
        return [], False, True
    scripts = _sed_scripts(words)
    if scripts is None:
        return [], False, False
    files, runs, known = [], False, True
    for sc in scripts:
        ok, f, r = _sed_scan(sc, joined)
        files += f
        runs = runs or r
        known = known and ok
    return files, runs, known


def _segment(toks, idx):
    """The words of the simple command that holds toks[idx] (between the shell operators around it)."""
    a = idx
    while a > 0 and not _is_op(toks[a - 1]):
        a -= 1
    b = idx
    while b < len(toks) and not _is_op(toks[b]):
        b += 1
    return toks[a:b]


def _dot_git_word_reads(toks, idx, in_substitution):
    """True when the word toks[idx], which names .git, does not make the command touch .git: it is the value of an exclude
    option (`diff -x .git`, `tar --exclude=.git`, `rsync --exclude .git`, `grep --exclude-dir=.git`), or an operand of a
    program that only reads it (cat, ls, head, tail, stat, wc, file, find without an action, sed without -i), outside a
    command substitution. A redirection into .git is refused before this, and a write to a path in .git by the write check."""
    raw = toks[idx]
    if in_substitution or "`" in raw:
        return False
    seg = _segment(toks, idx)
    start = idx
    while start > 0 and not _is_op(toks[start - 1]):
        start -= 1
    words = _strip_prefix(seg)
    k = idx - start - (len(seg) - len(words))  # the place of toks[idx] in WORDS
    if not words or k < 1:
        return False
    prog = os.path.basename(_clean(words[0]))
    prev = words[k - 1]
    if prog in DOT_GIT_EXCLUDERS:
        if raw.startswith(DOT_GIT_EXCLUDE_OPTS) and _clean(raw.split("=", 1)[1]).rstrip("/") == ".git":
            return True
        # the value in the next word: not for rsync, where an earlier option may take `--exclude` as its own value and
        # make `.git/...` the destination (`rsync -a src -e --exclude .git/hooks/`)
        if prog != "rsync" and _clean(raw).rstrip("/") == ".git" and (
                prev in ("--exclude", "--exclude-dir") or (prog == "diff" and prev == "-x")):
            return True
    if prog in DOT_GIT_READERS:
        if prog == "find" and any(w in FIND_ACTIONS for w in words):
            return False
        if prog == "sed" and not _sed_reads(words):
            return False
        return True
    return False
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "eval"}


def _is_op(tok):
    return tok in SHELL_OPS or tok.startswith(("|", "&", ";", ">", "<"))


HEREDOC_START_V110 = re.compile(r"<<(-?)[ \t]*(['\"]?)\\?([A-Za-z_][A-Za-z0-9_]*)\2")  # as in 1.1.0: `<<E-1` is read as E
HEREDOC_START_WORD = re.compile(r"<<(-?)[ \t]*(['\"]?)\\?([A-Za-z_][A-Za-z0-9_]*)\2(?=$|[ \t;&|<>)])")  # `<<E-1`: not E
_HEREDOC_START = [HEREDOC_START_V110]  # what _line_heredocs reads; _whole_word_delimiters() swaps it for one 1.1.1 check


@contextlib.contextmanager
def _whole_word_delimiters():
    """Inside: a here-document delimiter is a whole word (`<<E-1` has no plain delimiter, so no body is skipped). 1.1.0 read
    `<<E-1` as `<<E`, and the body it skipped went on to the end (`cat <<E-1`, `E-1`, then `pkill x` was not read). The
    1.1.0 checks keep 1.1.0's reading; hook_main runs them once more inside this, only to refuse more (PAIR39)."""
    before = _HEREDOC_START[0]  # it may be entered again for a script on disk (check_existing_scripts) inside hook_main's pass
    _HEREDOC_START[0] = HEREDOC_START_WORD
    try:
        yield
    finally:
        _HEREDOC_START[0] = before


def _odd_delimiter(command):
    """True when a here-document delimiter is read differently by the two: a word goes on after it (`<<E-1`)."""
    return any(HEREDOC_START_V110.match(command, m.start()) and not HEREDOC_START_WORD.match(command, m.start())
               for m in re.finditer("<<", command))


def _line_heredocs(line):
    """[(dash, delimiter, quoted)] for the here-documents that start on this line: `<<` outside quotes (not `<<<`), then the
    delimiter word; QUOTED when it is 'E', "E" or \\E (then the body is not expanded: no $(...) or backticks run in it)."""
    out, i, n, q = [], 0, len(line), ""
    while i < n:
        c = line[i]
        if q:
            if c == "\\" and q == '"':
                i += 1
            elif c == q:
                q = ""
        elif c == "\\":
            i += 1
        elif c in "'\"":
            q = c
        elif line.startswith("<<", i) and not line.startswith("<<<", i) and (i == 0 or line[i - 1] != "<"):
            m = _HEREDOC_START[0].match(line, i)
            if m:
                out.append((m.group(1), m.group(3), bool(m.group(2)) or line[m.start(3) - 1] == "\\"))
                i = m.end() - 1
        i += 1
    return out


SHELL_FED = SHELLS | {"ssh", "source", ".", "su", "busybox", "rsh", "telnet", "at", "batch", "make", "gmake", "xargs", "parallel",
                      "expect", "tclsh", "watch", "script"}
DATA_PROGS = {"git", "python", "python3", "pypy", "pypy3", "perl", "ruby", "node", "cat", "tee", "patch", "jq", "wc", "sort", "tr",
              "head", "tail", "grep", "diff", "cmp", "base64", "sha256sum", "md5sum"}
SINKS = {"tail", "head", "wc", "tee", "cat", "grep", "sort", "uniq", "cut", "tr", "nl", "less", "column", "cmp", "diff"}


def _stage_words(toks, k):
    """The words of the pipeline stage that has toks[k] (the `<<`) in it, before it; and the first words of the later stages."""
    ops = ("|", "|&", "&&", "||", ";", "&", "(", ")", "{")
    j = k
    while j > 0 and toks[j - 1] not in ops:
        j -= 1
    before = toks[j:k]
    later, m, first = [], k, False
    while m < len(toks) and toks[m] not in ("&&", "||", ";", "&", ")"):
        if toks[m] in ("|", "|&"):
            first = True
        elif first and not VAR_ASSIGN_RE.match(toks[m]):
            later.append(toks[m])
            first = False
        m += 1
    return before, later
GROUP_ENDS = {"done", "fi", "esac", "}", ")"}


def _body_is_data(line):
    """True when the here-document bodies that start on this line go to a program that is not a shell: the line names no shell
    (bash sh zsh dash ksh fish eval ssh source ...), is not a group redirected as a whole (`done <<'E'`, `} <<'E'`), and does
    not continue (a pipe or && at the end: the program that reads the output is on a later line)."""
    try:
        lex = shlex.shlex(line, posix=True, punctuation_chars=";&|()<>")
        lex.whitespace_split = True
        lex.commenters = ""
        toks = list(lex)
    except ValueError:
        return False  # unbalanced quotes, a trailing backslash: cannot tell
    if not toks or toks[-1] in ("|", "|&", "&&", "||", "&", ";", "(", "{"):
        return False
    for k, t in enumerate(toks):
        if t.startswith("#"):
            return False  # a comment: the here-document marker in it is not one
        if os.path.basename(_clean(t)) in SHELL_FED:
            return False
        if t.startswith("<<") and k and (toks[k - 1] in GROUP_ENDS or toks[k - 1].endswith(")")):
            return False
    k0 = next((k for k, t in enumerate(toks) if t.startswith("<<")), None)
    if k0 is None:
        return False
    before, later = _stage_words(toks, k0)
    words = [w for w in before if not VAR_ASSIGN_RE.match(w)]
    if not any(re.sub(r"[0-9.]+$", "", os.path.basename(w)) in DATA_PROGS or os.path.basename(w) in DATA_PROGS for w in words):
        return False  # a program that is not known to read its input as data (a variable, a script, make, at, ...)
    if any(os.path.basename(w) not in SINKS for w in later):
        return False  # what the data goes on to: `| while read l; do $l; done`
    return True


def _strip_data_heredocs(command):
    """The command without the bodies of the here-documents that are data: a QUOTED delimiter (<<'E', <<"E", <<-'E') and a
    program that is not a shell (python3 - <<'E'). The git check reads shell words; the python in such a body has git in it
    as text. Anything else stays: an unquoted delimiter (the body expands $(...) and backticks, which run) and a body that a
    shell reads. The write-target check drops every body (_strip_heredocs); that is a separate, older rule."""
    lines, out, i = command.split("\n"), [], 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        i += 1
        docs = _line_heredocs(line)
        try:
            shlex.split("\n".join(out[:-1]), posix=True) if len(out) > 1 else None
        except ValueError:
            docs = []  # an earlier line has a quote that is still open: this line is inside a string
        data = bool(docs) and _body_is_data(line)
        for dash, word, quoted in docs:
            body = []
            while i < len(lines):
                body.append(lines[i])
                i += 1
                if (body[-1].lstrip("\t") if dash else body[-1]) == word:
                    break
            if not (data and quoted):
                out.extend(body)
    return "\n".join(out)


def check_command(command, depth=0, git_env=False, apply_ok=None, pager=False, via=0, scratch=None):
    """Return None if the shell command is allowed, else a reason. GIT_ENV: the whole command has a GIT_* assignment (set at
    depth 0, passed on to the strings that are shell code). VIA: how many scripts written by here-documents this check is
    inside (see _written_scripts). SCRATCH: BODY -> the apply_ok of a script body (a `git apply` in a scratch copy is allowed in
    a script as it is when typed)."""
    reason = _check_command(command, depth, git_env, apply_ok, pager)
    if reason or depth:
        return reason
    return _written_scripts(_join_continuations(command), via, scratch)


def _check_command(command, depth, git_env, apply_ok, pager):
    if depth > TEXT_LIMIT_DEPTH:
        return "command nesting too deep to check"
    lists_text = depth == 0 and _git_lists_text(command)  # PAIR42: before here-document bodies are dropped
    if depth == 0:  # a nested string (sh -c "...") has lost the words around it that say who reads its here-documents
        command = _strip_data_heredocs(_join_continuations(command))
        bare = re.sub(r"[\\'\"]", "", command)  # `sou''rce f`, `B"ASH_ENV=f"`: the keywords hide behind quotes too
        git_env = bool(GIT_ASSIGN_RE.search(bare) or _git_env_hole(command, bare))
        pager = _pager_set(command, bare)
    toks = _tokens(command)
    programs = set()
    dot_git = False
    at_start = True
    prev = ""
    subs, subst_depth, backticks = [], 0, 0  # inside $( ), <( ), >( ) or backticks: the output is used by another command
    for idx, raw in enumerate(toks):
        tok = _clean(raw)
        base = os.path.basename(tok)
        if at_start and not _is_op(raw) and "=" not in raw.split("/")[0]:
            if base == "sed":  # H3: `w FILE` / `s///w FILE` into .git, and `e` (runs a program)
                files, runs, _ = _sed_writes(_strip_prefix(_segment(toks, idx)))
                if runs:
                    return "sed's e command (or the e flag of s) runs a program; not allowed"
                if any(touches_dot_git(f) for f in files):
                    return "commands may not write into the .git directory"
            if base != "sed" or not _sed_reads(_strip_prefix(_segment(toks, idx))):
                programs.add(base)  # sed counts as a writer unless it surely only prints (_sed_reads)
            at_start = False
        if _is_op(raw):
            at_start = True
            if raw.startswith(">") and idx + 1 < len(toks) and touches_dot_git(toks[idx + 1]):
                return "commands may not write into the .git directory"
        # `grep -n "git(" f`: a word that only has git in it with a parenthesis or brace glued on is text, not the command
        # (a real command is a separate word: `(git x)`, `$(git x)` and `{ git x; }` are split by the lexer)
        text_word = raw.strip("`'\"")[:1] in ("(", "{") or raw.strip("`'\"")[-1:] in ("(", "{")
        dashed = base.startswith("git-") and base[4:] in GIT_DASHED and not text_word
        if (base in GIT_NAMES or dashed) and not text_word:
            args = [base[4:]] if dashed else []
            for nxt in toks[idx + 1:]:
                if _is_op(nxt):
                    break
                args.append(_clean(nxt) if nxt.startswith("`") else nxt.rstrip("`"))
            lists_ok = (lists_text and not git_env and not pager and not dashed and raw == "git" and not subst_depth
                        and not backticks and (idx == 0 or toks[idx - 1] in _GIT_LIST_BEFORE)
                        and _git_words_after(toks, idx + 1 + len(args)) is not None)
            if lists_ok:  # with the words after a redirection: they are git's too (only more refusals for other forms)
                args = args + _git_words_after(toks, idx + 1 + len(args))
            reason = check_git_args(args, git_env, lists_ok)
            if not reason and pager:
                reason = ("this command sets GIT_PAGER or PAGER: git runs that program, so no git command is read-only here "
                          "(GIT_PAGER=cat, or --no-pager, is fine)")
            if reason and apply_ok and depth == 0 and not git_env and not dashed and args[:1] == ["apply"] and tuple(args) in apply_ok():
                reason = None  # a `git apply` in a scratch copy that is no git repository (scratch_applies)
            if reason:
                return reason
        elif base in GH_NAMES and not text_word:
            return "`%s` talks to GitHub on your behalf; workers may not use it" % base
        elif touches_dot_git(raw) and not _dot_git_word_reads(toks, idx, subst_depth or backticks):
            dot_git = True
        if raw == "(":
            subs.append(prev.endswith(("$", "<", ">")))
            subst_depth += subs[-1]
        elif raw == ")" and subs:
            subst_depth -= subs.pop()
        backticks ^= raw.count("`") % 2
        # Strings that are themselves shell code: sh -c "...", python -c "...", eval "...",
        # backticks, $(...). Plain quoted text (e.g. grep "git push" README) is not re-parsed.
        runs_code = (
            (prev.startswith("-") and prev.endswith("c") and len(prev) <= 4)
            or os.path.basename(_clean(prev)) in SHELLS
            or (prev.startswith("-") and not prev.startswith("--") and prev.endswith("S") and len(prev) <= 4)  # env -S 'cmd'
            or prev.startswith("--split-str") or raw.startswith(("--split-str", "-S"))
            or "`" in raw or "$(" in raw or prev == "("
        )
        if runs_code and " " in raw and not _is_op(raw):
            reason = check_command(raw.replace("`", " ").replace("$(", " ( "), depth + 1, git_env, pager=pager)
            if reason:
                return reason
        prev = raw
    if dot_git:
        risky = programs & WRITERS or (
            "find" in programs and any(t in FIND_ACTIONS for t in toks))
        if risky:
            return "commands that modify files may not touch the .git directory"
    return None


# ---------------------------------------------------------------- scripts the worker writes and runs (PAIR24 guardscript)
# G1: one command writes a file with a here-document and then a shell runs it: the body is checked like a typed command.
# G2: a shell runs a file that already exists: see check_existing_scripts. Not read, on purpose: `python3 x.py`, `node x.js`,
# make, and any other program that runs a command (the module docstring lists them).
SCRIPT_SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
SCRIPT_MAX_BYTES = 16 * 1024
SCRIPT_MAX_LINES = 300  # check_command is quadratic in the lines of a text (800 lines: 20 s): a longer script is not read
SCRIPT_DEPTH = 3
_RUN_PREFIX = {"exec", "command", "time", "nohup", "builtin", "env", "nice"}
_SHELL_OPT_VALUE = {"-o", "-O", "--rcfile", "--init-file"}
_STILL_START = {"if", "then", "else", "elif", "while", "until", "do", "{", "!"}


def _runs_of_scripts(command):
    """[(file word, BY_SHELL)] for the files that this command runs (text, here-document bodies dropped): `bash F`, `sh -e F`,
    `. F`, `source F` (BY_SHELL: a shell reads F whatever its first line says), `./F`, `/opt/x/F` (run as a program: its `#!`
    line says what reads it, see _read_by_a_shell). Not `bash -c STRING`, not `bash -n F` (parse only). Words with $, `, *
    or ? are skipped."""
    toks = _tokens(_strip_heredocs(command).replace("\n", " ; "))
    out, start = [], True
    k = 0
    while k < len(toks):
        raw = toks[k]
        if raw.startswith(("<", ">")) and raw not in ("<(", ">("):  # a redirection: its file is not a program
            k += 2
            continue
        if _is_op(raw):
            start = True
            k += 1
            continue
        if not start:
            k += 1
            continue
        if os.path.basename(raw) in ("timeout", "nice"):  # PAIR40 H4: their options and timeout's duration
            k += 1
            while k < len(toks) and toks[k].startswith("-") and not _is_op(toks[k]):
                k += 2 if toks[k] in ("-n", "--adjustment", "-s", "--signal", "-k", "--kill-after") else 1
            if os.path.basename(raw) == "timeout" and k < len(toks) and not _is_op(toks[k]):
                k += 1
            continue
        if VAR_ASSIGN_RE.match(raw) or os.path.basename(raw) in _RUN_PREFIX:
            k += 1
            # PAIR42: and their options (`time -p bash f`, `command -p sh f`, `env -i bash f`), which only reads more
            while os.path.basename(raw) in _RUN_PREFIX and k < len(toks) and toks[k].startswith("-") and not _is_op(toks[k]):
                k += 1
            continue
        if raw in _STILL_START:  # PAIR42: `if bash f; then`, `{ bash f; }`, `! bash f`: the next word is a command too
            k += 1
            continue
        start = False
        base = os.path.basename(raw)
        word, by_shell = None, True
        if base in SCRIPT_SHELLS:
            j = k + 1
            while j < len(toks) and not _is_op(toks[j]):
                a = toks[j]
                if a == "--":
                    j += 1
                    break
                if a in ("-c", "-n") or (a.startswith("-") and not a.startswith("--") and ("c" in a or "n" in a)):
                    break
                if a.startswith("-"):
                    j += 2 if a in _SHELL_OPT_VALUE else 1
                    continue
                break
            else:
                j = len(toks)
            if j < len(toks) and not _is_op(toks[j]) and not (toks[j].startswith("-") and toks[j] != "--"):
                word = toks[j]
        elif raw in (".", "source"):
            if k + 1 < len(toks) and not _is_op(toks[k + 1]):
                word = toks[k + 1]
        elif "/" in raw:
            word, by_shell = raw, False
        if word and not re.search(r"[$`*?\[\]{}~]", word):
            out.append((word, by_shell))
        k += 1
    return out


def _heredoc_files(command):
    """{normalised path: body} for the files that `cat > F <<'E'`, `cat >> F <<E` and `tee [-a] F <<E` write in this command
    (a later write replaces an earlier one; `>>` and `tee -a` add). A target with $, `, * or ? in it is skipped."""
    lines, files, i = command.split("\n"), {}, 0
    while i < len(lines):
        line = lines[i]
        i += 1
        docs = _line_heredocs(line)
        bodies = []
        for dash, word, _quoted in docs:
            body = []
            while i < len(lines):
                if (lines[i].lstrip("\t") if dash else lines[i]) == word:
                    i += 1
                    break
                body.append(lines[i])
                i += 1
            bodies.append("\n".join(body))
        if not docs:
            continue
        toks = _tokens(line)
        progs, targets, append, start = set(), [], False, True
        for k, t in enumerate(toks):
            if _is_op(t):
                if t in (">", ">>") and k + 1 < len(toks) and not _is_op(toks[k + 1]):
                    targets.append(toks[k + 1])
                    append = append or t == ">>"
                start = not t.startswith(("<", ">"))
                continue
            if start and not VAR_ASSIGN_RE.match(t):
                progs.add(os.path.basename(t))
                if os.path.basename(t) == "tee":
                    for u in toks[k + 1:]:
                        if _is_op(u):
                            break
                        if u == "-a" or u == "--append":
                            append = True
                        elif not u.startswith("-"):
                            targets.append(u)
                start = False
        if not progs & {"cat", "tee"}:
            continue
        for t in targets:
            if re.search(r"[$`*?]", t) or t.startswith("/dev/"):
                continue
            p = os.path.normpath(t)
            files[p] = (files.get(p, "") + "\n" if append and p in files else "") + "\n".join(bodies)
    return files


def _script_text_v110(body):
    """How 1.1.0 read every script: the lines without the ones that start with `#` (`# git add is refused here`). Nothing else
    is cut: a comment at the end of a line is read with its words, as in a typed command. The 1.1.0 checks of a script read
    this text and nothing else (PAIR39)."""
    return "\n".join(ln for ln in body.split("\n") if not ln.lstrip().startswith("#"))


_MAY_COMMENT = re.compile(r"(?:^|[ \t;&|()])#")


def _script_text_v111(body):
    """What the 1.1.1 checks read (they run after those of 1.1.0 and only add refusals), for a script and, in hook_main, for a
    typed command: the text of _script_text_v110, with two differences, both of which only show more text as commands.
    A line that starts with `#` right after a line that ends in a backslash is kept: the shell joins the two first
    (`echo a\\` then `#x; pkill y` is `echo a#x; pkill y`, and the pkill runs). A line that may have a comment in it and
    ends in a backslash loses that backslash, so the next line is read on its own: a backslash in a comment does not
    join (`echo ok # note \\` then `pkill y` runs the pkill). Nothing is cut from a line."""
    out, joined = [], False
    for ln in body.split("\n"):
        if joined or not ln.lstrip().startswith("#"):
            joined = (len(ln) - len(ln.rstrip("\\"))) % 2 == 1
            if joined and _MAY_COMMENT.search(ln):
                ln, joined = ln[:-1], False
            out.append(ln)
        else:
            joined = False
    return "\n".join(out)


# PAIR40: what makes a text not provably simple (provably_simple): a quote of any kind, a backslash, a backquote, `[`/`]`,
# `{`/`}`, `!`, `<<`, `((`, a `(` right after anything but a blank or `;&|(` (`$(`, `<(`, `>(`, `@(`, `f()`, `a=(`), `case`.
_NOT_SIMPLE = re.compile(r"['\"`\\\[\]{}!]|<<|\(\(|[^ \t\n;&|(]\(|\b(?:case|esac)\b")
# In a simple text bash starts a comment at a `#` at the start of a line or right after a blank or one of `;&|()<>`, and
# nowhere else (`a#b`, `$#`, `x=#c` are words), and it runs to the end of the line.
_SIMPLE_COMMENT = re.compile(r"(?:^|(?<=[ \t;&|()<>]))#[^\n]*", re.M)


def provably_simple(text):
    """PAIR40: True when bash reads every `#` of TEXT that starts a word as a comment to the end of its line, and no other
    `#` as one: no quoting, no line continuation, no substitution, here-document, arithmetic, test, brace, extglob,
    history expansion, array or case pattern, in any of which a `#` can mean something else or a line may not end where
    it seems to. Conservative: False for much text that is in fact simple (swarm/tests/test_guard_simple_comments.py)."""
    return not _NOT_SIMPLE.search(text)


def cut_simple_comments(text):
    """PAIR40: TEXT without its comments when it is provably simple and has one; None otherwise (it is read whole, as in
    1.1.0). What is left is what bash runs: a comment is the `#` and the rest of its line, the newline stays."""
    if "#" not in text or not provably_simple(text):
        return None
    cut = _SIMPLE_COMMENT.sub("", text)
    return cut if cut != text else None


# PAIR40 (H1, H3): the text as bash reads its here-documents, for one more reading that only adds refusals. `<<` inside
# arithmetic (`$((1<<y))`, `(( a << b ))`, `$[1<<y]`, nested `$(( ((1)) << y ))`) is a shift, not a here-document; a
# here-document's delimiter is its whole word (`<<E-1` ends at the line `E-1`, quotes and backslashes removed; `<<-` also
# strips leading tabs). Each body is dropped and its `<<WORD` becomes `</dev/null`. PAIR40 review: a `<` inside quotes
# (`let 'x=1<<y'`, `echo "a<<y"`, ANSI-C quotes), after a backslash (`a\<<y`) or in a comment (`ls # <<y`) does not open a
# here-document either (_mask_quoted); bash runs the lines after it, which 1.1.0 and 1.1.1 did not read. Both maskings
# only ever let fewer `<<` open a here-document, so this reading can only see more lines than the others, never fewer.
_HEREDOC_OPEN_BASH = re.compile(r"(?<!<)<<(?!<)(-?)[ \t]*((?:'[^'\n]*'|\"[^\"\n]*\"|\\.|[^\s;&|<>()'\"\\])+)")


_SUBSCRIPT_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z_][A-Za-z0-9_]*\[")


def _mask_arith(text):
    """TEXT with each `<<` inside `$((...))`, `((...))`, `$[...]` or an array subscript `a[...]` (PAIR42: `a[1<<y]=2`)
    (matched by depth, so nesting is fine) made `*`."""
    out, i, n = [], 0, len(text)
    while i < n:
        sub = _SUBSCRIPT_RE.match(text, i)
        if sub and "]" not in text[sub.end():].split("\n", 1)[0]:
            sub = None  # no `]` on its line: not a subscript this reading is sure of
        if sub:  # the name and its `[`: the subscript is read like `$[`
            out.append(text[i:sub.end() - 1])
            i = sub.end() - 1
        sq = text.startswith("$[", i) or bool(sub)
        if sq or text.startswith("$((", i) or (text.startswith("((", i) and not (
                i and (text[i - 1] == "$" or text[i - 1].isalnum() or text[i - 1] == "_"))):
            j = i + (1 if sub else 2 if sq or text[i] == "(" else 3)
            o, c, depth = ("[", "]", 1) if sq else ("(", ")", 2)
            out.append(text[i:j])
            while j < n and depth:
                if text.startswith("<<", j):
                    out.append("*")
                    j += 2
                    continue
                depth += (text[j] == o) - (text[j] == c)
                out.append(text[j])
                j += 1
            i = j
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _mask_quoted(ln, stack):
    """LN with each `<` that bash reads as a plain character made `_`: inside single, ANSI-C or double quotes (but not
    inside a `$(...)` or backquotes within the double quotes, where a here-document is real), after a backslash, or in a
    comment. STACK is the quoting still open from the lines before (changed in place). Unsure cases mask more: safe here."""
    out, i, n = list(ln), 0, len(ln)
    while i < n:
        top, ch = (stack[-1] if stack else None), ln[i]
        if top in (None, "(", "`"):
            if ch == "\\":
                if i + 1 < n and ln[i + 1] == "<":
                    out[i + 1] = "_"
                i += 2
                continue
            if ch == "'":
                stack.append("c'" if i and ln[i - 1] == "$" else "'")
            elif ch == '"':
                stack.append('"')
            elif ch == "#" and (i == 0 or ln[i - 1] in " \t;&|()<>"):
                out[i:] = [("_" if x == "<" else x) for x in ln[i:]]
                break
            elif top == "(" and ch in "()":
                if ch == "(":
                    stack.append("(")
                else:
                    stack.pop()
            elif top == "`" and ch == "`":
                stack.pop()
        elif top == "'":
            if ch == "'":
                stack.pop()
            elif ch == "<":
                out[i] = "_"
        else:  # '"' or ANSI-C ("c'"): a backslash takes the next character
            if ch == "\\":
                if i + 1 < n and ln[i + 1] == "<":
                    out[i + 1] = "_"
                i += 2
                continue
            if ch == ("'" if top == "c'" else '"'):
                stack.pop()
            elif top == '"' and ln.startswith("$(", i):
                stack.append("(")
                i += 2
                continue
            elif top == '"' and ch == "`":
                stack.append("`")
            elif ch == "<":
                out[i] = "_"
        i += 1
    return "".join(out)


def _bash_view(text):
    text = _mask_arith(text)
    out, pending, stack = [], [], []
    for ln in text.split("\n"):
        if pending:
            strip, word = pending[0]
            if (ln.lstrip("\t") if strip else ln) == word:
                pending.pop(0)
            continue

        def opener(m):
            pending.append((m.group(1) == "-", re.sub(r"['\"\\]", "", m.group(2))))
            return "</dev/null"
        out.append(_HEREDOC_OPEN_BASH.sub(opener, _mask_quoted(ln, stack)))
    return "\n".join(out)


SHEBANG_SHELLS = SCRIPT_SHELLS | {"ash", "mksh", "yash", "posh", "busybox", "fish"}


def _read_by_a_shell(text, by_shell):
    """True when a shell reads TEXT: it is run as `bash F`, `sh F`, `. F` or `source F` (BY_SHELL), or run as `./F` and its
    first line is not a `#!` line (the shell that cannot exec it runs it itself) or names a shell (`#!/bin/sh`,
    `#!/usr/bin/env bash`, `#!/usr/bin/env -S bash -e`). False for `#!/usr/bin/env python3`, `#!/usr/bin/node` and the like."""
    if by_shell or not text.startswith("#!"):
        return True
    words = text[2:].split("\n", 1)[0].split()
    if not words:
        return True
    prog = os.path.basename(words[0])
    if prog == "env":
        rest = [w for w in words[1:] if not w.startswith("-") and not VAR_ASSIGN_RE.match(w)]
        prog = os.path.basename(rest[0]) if rest else ""
    return prog in SHEBANG_SHELLS


def _first_refused_line(body, check, skip_apply=False):
    for line in body.split("\n"):
        if line.strip() and not (skip_apply and "git apply" in line) and check(line):
            return line.strip()
    return None


def _written_scripts(command, via, scratch=None):
    """G1. The reason for a refusal, or None. The 1.1.0 check: the git rules on _script_text_v110 of every script, whatever
    reads it."""
    if via >= SCRIPT_DEPTH or "<<" not in command:
        return None
    files = _heredoc_files(command)
    if not files:
        return None
    for word, _by_shell in _runs_of_scripts(command):
        body = files.get(os.path.normpath(word))
        if body is None:
            continue
        body = _script_text_v110(body)
        if body.count("\n") >= SCRIPT_MAX_LINES:
            continue
        reason = check_command(body, via=via + 1, apply_ok=scratch(body) if scratch else None, scratch=scratch)
        if reason:
            return _script_reason(word, body, reason, "written by this command and run by it")
    return None


def _whole_git_rules(text, whole, via, scratch=None):
    """1.1.1: the git rules on the whole script WHOLE, with its `#` lines, when TEXT (the script without them) cannot be
    parsed: a `#` line inside a quote that spans lines is part of the string, and dropping it leaves a quote open over
    the rest (`echo 'a` then `# b'; git push` runs the push, which 1.1.0 did not read). Only then, so that a whole comment
    line of an ordinary script adds no refusal."""
    if whole == text or _simple_commands(_join_continuations(text)) is not None:
        return None
    return check_command(whole, via=via + 1, apply_ok=scratch(whole) if scratch else None, scratch=scratch)


def check_written_scripts_extra(command, extra, via=0):
    """H1 (1.1.1, run after the 1.1.0 checks: it only adds refusals). For a script that COMMAND writes with a here-document
    and runs with a shell: the git rules on _script_text_v111, and the rules that are not git rules (where a command
    writes, what it deletes and kills). EXTRA is a function: text -> reason or None. A long script is not read."""
    if via >= SCRIPT_DEPTH or "<<" not in command:
        return None
    files = _heredoc_files(command)
    if not files:
        return None
    for word, by_shell in _runs_of_scripts(command):
        body = files.get(os.path.normpath(word))
        if body is None or not _read_by_a_shell(body, by_shell):  # a Python or node file: not shell, these rules do not apply
            continue
        text = _script_text_v111(body)
        if text.count("\n") >= SCRIPT_MAX_LINES:
            continue
        kept = text != _script_text_v110(body)  # not the text that 1.1.0 read
        reason = ((check_command(text, via=via + 1) if kept else None) or _whole_git_rules(text, body, via)
                  or extra(text, body)
                  or check_written_scripts_extra(text, extra, via + 1))  # a script that writes and runs another one
        if reason:
            line = _first_refused_line(text, extra)
            return "the script %s (written by this command and run by it) has a command that is refused%s: %s" % (
                word, " (`%s`)" % line[:120] if line else "", reason)
    return None


def _script_reason(word, body, reason, how, extra=None):
    line = _first_refused_line(body, lambda ln: check_command(ln, depth=1), skip_apply="`git apply`" not in reason)
    if not line and extra:  # a refusal of the write or kill rules: the first line they refuse by itself (variables set above are not seen)
        line = _first_refused_line(body, extra)
    return "the script %s (%s) has a command that is refused%s: %s" % (
        word, how, " (`%s`)" % line[:120] if line else "", reason)


def _is_tracked(path):
    """True when git tracks the file (read-only `git ls-files`), False when it does not, None when that cannot be told."""
    import subprocess
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        r = subprocess.run(["git", "ls-files", "--error-unmatch", "--", os.path.basename(path)], cwd=os.path.dirname(path),
                           env=env, capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.returncode == 0


SCRIPT_FILES_MAX = 12  # distinct files read for one command: a script that runs itself or a ring of scripts costs one read each


def check_existing_scripts(command, cwd, places, via=0, scratch=None, seen=None, extra=None):
    """G2. A shell in COMMAND runs a file that already exists: read it when it is a regular file (not a link) of at most
    SCRIPT_MAX_BYTES, inside one of PLACES (the worktree and the lane's own folders), not tracked by git (a tracked script,
    such as a test helper, is the repository's own and may use git in a scratch repository), and check what is in it like a
    typed command; EXTRA (text -> reason or None) adds the rules that are not git rules (see hook_main). Whatever cannot be
    read, or told, is not looked at (as before). Returns a reason or None."""
    if via >= SCRIPT_DEPTH:
        return None
    seen = set() if seen is None else seen
    real_places = [_real(p) for p in places if p]
    for word, by_shell in _runs_of_scripts(command):
        path = word if os.path.isabs(word) else os.path.join(cwd or ".", word)
        try:
            st = os.lstat(path)
            if not stat.S_ISREG(st.st_mode) or st.st_size > SCRIPT_MAX_BYTES:
                continue
            real = _real(path)
            if real in seen or len(seen) >= SCRIPT_FILES_MAX:
                continue
            seen.add(real)
            if not any(_under(real, p) for p in real_places):
                continue
            if _is_tracked(real) is not False:
                continue
            with open(real, "rb") as f:
                data = f.read(SCRIPT_MAX_BYTES + 1)
            text = data.decode("utf-8")
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        if len(data) > SCRIPT_MAX_BYTES or "\0" in text:
            continue
        if extra is None:  # the 1.1.0 check: the git rules on _script_text_v110, whatever reads the file
            text = _script_text_v110(text)
            if text.count("\n") >= SCRIPT_MAX_LINES:
                continue
            reason = (check_command(text, via=via + 1, apply_ok=scratch(text) if scratch else None, scratch=scratch)
                      or check_existing_scripts(text, cwd, places, via + 1, scratch, seen))
        else:  # 1.1.1, after the 1.1.0 check (it only adds refusals): a file that a shell reads, with the rules of a typed command
            if not _read_by_a_shell(text, by_shell):
                continue  # `#!/usr/bin/env python3`: the 1.1.0 check has read it with the git rules, as 1.1.0 did
            whole = text
            kept = _script_text_v111(text) != _script_text_v110(text)  # not the text that 1.1.0 read
            text = _script_text_v111(text)
            if text.count("\n") >= SCRIPT_MAX_LINES:
                continue
            reason = ((check_command(text, via=via + 1, apply_ok=scratch(text) if scratch else None, scratch=scratch) if kept
                       else None)
                      or _whole_git_rules(text, whole, via, scratch)
                      or extra(text, whole) or check_written_scripts_extra(text, extra, via + 1)
                      or check_existing_scripts(text, cwd, places, via + 1, scratch, seen, extra))
            if not reason and "<<" in whole and _odd_delimiter(whole):
                with _whole_word_delimiters():  # `<<E-1` in the script, not in the typed command: once more, as hook_main does
                    reason = (check_command(text, via=via + 1, apply_ok=scratch(text) if scratch else None, scratch=scratch)
                              or _whole_git_rules(text, whole, via, scratch) or extra(text, whole))
        if reason:
            return _script_reason(word, text, reason, "already on disk and run by this command", extra)
    return None


# ---------------------------------------------------------------- file path check

def _real(p):
    return os.path.realpath(os.path.abspath(os.path.expanduser(p)))


def _under(path, parent):
    return path == parent or path.startswith(parent.rstrip(os.sep) + os.sep)


def check_edit_path(file_path, root, allowed, cwd):
    if not file_path:
        return "no file path given"
    if not os.path.isabs(file_path):
        file_path = os.path.join(cwd or root, file_path)
    path = _real(file_path)
    root = _real(root)
    tmp = _real(tempfile.gettempdir())
    if _under(path, os.path.join(root, ".git")):
        return "writing inside .git is not allowed"
    if not _under(path, root):
        if _under(path, tmp) or _under(path, "/tmp"):
            return None  # scratch files can't collide with other workers' repo files
        return "path %s is outside the repository" % path
    if allowed:
        for a in allowed:
            if _under(path, _real(os.path.join(root, a))):
                return None
        rel = os.path.relpath(path, root)
        return ("%s is outside this task's paths (%s). Other workers may own it. "
                "If the task really needs it, stop and report STATUS: BLOCKED with the reason."
                % (rel, ", ".join(allowed)))
    return None


# ---------------------------------------------------------------- Bash write targets
#
# Claude Code may run a Bash command without asking (acceptEdits, a read-only-looking command, an
# allow rule), so the hook, not the permission prompt, is where `paths:` is enforced for shell
# writes too. The parser is deliberately simple and fails closed: a write target it cannot
# resolve (a variable it is not certain about, see below; a command substitution, an unknown `cd`)
# is refused when the task has paths. It finds the targets of redirections and of the common file writers below; a program
# that writes files on its own (a build tool, a script) is not inspected.

def CD_UNTRACKED(d, command):
    """A `cd` whose target the guard cannot follow: `~-` / `~+` / `~name` (the shell expands them to OLDPWD, PWD, a home), or any
    cd at all when the command mentions CDPATH (a relative name is then looked up in other folders first)."""
    return (d.startswith("~") and d != "~" and not d.startswith("~/")) or bool(re.search(r"\bCDPATH\b", command))


PID_RE = re.compile(r"\$\$|\$PPID(?![A-Za-z0-9_])")
REDIRECTS = {">", ">>", ">|", "&>", "&>>", ">&", "<>"}
DEVICE_OK = ("/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty", "/dev/fd/")
UNREAD_WRAPPERS = {"taskset", "numactl", "flock", "unshare", "strace", "ltrace", "doas", "watch", "chroot", "systemd-run",
                   "setpriv", "runuser", "su", "script", "parallel"}
WRAPPERS = {"sudo", "env", "nohup", "time", "command", "exec", "nice", "stdbuf", "timeout", "builtin"}
ALL_OPERANDS = {"rm", "unlink", "rmdir", "shred", "touch", "mkdir", "mv"}
LAST_OPERAND = {"cp", "install", "ln"}
OPT_VALUE = {"truncate": {"-s", "--size", "-r", "--reference"}, "touch": {"-d", "-r", "-t", "--date", "--reference"},
             "mkdir": {"-m", "--mode"}, "install": {"-m", "-o", "-g", "--mode", "--owner", "--group", "-S"},
             "cp": {"-S", "--suffix"}, "mv": {"-S", "--suffix"}, "timeout": {"-s", "-k"}, "nice": {"-n"}}
HEREDOC_RE = re.compile(r"<<(-?)\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")


def _strip_heredocs(command):
    """The command without here-document bodies (their text is data, not shell)."""
    out, ends = [], []
    for line in command.split("\n"):
        if ends:
            dash, word = ends[0]
            if (line.lstrip("\t") if dash else line) == word:
                ends.pop(0)
            continue
        out.append(line)
        ends.extend((m.group(1), m.group(3)) for m in HEREDOC_RE.finditer(line))
    return "\n".join(out)


FD_REDIRECT_RE = re.compile(r"(?<![\w$./-])\d+(?=[<>])")


def _strip_data_heredocs_for_writes(command):
    """Like _strip_heredocs, but a body that a shell runs stays, so the writes in it are checked: a body that goes to a
    shell (`ssh host <<'E'`, `source /dev/stdin <<'E'`, `cat <<'E' | sh`, see _body_is_data), and a body with an unquoted
    delimiter that has a $(...) or a backtick in it (the shell runs those whoever reads the rest). The end marker line is
    never kept. Fail closed: a body that is kept is parsed as commands, so a write in it that cannot be resolved is refused."""
    lines, out, i = command.split("\n"), [], 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        i += 1
        data = _body_is_data(line)
        for dash, word, quoted in _line_heredocs(line):
            body = []
            while i < len(lines):
                body.append(lines[i])
                i += 1
                if (body[-1].lstrip("\t") if dash else body[-1]) == word:
                    break
            if not data:
                out.extend(body[:-1])
            elif not quoted and any("$(" in b or "`" in b for b in body):
                subs = _body_substitutions("\n".join(body[:-1]))
                out.extend(body[:-1] if subs is None else subs)
    return "\n".join(out)


def _subst_unsure(inner):
    """A substitution whose end a count of parentheses may get wrong: a comment, a case, a quote, a backslash, a nested
    backtick or here-document in it (`$(echo x # )` then a command on the next line)."""
    return bool(re.search(r"[#'\"\\`]|<<|\bcase\b", inner))


def _body_substitutions(body):
    """The commands that the shell runs in the body of an UNQUOTED here-document: the text of each $(...) and `...` (G3). The rest
    of the body is data for the program that reads it (python, cat) and is not shell. A backslash quotes the next character.
    None when a substitution does not end (then the whole body is checked as before, which fails closed)."""
    out, i, n = [], 0, len(body)
    while i < n:
        c = body[i]
        if c == "\\":
            i += 2
        elif body.startswith("$((", i):
            return None  # arithmetic, or a subshell in a substitution: not worth telling apart here
        elif body.startswith("$(", i):
            depth, j = 1, i + 2
            while j < n and depth:
                depth += {"(": 1, ")": -1}.get(body[j], 0)
                j += 1
            if depth:
                return None
            inner = body[i + 2:j - 1]
            if _subst_unsure(inner):
                return None
            out.append(inner.replace("\n", " ; "))
            i = j
        elif c == "`":
            j = body.find("`", i + 1)
            if j < 0:
                return None
            if _subst_unsure(body[i + 1:j]):
                return None
            out.append(body[i + 1:j].replace("\n", " ; "))
            i = j + 1
        else:
            i += 1
    return out


def _join_continuations(command):
    """The command as the shell reads it: a line that ends with an ODD number of backslashes continues on the next line
    (`true; \\<newline>git push` is `true; git push`). Here-document bodies are left alone (a quoted body keeps its backslashes,
    and a line of it that ends with one must not swallow the end marker)."""
    if "\\\n" not in command:
        return command
    lines, out, ends, buf = command.split("\n"), [], [], ""
    for line in lines:
        if ends:
            out.append(line)
            dash, word = ends[0]
            if (line.lstrip("\t") if dash else line) == word:
                ends.pop(0)
            continue
        cur = buf + line
        n = len(cur) - len(cur.rstrip("\\"))
        if n % 2:
            buf = cur[:-1]
            continue
        buf = ""
        out.append(cur)
        ends.extend((d, w) for d, w, _q in _line_heredocs(cur))
    if buf:
        out.append(buf)
    return "\n".join(out)


def _simple_commands(command, stripped=False):
    """[[token, ...], ...]: the command split at ; & && | || ( ) and newlines. STRIPPED: the here-document bodies are gone already."""
    text = (command if stripped else _strip_data_heredocs_for_writes(command)).replace("\n", " ; ")
    text = FD_REDIRECT_RE.sub(" ", text)  # `2>/dev/null`: the 2 is the file descriptor of the redirection, not a word
    lex = shlex.shlex(text, posix=True, punctuation_chars=";&|()<>")
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        toks = list(lex)
    except ValueError:
        return None  # unbalanced quotes: cannot tell
    cmds, cur = [], []
    for t in toks:
        if t in (";", "&", "&&", "|", "||", "|&", "(", ")", ";;", "$"):
            if cur:
                cmds.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        cmds.append(cur)
    return cmds


def _operands(words, prog):
    """Non-option words after the program name, honouring `--` and options that take a value."""
    takes = OPT_VALUE.get(prog, set())
    out, i, opts_done = [], 1, False
    while i < len(words):
        w = words[i]
        if not opts_done and w == "--":
            opts_done = True
        elif not opts_done and w.startswith("-") and w != "-":
            if w in takes:
                i += 1
        else:
            out.append(w)
        i += 1
    return out


def _sed_targets(words):
    in_place = any(w == "--in-place" or w.startswith("--in-place=") or
                   (w.startswith("-") and not w.startswith("--") and "i" in w[1:].split(".", 1)[0]
                    and not w.startswith(("-e", "-f", "-l")))
                   for w in words[1:])
    if not in_place:
        return []
    rest, script_given, i = [], False, 1
    while i < len(words):
        w = words[i]
        if w in ("-e", "-f", "--expression", "--file", "-l", "--line-length"):
            script_given = script_given or w in ("-e", "-f", "--expression", "--file")
            i += 2
            continue
        if w.startswith(("--expression=", "--file=")) or (w.startswith(("-e", "-f")) and len(w) > 2):
            script_given = True
        elif not w.startswith("-") or w == "-":
            rest.append(w)
        i += 1
    return rest if script_given else rest[1:]


# Variables in a write target. `W=/abs/dir; cp a $W/x` is the usual way to write a long path once. The guard reads a
# variable as its value only when it is certain what the variable holds at that point, which is when
#   - it is assigned by a TOP-LEVEL statement: the one before it ends with `;` or a newline (or it is the start of the
#     command), and the one after it with `;`, a newline, `&&` or `||` (or it is the end). Not after `&&`, `||`, `|` or `&`
#     (the assignment may not run), not before `|` or `&` (it runs in a subshell), not inside ( ), { }, if, for, while,
#     until, case or a function body, and `W=x cmd` (an environment prefix for cmd) is no assignment of the shell;
#   - the name appears nowhere else but in that one assignment and in `$NAME` / `${NAME}` references: no second
#     assignment, `unset`, `read`, `for NAME`, `declare`, `printf -v`, `${NAME:-x}`, `${!NAME}`, even as a word in a string;
#   - the value is a literal absolute path (or `~/...`): no `$`, backtick, glob or brace, quote or backslash;
#   - the reference comes after the assignment in the text (an earlier one, or a function body written before it, sees
#     an empty variable), and when the value has a space the reference is in double quotes (an unquoted one splits).
# `$PWD` and `${PWD}` at the start of a word are the relative path `.`, where the command's own `cd` steps are tracked.
# Every other variable keeps being refused ("cannot tell where this command writes"). The deleting rules do not use this.
VAR_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
VAR_ASSIGN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.S)
VAR_VALUE_BAD = set("$`*?[]{}()<>|&;!#'\"\\~\n\r\t")
VAR_NEVER = {"IFS", "PWD", "OLDPWD", "CDPATH", "PATH", "ENV", "BASH_ENV", "SHELLOPTS", "BASHOPTS"}
# `S=$W/split`: an earlier certain variable plus a literal tail (nothing but `/` and literal characters after the name)
VAR_CHAIN_RE = re.compile(r"^\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))(/.*|)$", re.S)
VAR_OPENERS = {"if", "while", "until", "for", "case", "select", "{"}
VAR_CLOSERS = {"fi", "done", "esac", "}"}


class _VarScan:
    """A small shell reader for the question above: the operators and words of the top level (with their offsets) and every
    `$NAME` / `${NAME}` reference, with whether it is in double quotes and at the start of its word."""

    def __init__(self, text):
        self.s, self.i, self.sub = text, 0, 0
        self.items, self.refs = [], []  # items: (kind, text, start, end), top level only; refs: (start, end, name, in_dq, word_start)
        self.commands(None)

    def op(self, text, start, end):
        if not self.sub:
            self.items.append(("op", text, start, end))

    def commands(self, until):
        s, n, par = self.s, len(self.s), 0
        while self.i < n:
            c, i = s[self.i], self.i
            if c in " \t":
                self.i += 1
            elif c == "\n":
                self.op(";", i, i + 1)
                self.i += 1
            elif c in ";&|()<>":
                if c == ")" and until == ")" and par == 0:
                    self.i += 1
                    return
                two = s[i:i + 2]
                if c in "<>":
                    j = i
                    while j < n and s[j] in "<>":
                        j += 1
                    if j < n and s[j] in "&|":
                        j += 1
                    text = s[i:j]
                elif two in ("&&", "||", ";;", "|&"):
                    text = two
                elif two == "&>":
                    text = two
                else:
                    text = c
                par += 1 if c == "(" else (-1 if c == ")" and par else 0)
                self.op(text, i, i + len(text))
                self.i = i + len(text)
            else:
                self.word()

    def word(self):
        s, n, start = self.s, len(self.s), self.i
        while self.i < n:
            c = s[self.i]
            if c in " \t\n;&|()<>":
                break
            if c == "\\":
                self.i += 2
            elif c == "'":
                j = s.find("'", self.i + 1)
                self.i = n if j < 0 else j + 1
            elif c == '"':
                self.dq(start == self.i)
            elif c == "`":
                j = s.find("`", self.i + 1)
                self.i = n if j < 0 else j + 1
            elif c == "$":
                self.dollar(False, self.i == start)
            else:
                self.i += 1
        if not self.sub:
            self.items.append(("word", s[start:self.i], start, self.i))

    def dq(self, at_start):
        s, n = self.s, len(self.s)
        self.i += 1
        first = self.i
        while self.i < n and s[self.i] != '"':
            if s[self.i] == "\\":
                self.i += 2
            elif s[self.i] == "$":
                self.dollar(True, at_start and self.i == first)
            elif s[self.i] == "`":
                j = s.find("`", self.i + 1)
                self.i = n if j < 0 else j + 1
            else:
                self.i += 1
        self.i += 1

    def dollar(self, in_dq, word_start):
        s, n, i = self.s, len(self.s), self.i
        if s.startswith("$(", i):
            self.i += 2
            self.sub += 1
            self.commands(")")
            self.sub -= 1
        elif s.startswith("${", i):
            m = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}").match(s, i)
            if m:
                self.refs.append((i, m.end(), m.group(1), in_dq, word_start))
                self.i = m.end()
            else:
                depth, j = 1, i + 2
                while j < n and depth:
                    depth += {"{": 1, "}": -1}.get(s[j], 0)
                    j += 1
                self.i = j
        else:
            m = VAR_NAME_RE.match(s, i + 1)
            if m:
                self.refs.append((i, m.end(), m.group(0), in_dq, word_start))
                self.i = m.end()
            else:
                self.i += 1 if s[i + 1:i + 2] in ("", "'", '"') else 2


def _and_chain_start(items, k):
    """G5: True when items[k] (an assignment) is in a top-level `A && B && W=x` chain: every operator before it back to the start
    of the statement (`;`, a newline or the start of the command) is `&&`, with no group, keyword or redirection in between.
    If anything before it fails, nothing after it in the chain runs either."""
    j = k - 1
    while j >= 0:
        kind, t = items[j][0], items[j][1]
        if kind == "op":
            if t == ";":
                return j < k - 1  # at least one command before it
            if t != "&&":
                return False
        elif t in VAR_OPENERS or t in VAR_CLOSERS or t in ("then", "do", "else", "elif", "!", "function"):
            return False
        j -= 1
    return k > 0


def _chain_end(items, k):
    """The offset where the `&&` chain of items[k] ends (the next `;`, newline, `||`, `&` or `;;` at the top level)."""
    for kind, t, st, _en in items[k + 1:]:
        if kind == "op" and t in (";", "||", "&", ";;"):
            return st
    return None


def _tracked_cwd(items, k, text, cwd):
    """G5, `W=$PWD`: the folder the shell is in at items[k], as the write check follows it: the start folder CWD and the top-level
    `cd LITERAL` steps before it, each joined to the assignment by `&&` only (H1: after `cd X;` or a newline the cd may have
    failed and $PWD is still the folder the shell was in). None when any step cannot be followed: a cd with a variable, `-`,
    `~-`/`~+`, CDPATH in the command, no operand or two, pushd/popd, a cd inside a group, loop or if, any operator other
    than `&&` between a cd and the assignment."""
    if not cwd or re.search(r"\bCDPATH\b|\b(?:pushd|popd)\b", text):
        return None
    here, depth, cmd_pos, cd_seen = cwd, 0, True, False
    for j in range(k):
        kind, t = items[j][0], items[j][1]
        if kind == "op":
            if cd_seen and t != "&&":
                return None  # H1: `cd X; W=$PWD`, `cd X && y; W=$PWD`: the cd may have failed
            if t in ("(", ")"):
                depth += 1 if t == "(" else -1
            cmd_pos = True
            continue
        if cmd_pos and (t in VAR_OPENERS or t in VAR_CLOSERS):
            depth += 1 if t in VAR_OPENERS else -1
        bare_t = re.sub(r"[\\'\"]", "", t)
        if bare_t in ("builtin", "command", "alias", "eval") or (bare_t == "cd" and not (cmd_pos and t == "cd")):
            return None  # `X=1 cd d`, `\cd d`, `'cd' d`: a cd the guard would not follow the same way
        if cmd_pos and t == "cd":
            if depth:
                return None
            ops = []
            m = j + 1
            while m < k and items[m][0] == "word":
                ops.append(items[m][1])
                m += 1
            after = items[m][1] if m < len(items) and items[m][0] == "op" else ";"
            ops = [o for o in ops if o != "--"]
            if len(ops) != 1 or after != "&&" or set(ops[0]) & VAR_VALUE_BAD or CD_UNTRACKED(ops[0], text):
                return None
            here = os.path.normpath(os.path.join(here, ops[0]))
            cd_seen = True
        cmd_pos = cmd_pos and t in ("then", "do", "else", "elif", "!", "time", "if", "while", "until", "{")
    return here


def _assigned_values(scan, text, cwd=None):
    """{NAME: (offset after the assignment, value, link, end)} for the variables that are certain, by the rules above. END: the
    offset where an assignment made in an `&&` chain stops holding (None: to the end of the command)."""
    items, depth, parens, cmd_pos, out = scan.items, 0, 0, True, {}
    for k, (kind, t, st, en) in enumerate(items):
        if kind == "op":
            if t == "(":
                parens += 1
            elif t == ")" and parens:
                parens -= 1
            cmd_pos = True
            continue
        if t == "{":
            depth += 1
        elif cmd_pos and t in VAR_OPENERS:
            depth += 1
        elif cmd_pos and t in VAR_CLOSERS and depth:
            depth -= 1
        m = VAR_ASSIGN_RE.match(t) if not depth and not parens else None
        if m and m.group(1) not in VAR_NEVER:
            exported = k >= 1 and items[k - 1][1] == "export" and items[k - 1][0] == "word"
            first = k - 1 if exported else k
            before = items[first - 1] if first >= 1 else None
            after = items[k + 1] if k + 1 < len(items) else None
            end = None
            if before is not None and before[:2] == ("op", "&&") and _and_chain_start(items, first):
                end = _chain_end(items, k)  # G5: holds to the end of its `&&` chain
                before = None
                if after is not None and not (after[0] == "op" and after[1] == "&&"):
                    after = ("word",)  # `A && W=x; cmd $W`: the assignment may not have run
            if ((before is None or before[:2] == ("op", ";"))
                    and (after is None or (after[0] == "op" and after[1] in (";", "&&", "||")))):
                val = m.group(2)
                pwd = val in ("$PWD", "${PWD}", "\"$PWD\"", "\"${PWD}\"")
                if pwd:
                    val = _tracked_cwd(items, first, text, cwd) or "$"
                if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                    val = val[1:-1]
                elif val.startswith("~/"):
                    val = os.path.expanduser("~") + val[1:]
                chain = VAR_CHAIN_RE.match(val)
                if val.startswith("/") and not set(val) & VAR_VALUE_BAD:
                    out[m.group(1)] = (en, val, None, end, pwd)
                elif chain and not set(chain.group(3)) & VAR_VALUE_BAD:
                    base = chain.group(1) or chain.group(2)
                    if base != m.group(1) and base in out:
                        out[m.group(1)] = (en, None, (base, chain.group(3), st), end, False)
        cmd_pos = cmd_pos and t in ("then", "do", "else", "elif", "!", "time", "if", "while", "until", "{")
    return out


# PAIR40 (H5, 1.1.0 too): a file read in with `.`/`source`, or text run by `eval`, can set any variable again
# (`W=/lane; . ./env.sh; echo x > $W/f` with `W=/etc` in env.sh). resolve_variables still replaces the variables (so what
# they name is refused as before), but a command that may_reset_variables is also checked without them: a resolved
# variable may then only refuse more (check_write_targets, scratch_applies). PAIR42: deletes read no variable at all.
SOURCES_RE = re.compile(r"(?:^|[;&|(\n{`]|\$\(|\b(?:then|do|else|elif|if|while|until)\b)\s*(?:!\s*)?"
                        r"(?:(?:builtin|command|exec|time|nice|nohup)(?:\s+-\S+)*\s+)*(?:source|eval|\.)(?=\s|$)")


def may_reset_variables(command):
    return any(SOURCES_RE.search(t) for t in (command, re.sub(r"[\\'\"]", "", command)))


IFS_SET_RE = re.compile(r"(?<![\w$-])IFS(?![A-Za-z0-9_])|\b(?:declare|typeset|local|export|readonly)\s+(?:-\w+\s+)*\$|\bprintf\s+-v\s+\$")


def resolve_variables(command, cwd=None):
    """The command with the variables that are certain (see above) replaced by what they hold. The command itself when
    there is nothing to replace; the here-document bodies are gone from a changed one (they are data)."""
    text = _strip_data_heredocs_for_writes(command)
    # IFS: an unquoted $W is split into words. Looked for in the text as the shell reads it too (`declare "I""FS=/"`, `export I\FS=/`),
    # and in the builtins that take a variable NAME from a word that is a variable (`declare $N=/`, `export $N`, `printf -v $N`).
    if "$" not in text or any(IFS_SET_RE.search(t) for t in (text, re.sub(r"[\\'\"]", "", text))):
        return command
    scan = _VarScan(text)
    values = _assigned_values(scan, text, cwd)
    reads = [r for r in scan.refs]
    names = {r[2] for r in reads}
    bare = {}
    for name in names:
        rest = re.sub(r"\$\{%s\}|\$%s(?![A-Za-z0-9_])" % (name, name), " ", text)
        bare[name] = len(re.findall(r"(?<![\w$%%-])%s(?![A-Za-z0-9_])" % name, rest)) + (
            1 if re.search(r"-\w*v[ \t]*%s(?![A-Za-z0-9_])" % name, rest) else 0)
    for name, (after, val, link, until, pwd) in sorted(values.items(), key=lambda kv: kv[1][0]):
        if pwd and bare.get("PWD", 0):  # `PWD=x` (or `read PWD`) somewhere: $PWD is not the folder that is tracked
            values[name] = (after, None, None, until, False)
        if link:  # S=$W/tail: W has to be certain too (assigned once, before this statement) and S itself is checked as a value
            base, tail, at = link
            b = values.get(base)
            ok = b is not None and b[1] is not None and bare.get(base) == 1 and b[0] <= at and (b[3] is None or at < b[3])
            ends = [e for e in (until, b[3] if b else None) if e is not None]
            values[name] = (after, b[1] + tail if ok else None, None, min(ends) if ends else None, False)
    values = {k: v for k, v in values.items() if v[1] is not None}
    edits = []
    for start, end, name, in_dq, word_start in reads:
        nxt = text[end:end + 1]
        if name == "PWD":
            if bare[name] == 0 and word_start and (nxt == "" or nxt in "/\"; \t\n|&)"):
                edits.append((start, end, "."))
        elif name in values and bare[name] == 1:
            after, val, _, until, _ = values[name]
            if start >= after and (until is None or start < until) and (in_dq or " " not in val):
                edits.append((start, end, val))
    if not edits:
        return command
    for start, end, new in sorted(edits, reverse=True):
        text = text[:start] + new + text[end:]
    return text


def _git_archive_output(words):
    """The file `git [-C d] archive -o FILE` writes, as a list (empty when it prints to stdout)."""
    i = 1
    while i < len(words) and words[i].startswith("-"):
        i += 2 if words[i] in ("-C", "-c") else 1
    if i >= len(words) or words[i] != "archive":
        return []
    out, rest, k = [], words[i + 1:], 0
    while k < len(rest):
        a = rest[k]
        if a == "--":
            break
        if a.startswith("--"):
            if _long_prefix(a, ("--output",)):
                out.append(a.split("=", 1)[1] if "=" in a else (rest[k + 1] if k + 1 < len(rest) else ""))
                k += 0 if "=" in a else 1
        elif a.startswith("-") and a != "-":
            j = a.find("o", 1)
            if j > 0:
                out.append(a[j + 1:] or (rest[k + 1] if k + 1 < len(rest) else ""))
                k += 0 if a[j + 1:] else 1
        k += 1
    return out


TAR_NAMES = {"tar", "gtar", "gnutar", "bsdtar"}
TAR_ARG_LETTERS = set("bCfFgHIKLNTVX")  # short options that take a value (`tar xf a.tar -C d`: f and C each take the next word)
TAR_WRITE_MODES = {"c", "r", "u", "A"}  # create, append, update, catenate: they write the archive of -f
TAR_PROGRAM_LETTERS = set("IF")  # -I (use-compress-program) and -F (info-script) name a program that tar runs
TAR_PROGRAM_LONG = ("--to-command", "--use-compress-program", "--checkpoint-action", "--info-script", "--new-volume-script",
                    "--rsh-command", "--rmt-command")
TAR_DELETES = "$(tar deletes the files it archives: --remove-files)"
TAR_RUNS_PROGRAM = "$(tar runs a program: --to-command, -I/--use-compress-program, --checkpoint-action, -F/--info-script, --new-volume-script)"


def _tar_targets(words):
    """What `tar ...` writes: with -x/--extract/--get, the folder it unpacks into (each -C/--directory, joined the way tar
    does it; the current folder when there is none; nothing with -O), with -c/-r/-u/-A (or --delete) the file of -f.
    A tar option that makes tar run a program (TAR_PROGRAM_LONG, -I, -F) is a target nobody can know (TAR_RUNS_PROGRAM).
    A --transform or a member name that climbs out is not looked at (the hook sees the command, not the tar)."""
    args = words[1:]
    modes, files, dirs, top, stdout, runs = set(), [], [], [], False, False
    extra, deletes = [], False  # files tar writes besides -f (-g, --index-file); --remove-files
    k = 0
    if args and not args[0].startswith("-") and re.fullmatch(r"[A-Za-z]+", args[0]):  # old style: `tar xzf a.tgz`
        letters, k = args[0], 1
        for ch in letters:
            if ch in TAR_ARG_LETTERS:
                val = args[k] if k < len(args) else ""
                k += 1
                runs = runs or ch in TAR_PROGRAM_LETTERS
                (files if ch == "f" else dirs if ch == "C" else extra if ch == "g" else []).append(val)
            elif ch == "O":
                stdout = True
            else:
                modes.add(ch)
    while k < len(args):
        a = args[k]
        k += 1
        if a == "--":
            break
        if a.startswith("--"):
            name, eq, val = a.partition("=")
            if any(_long_prefix(name, (x,), 4) for x in TAR_PROGRAM_LONG):
                runs = True
                k += 0 if eq else 1  # `--to-command 'tee x'`: the value is the next word
            elif _long_prefix(name, ("--remove-files",), 4):
                deletes = True
            elif _long_prefix(name, ("--listed-incremental",), 8) or _long_prefix(name, ("--index-file",), 4):  # `--list` is -t, not this
                if not eq:
                    val = args[k] if k < len(args) else ""
                    k += 1
                extra.append(val)
            elif _long_prefix(name, ("--extract", "--get"), 4):
                modes.add("x")
            elif _long_prefix(name, ("--create",), 4):
                modes.add("c")
            elif _long_prefix(name, ("--append",), 4):
                modes.add("r")
            elif _long_prefix(name, ("--update",), 4):
                modes.add("u")
            elif _long_prefix(name, ("--catenate", "--concatenate"), 4):
                modes.add("A")
            elif _long_prefix(name, ("--delete",), 4):
                modes.add("c")
            elif _long_prefix(name, ("--to-stdout",), 4):
                stdout = True
            elif _long_prefix(name, ("--one-top-level",), 4):
                if eq:
                    top.append(val)
            elif _long_prefix(name, ("--file",), 4) or _long_prefix(name, ("--directory",), 4) or name == "--cd":  # bsdtar: --cd
                if not eq:
                    val = args[k] if k < len(args) else ""
                    k += 1
                (files if _long_prefix(name, ("--file",), 4) else dirs).append(val)
        elif a.startswith("-") and a != "-":
            j = 1
            while j < len(a):
                ch = a[j]
                j += 1
                if ch in TAR_ARG_LETTERS:
                    runs = runs or ch in TAR_PROGRAM_LETTERS
                    val = a[j:]
                    if not val:
                        val = args[k] if k < len(args) else ""
                        k += 1
                    (files if ch == "f" else dirs if ch == "C" else extra if ch == "g" else []).append(val)
                    break
                if ch == "O":
                    stdout = True
                else:
                    modes.add(ch)
    out = ([TAR_RUNS_PROGRAM] if runs else []) + ([TAR_DELETES] if deletes else [])  # first: the reason that nobody can tell is the one to report
    if "x" in modes and not stdout:
        here, chain = None, []
        for d in dirs:
            here = d if here is None or os.path.isabs(os.path.expanduser(d)) else os.path.join(here, d)
            chain.append(here)
        for t in top or [None]:
            base = chain[-1] if chain else "."
            out.append(base if t is None else (t if os.path.isabs(os.path.expanduser(t)) else os.path.join(base, t)))
        out.extend(chain[:-1])
    if modes & TAR_WRITE_MODES:
        out.extend(f for f in files if f != "-")
    out.extend(f for f in extra if f != "-")
    return out


def _expand_env_s(words):
    """`env [opts] -S 'cmd args' rest`: env splits the string into words, so the string is the command. WORDS with the
    `env ... -S STRING` (and the wrappers and assignments before it) replaced by the words of STRING, else WORDS unchanged."""
    for i, w in enumerate(words[:8]):
        if os.path.basename(w) != "env":
            continue
        j = i + 1
        while j < len(words):
            o = words[j]
            if not o.startswith("-"):
                break
            if o.startswith("--"):
                name, eq, val = o.partition("=")
                if not _long_prefix(name, ("--split-string",), 3):
                    j += 1 if eq or not (_long_prefix(name, ("--unset",), 3) or _long_prefix(name, ("--chdir",), 3)) else 2
                    continue
                used = 1 if eq else 2
                val = val if eq else (words[j + 1] if j + 1 < len(words) else "")
            elif "S" in o[1:]:
                rest = o[o.index("S") + 1:]
                used, val = (1, rest) if rest else (2, words[j + 1] if j + 1 < len(words) else "")
            else:
                j += 2 if o in ("-u", "-C") else 1  # `env -u NAME -S 'cmd'`: the NAME is the value of -u
                continue
            try:
                inner = shlex.split(val)
            except ValueError:
                inner = val.split()
            return _expand_env_s(words[:i] + inner + words[j + used:])
        break
    return words


FIND_FILE_ACTIONS = ("-fprint", "-fprint0", "-fprintf", "-fls")


def _output_targets(words, prog):
    """H3: the file of `diff --output=F` (any abbreviation down to --ou), `sdiff -o F` / `--output`, and of git's
    `--output=F` (diff, log, show, format-patch...: git takes only the full name there)."""
    out, i = [], 1
    while i < len(words):
        w = words[i]
        name, eq, val = w.partition("=")
        if (name == "--output" if prog == "git" else (name.startswith("--ou") and "--output".startswith(name))):
            if eq:
                out.append(val)
            else:
                out.append(words[i + 1] if i + 1 < len(words) else "")
                i += 1
        elif prog == "sdiff" and w.startswith("-o") and not w.startswith("--"):
            out.append(w[2:] if len(w) > 2 else (words[i + 1] if i + 1 < len(words) else ""))
            i += 0 if len(w) > 2 else 1
        elif w == "--":
            break
        i += 1
    return out


def write_targets(command, _depth=0, _stripped=False):
    """Every path a shell command writes to, as written (relative paths unresolved), plus the
    `cd` steps in between as ("cd", DIR) tuples. None when the command cannot be parsed."""
    out = []
    cmds = _simple_commands(command, _stripped)
    if cmds is None:
        return None
    for toks in cmds:
        words, i = [], 0
        while i < len(toks):
            t = toks[i]
            if t in REDIRECTS or (t.startswith(">") and set(t) <= set(">|&")):
                nxt = toks[i + 1] if i + 1 < len(toks) else ""
                if not (t.endswith("&") or t == ">&") or not (nxt.isdigit() or nxt == "-"):
                    out.append(nxt)
                i += 2
                continue
            if t in ("<", "<<", "<<<", "<<-"):
                i += 2
                continue
            words.append(t)
            i += 1
        for _ in range(4):  # `env -S 'cmd args'` is a command string; `busybox tar ...` is tar
            words = _strip_prefix(_expand_env_s(words))
            if words and os.path.basename(words[0]) == "busybox":
                words = words[1:]
        if not words:
            continue
        prog = os.path.basename(words[0])
        if prog in UNREAD_WRAPPERS:  # a wrapper whose options are not read: a writer behind it is refused, not guessed at
            rest = [os.path.basename(w) for w in words[1:]]
            if any(r in ALL_OPERANDS | LAST_OPERAND | TAR_NAMES | {"tee", "dd", "truncate"} for r in rest) or (
                    "git" in rest and "archive" in rest):
                out.append("$(%s)" % prog)
            continue
        if prog == "xargs":  # R6-COR-067: the operands arrive on stdin, so the targets cannot be known
            rest = [w for w in words[1:] if not w.startswith("-")]
            if rest and (os.path.basename(rest[0]) in ALL_OPERANDS | LAST_OPERAND | {"tee", "dd", "truncate", "sed"}):
                out.append("$(xargs %s)" % os.path.basename(rest[0]))
            continue
        if prog == "find":  # H3: -fprint/-fprint0/-fprintf/-fls FILE write FILE
            out.extend(words[k + 1] if k + 1 < len(words) else "" for k, w in enumerate(words) if w in FIND_FILE_ACTIONS)
        if prog == "find" and any(w in ("-delete", "-exec", "-execdir", "-ok", "-okdir") for w in words):
            out.append("$(find %s)" % " ".join(words[1:3]))  # matched files are only known at run time
            continue
        if prog in ("diff", "sdiff") or (prog == "git" and "archive" not in words):
            out.extend(_output_targets(words, prog))
        if prog.startswith("git-") and prog[4:] in GIT_DASHED:
            words = ["git", prog[4:]] + words[1:]
            prog = "git"
        if prog == "git":
            out.extend(_git_archive_output(words))
        elif prog in TAR_NAMES:
            out.extend(_tar_targets(words))
        elif prog == "cd":
            out.append(("cd", words[1] if len(words) > 1 else "~"))
        elif prog in SHELLS and _depth < TEXT_LIMIT_DEPTH:
            code = words[1:] if prog == "eval" else (
                [words[words.index("-c") + 1]] if "-c" in words[:-1] else [])
            for c in code:
                inner = write_targets(c, _depth + 1)
                if inner is None:
                    return None
                out.extend(inner)
        elif prog == "tee":
            out.extend(_operands(words, prog))
        elif prog == "sed":
            out.extend(_sed_targets(words))
            files, runs, known = _sed_writes(words, joined=True)  # H3: w FILE, s///w FILE; a script the guard cannot read
            out.extend(files)
            if runs or not known:
                out.append("$(sed)")
        elif prog == "dd":
            out.extend(w[3:] for w in words[1:] if w.startswith("of="))
        elif prog in ("cp", "mv"):
            target = [w.split("=", 1)[1] for w in words if w.startswith("--target-directory=")]
            ti = [k for k, w in enumerate(words) if w == "-t" and k + 1 < len(words)]
            target += [words[k + 1] for k in ti] + [w[2:] for w in words[1:] if w.startswith("-t") and len(w) > 2]
            ops = [w for k, w in enumerate(words) if w in _operands(words, prog) and (k - 1) not in ti]
            if target:
                out.extend(target + (ops if prog == "mv" else []))
            elif prog == "mv":
                out.extend(ops)
            else:
                out.extend(ops[-1:])
        elif prog in LAST_OPERAND:
            out.extend(_operands(words, prog)[-1:])
        elif prog in ALL_OPERANDS or prog == "truncate":
            out.extend(_operands(words, prog))
    return out


def check_write_targets(command, root, allowed, cwd):
    """None if every write the command makes stays inside the repository (and the task's paths
    when given; temporary folders are always fine), else a reason."""
    command = _join_continuations(command)
    resolved = resolve_variables(command, cwd or root)
    reason = _check_write_targets(command, resolved, root, allowed, cwd)
    if not reason and resolved is not command and may_reset_variables(command):
        reason = _check_write_targets(command, command, root, allowed, cwd)  # PAIR40 H5: the values may not hold
    return reason


def _check_write_targets(command, resolved, root, allowed, cwd):
    targets = write_targets(resolved, _stripped=resolved is not command)
    if targets is None:
        return "cannot parse this command to check where it writes" if allowed else None
    here = cwd or root
    # `cd "$H" || exit`: the cd may fail and the shell stays where it was, so what follows is not in $H
    cd_may_fail = resolved is not command and bool(re.search(r"\bcd\s+(?:--\s+)?[\"']?\$[^;&\n|]*\|\|", command))
    for t in targets:
        if isinstance(t, tuple):  # cd DIR
            d = t[1]
            if d == "-" or "$" in d or "`" in d or cd_may_fail or CD_UNTRACKED(d, command):
                here = None
            elif here is not None or os.path.isabs(os.path.expanduser(d)):
                here = os.path.join(here or "/", os.path.expanduser(d))
            continue
        if t.startswith(DEVICE_OK):
            continue
        t = PID_RE.sub("0", t)  # `$$` and `$PPID` are only digits: the rest of the path is checked as written
        if not t or "$" in t or "`" in t or t.startswith(("<(", ">(")) or (here is None and not os.path.isabs(
                os.path.expanduser(t))):
            if allowed and t == TAR_RUNS_PROGRAM:
                return "tar runs a program here, so the guard cannot tell where it writes: %s" % t[2:-1]
            if allowed and t == TAR_DELETES:
                return "tar deletes files here, and the guard does not check which: %s" % t[2:-1]
            if allowed:
                return ("cannot tell where this command writes (%r); with task paths set, write to a "
                        "literal path inside them" % (t or "?"))
            continue
        if resolved is not command and touches_dot_git(t):  # a variable that holds a path into a .git directory
            return "commands may not write into the .git directory"
        reason = check_edit_path(t, root, allowed, here)
        if reason:
            return "this command writes to %s: %s" % (t, reason)
    return None


# ---------------------------------------------------------------- destructive commands (lane policy)
#
# "A prompt is advice, a hook is enforcement." The rules below are the lane policy of `pai round launch`
# (round_guard.py turns it on with --strict-destructive; plain pai-swarm workers keep the older, looser
# behaviour). Shared /tmp may be written to but nothing may be deleted from it, and a process may only be
# killed by the exact pid its owner recorded:
#   - rm/rmdir/unlink/shred/find -delete/find -exec rm/xargs rm/rsync --delete: every target must be a LITERAL
#     path (no glob, brace, variable, command substitution) strictly inside the worktree, the lane's own folders
#     (--lane-dir: work, handoff) or a PRIVATE temporary folder (the process's TMPDIR, only when it lies strictly inside
#     one of those folders: the headless run's <work>/headless/<run>.tmp does; the shared /tmp, $HOME, a folder another
#     tool or lane set in TMPDIR does not, and then it makes nothing deletable);
#   - pkill, killall, kill with a command substitution or a variable, kill -1/0/1, `... | xargs kill`: refused;
#   - tmux kill-server/kill-session/kill-window/kill-pane only with `-S <socket inside a lane folder>`.
# A program that deletes on its own (a script, python -c, a build tool) is not inspected: the hook sees tool calls.

DELETERS = {"rm", "rmdir", "unlink", "shred"}
KILLERS = {"pkill", "killall", "killall5"}
TMUX_KILLS = ("kill-server", "kill-session", "kill-window", "kill-pane")
SHARED_TMP = ("/", "/tmp", "/var/tmp", "/usr/tmp", "/dev/shm")
SHELL_KEYWORDS = {"{", "}", "if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!", "time"}
WRAP_VALUE_OPTS = {"nice": {"-n", "--adjustment"}, "ionice": {"-c", "-n", "-p", "-P", "-u"},
                   "timeout": {"-s", "-k", "--signal", "--kill-after"}, "stdbuf": {"-i", "-o", "-e"},
                   "env": {"-u", "-C", "--unset", "--chdir"}, "exec": {"-a"}, "time": {"-f", "-o", "--format", "--output"},
                   "sudo": {"-u", "-g", "-h", "-p", "-C", "-D", "-r", "-t", "-U", "-R", "-T"}}
XARGS_VALUE_OPTS = {"-I", "-n", "-P", "-d", "-E", "-s", "-L", "-a", "-J", "--max-args", "--max-procs", "--delimiter"}
GLOB_CHARS = set("*?[]{}$`")
EXEC_FLAGS = {"-exec", "-execdir", "-ok", "-okdir"}
OP_SPLIT_RE = re.compile(r"&&|\|\||;;|\|&|&>>|&>|>>|<<<|<<|>&|>\||<>|[;&|()<>]")
SUBST_RE = re.compile(r"`([^`]*)`")
STRICT_HELP = ("Clean up only the exact paths you created and the exact pids you started, using the literal values you "
               "noted down when you made them; never a pattern, never a lookup by name.")
OPT_VALUE.setdefault("shred", set()).update({"-n", "--iterations", "-s", "--size", "--random-source"})


def private_tmp(environ=None, lane_dirs=()):
    """The process's TMPDIR as a real path when it is a private folder of THIS lane: strictly inside one of
    LANE_DIRS (the worktree, --lane-dir/--extra folders). None when it is unset, relative, a shared folder like /tmp,
    or anywhere else: a TMPDIR that a caller (a verify run, another lane, $HOME) happened to set is not the lane's own."""
    d = (environ if environ is not None else os.environ).get("TMPDIR", "")
    if not d or not os.path.isabs(d):
        return None
    real = _real(d)
    if any(real == _real(s) for s in SHARED_TMP):
        return None
    for lane in lane_dirs:
        top = _real(lane)
        if top != "/" and real.startswith(top.rstrip("/") + "/"):
            return real
    return None


def _inner_substitutions(word):
    """The command texts inside $( ... ) and `...` of one (quoted) word."""
    out, i = [], 0
    while True:
        j = word.find("$(", i)
        if j < 0:
            break
        depth, k = 1, j + 2
        while k < len(word) and depth:
            depth += {"(": 1, ")": -1}.get(word[k], 0)
            k += 1
        out.append(word[j + 2:k - 1 if depth == 0 else k])
        i = k
    return out


def _stream(command):
    """Events [("cmd", words, has_substitution) | ("open",) | ("close",)] or None when it cannot be parsed. The
    parentheses of a find expression and the semicolon that ends its -exec stay inside the find command."""
    text = _strip_heredocs(command).replace("\n", " ; ")
    text = SUBST_RE.sub(lambda m: " $(" + m.group(1) + ") ", text)
    lex = shlex.shlex(text, posix=True, punctuation_chars=";&|()<>")
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        toks = list(lex)
    except ValueError:
        return None
    # the lexer joins neighbouring operator characters ("));" "&&(" ): split them into single operators
    toks = [x for t in toks for x in (OP_SPLIT_RE.findall(t) if set(t) <= set(";&|()<>") else [t])]
    ev, cur, subst = [], [], False
    state = {"par": 0, "exec": False}

    def flush():
        nonlocal cur, subst
        if cur:
            ev.append(("cmd", cur, subst))
        cur, subst = [], False
        state["par"], state["exec"] = 0, False

    def is_find():
        w = _strip_prefix(cur)
        return bool(w) and os.path.basename(w[0]) == "find"
    i = 0
    while i < len(toks):
        t, nxt = toks[i], (toks[i + 1] if i + 1 < len(toks) else "")
        if t.endswith("$") and nxt == "(":
            subst = True
            if t != "$":
                cur.append(t[:-1])
            flush()
        elif t in ("(", ")") and is_find() and (t == "(" or state["par"] > 0):
            state["par"] += 1 if t == "(" else -1
            cur.append(t)
        elif t == "(":
            flush()
            ev.append(("open",))
        elif t == ")":
            flush()
            ev.append(("close",))
        elif t == ";" and is_find() and state["exec"]:
            cur.append(t)
            state["exec"] = False
        elif t in (";", "&&", "||", "|", "|&", "&", ";;"):
            flush()
        elif t and t[0] in "<>" and set(t) <= set("<>&|"):
            if cur and len(cur[-1]) == 1 and cur[-1].isdigit():
                cur.pop()  # the fd of 2>&1 / 2>file
            if t == "<<<" and nxt:
                cur.append("\x00stdin")  # a here-string: the next word is data on stdin, not an argument
                i += 1
            elif t in ("<", ">") and nxt == "(":
                pass  # process substitution: the parenthesis opens a command list that is checked like any other
            elif t not in ("<<<",) and nxt.startswith("&") is False and nxt and not (t.endswith("&") and (nxt.isdigit() or nxt == "-")):
                i += 1  # the redirection target is not an argument
            elif t.endswith("&") and (nxt.isdigit() or nxt == "-"):
                i += 1
        else:
            if t == "+" and cur and cur[-1] == "{}" and state["exec"]:
                state["exec"] = False
            if t in EXEC_FLAGS and is_find():
                state["exec"] = True
            cur.append(t)
            if "$(" in t:
                subst = True
                for inner in _inner_substitutions(t):
                    ev.append(("sub", inner))
        i += 1
    flush()
    return ev


def _strip_prefix(words):
    """The command words without leading shell keywords, VAR=x assignments and wrappers (sudo, env, nohup, nice -n 5, ...)."""
    w = list(words)
    while w:
        head = os.path.basename(w[0])
        if w[0] in SHELL_KEYWORDS and w[0] != "time":  # `time -p cmd`: time is a wrapper with options, like nice
            w = w[1:]
        elif w[0] == "function":
            w = w[2:]
        elif re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w[0]):
            w = w[1:]
        elif head in WRAPPERS or head in ("setsid", "chrt", "ionice", "unbuffer"):
            takes = WRAP_VALUE_OPTS.get(head, set())
            w = w[1:]
            first = head == "timeout"
            while w and (w[0].startswith("-") or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w[0])
                         or (first and re.match(r"^[0-9.]+[smhd]?$", w[0]))):
                if re.match(r"^[0-9.]+[smhd]?$", w[0]):
                    first = False
                if w[0] in takes:
                    w = w[1:]
                w = w[1:]
            if head == "chrt" and w and re.fullmatch(r"[0-9]+", w[0]):
                w = w[1:]  # `chrt -r 10 cmd`: the priority is a word of its own
        else:
            break
    return w


class _Lane:
    def __init__(self, root, dirs, cwd):
        self.dirs = sorted({_real(d) for d in [root] + list(dirs) if d})
        self.here = cwd or root
        self.stack = []


def _delete_target(t, lane, allow_root=False, verb="delete"):
    """None if deleting T is allowed, else a reason."""
    if any(c in GLOB_CHARS for c in t):
        return ("`%s %s`: a pattern, brace, variable or command substitution can reach files you did not create. "
                "%s" % (verb, t, STRICT_HELP))
    p = os.path.expanduser(t)
    if lane.here is None and not os.path.isabs(p):
        return "cannot tell where the working directory is for `%s %s`; use an absolute path. %s" % (verb, t, STRICT_HELP)
    p = os.path.join(lane.here or "/", p)  # not abspath(): `link/../x` is not `x` when link is a symlink
    rp = os.path.realpath  # not _real(): its abspath() collapses `link/..` lexically before the symlink is resolved
    real = rp(p) if t.endswith("/") or os.path.basename(p) in (".", "..") else os.path.join(rp(os.path.dirname(p)), os.path.basename(p))
    if real in lane.dirs:  # every folder first: a private TMPDIR inside the work folder is a lane folder itself
        if allow_root:
            return None
        return "`%s %s` would remove a lane folder itself. Remove files inside it, by literal path." % (verb, t)
    if any(_under(real, d) for d in lane.dirs):
        return None
    return ("`%s %s` is outside this lane's folders (worktree, work, handoff, private TMPDIR). The shared /tmp can be written "
            "but nothing in it may be deleted, whoever created it. %s" % (verb, t, STRICT_HELP))


def _check_kill(words, subst):
    if subst:
        return "kill with a command substitution can hit other lanes' processes. " + STRICT_HELP
    pids, i, after = [], 1, False
    while i < len(words):
        a = words[i]
        if after or not a.startswith("-") or a == "-":
            pids.append(a)
        elif a == "--":
            after = True
        elif re.match(r"^-0*1$", a):
            return "kill -1 signals every process you own. " + STRICT_HELP
        elif a in ("-s", "-n", "-q", "--signal"):
            i += 1
        i += 1
    for a in pids:
        if a == "$!":
            continue
        if any(c in GLOB_CHARS for c in a) or not re.match(r"^(%\d+|-?\d+)$", a):
            return "kill %s: only literal pids are allowed. %s" % (a, STRICT_HELP)
        if re.match(r"^-?\d+$", a) and int(a.lstrip("-")) in (0, 1):
            return "kill %s would signal init or every process of your group. %s" % (a, STRICT_HELP)
    return None


def _check_tmux(words, lane, in_find=False):
    i, sock, named = 1, None, False
    while i < len(words) and words[i].startswith("-"):
        w = words[i]
        if w == "-S" and i + 1 < len(words):
            sock, i = words[i + 1], i + 1
        elif w.startswith("-S") and len(w) > 2:
            sock = w[2:]
        elif w == "-L" or (w.startswith("-L") and len(w) > 2):
            named = True
            i += 1 if w == "-L" else 0
        elif w in ("-f", "-c", "-T"):
            i += 1
        i += 1
    sub = words[i] if i < len(words) else ""
    if not (len(sub) >= 6 and any(k.startswith(sub) for k in TMUX_KILLS)) and sub not in TMUX_KILLS:
        return None
    if in_find and sock == "{}":
        return None  # a socket found by `find <lane folder> -type s -exec tmux -S {} ...`
    if sock is None or named or any(c in GLOB_CHARS for c in sock):
        return ("tmux %s without `-S <literal socket>` stops the default or a shared tmux server, which other lanes use. "
                "Use `tmux -S <the socket you started, inside your lane folder> %s`. %s" % (sub, sub, STRICT_HELP))
    return _delete_target(sock, lane, verb="tmux -S")


def _check_find(words, lane, depth):
    i = 1
    while i < len(words) and (words[i] in ("-H", "-L", "-P") or words[i].startswith("-O") or words[i] == "-D"):
        i += 2 if words[i] == "-D" else 1
    starts = []
    while i < len(words) and not (words[i].startswith("-") or words[i] in ("(", "!", ")")):
        starts.append(words[i])
        i += 1
    expr = words[i:]
    follow = {w for w in words[1:i] if w in ("-L", "-H")} | ({"-L"} if "-follow" in expr else set())
    clauses, j = [], 0
    while j < len(expr):
        if expr[j] in EXEC_FLAGS:
            k = j + 1
            while k < len(expr) and not (expr[k] == ";" or (expr[k] == "+" and expr[k - 1] == "{}")):
                k += 1
            clauses.append(expr[j + 1:k])
            j = k
        j += 1
    if "-delete" not in expr and not clauses:
        return None
    if "-delete" not in expr and not any(
            (lambda h: bool(h) and os.path.basename(h[0]) in DELETERS | KILLERS | SHELLS | {"kill", "tmux", "find", "rsync", "xargs", "trap"})(_strip_prefix(c))
            for c in clauses):
        return None  # a find that only reads (-exec grep/ls/stat ...) may start anywhere
    if "-L" in follow:
        return ("`find -L` (or -follow) with -delete or -exec rm can follow a symlink out of the lane's folders. "
                "Drop -L and name the folders to clean literally. %s" % STRICT_HELP)
    for s in starts or ["."]:
        if "-H" in follow and not s.endswith("/"):
            s += "/"  # -H follows a symlink given on the command line: judge the folder it points to
        reason = _delete_target(s, lane, allow_root=True, verb="find")
        if reason:
            return reason
    for c in clauses:
        reason = _check_words(c, False, lane, depth + 1, in_find=True)
        if reason:
            return reason
    return None


def _wrapper_chdir(words):
    """True when a wrapper in front of the command changes its working directory (env -C DIR, env --chdir=DIR, sudo -D DIR)."""
    rest = _strip_prefix(words)
    prefix = words[:len(words) - len(rest)]
    return any(w in ("-C", "-D") or w.startswith("--chdir") for w in prefix[1:]) and bool(prefix) and os.path.basename(prefix[0]) in WRAPPERS


def _check_words(words, subst, lane, depth, in_find=False):
    if _wrapper_chdir(words):
        saved, lane.here = lane.here, None  # relative targets are relative to a directory the hook cannot know
        try:
            return _check_words_inner(words, subst, lane, depth, in_find)
        finally:
            lane.here = saved
    return _check_words_inner(words, subst, lane, depth, in_find)


def _check_words_inner(words, subst, lane, depth, in_find=False):
    words = _strip_prefix(words)
    if not words:
        return None
    prog = os.path.basename(words[0])
    if prog in DELETERS:
        if subst:
            return "`%s` with a command substitution can reach files you did not create. %s" % (prog, STRICT_HELP)
        for t in _operands(words, prog):
            if in_find and t == "{}":
                continue
            reason = _delete_target(t, lane, verb=prog)
            if reason:
                return reason
    elif prog in KILLERS or prog in TMUX_KILLS:
        return ("`%s` matches processes by name, which includes other lanes' processes and the owner's. Stop only what you "
                "started: `kill <pid>` with the literal pid you recorded when you started it. %s" % (prog, STRICT_HELP))
    elif prog == "kill":
        return _check_kill(words, subst)
    elif prog == "tmux":
        return _check_tmux(words, lane, in_find)
    elif prog == "find":
        return _check_find(words, lane, depth)
    elif prog == "rsync" and any(w.startswith(("--delete", "--remove-source-files")) for w in words):
        for t in _operands(words, prog):
            reason = _delete_target(t, lane, allow_root=True, verb="rsync --delete")
            if reason:
                return reason
    elif prog == "xargs":
        rest, i = [], 1
        while i < len(words):
            w = words[i]
            if w.startswith("-") and len(rest) == 0:
                i += 2 if w in XARGS_VALUE_OPTS else 1
                continue
            rest.append(w)
            i += 1
        head = os.path.basename(_strip_prefix(rest)[0]) if _strip_prefix(rest) else ""
        if head in DELETERS | KILLERS | SHELLS | {"kill", "tmux", "find"}:
            return ("`xargs %s` takes its targets from another command's output, so they cannot be checked and may include "
                    "files or processes of other lanes. Name each target literally: `%s PATH1 PATH2`. %s"
                    % (head, head, STRICT_HELP))
    elif prog in SHELLS and depth < TEXT_LIMIT_DEPTH:
        code = []
        if prog == "eval":
            code = [" ".join(words[1:])]
        else:
            for k, w in enumerate(words[1:], 1):
                if re.match(r"^-[A-Za-z]*c[A-Za-z]*$", w):
                    rest = [x for x in words[k + 1:] if not x.startswith("-")]
                    code = rest[:1]
                    break
            else:
                opts = []
                for x in words[1:]:
                    if not x.startswith("-"):
                        break
                    opts.append(x)
                operands = [x for x in words[1:] if not x.startswith("-") and x != "\x00stdin"]
                if not operands or "\x00stdin" in words or any(re.match(r"^-[A-Za-z]*s[A-Za-z]*$", x) for x in opts):
                    return ("`%s` reading its program from stdin (a pipe, here-string or here-document) cannot be checked for "
                            "what it deletes or kills. Run the commands directly, one by one. %s" % (prog, STRICT_HELP))
        for c in code:
            reason = check_destructive_lane(c, lane, depth + 1, in_find)
            if reason:
                return reason
    elif prog == "trap":
        ops = [x for x in words[1:] if not x.startswith("-")]
        if len(ops) >= 2 and depth < TEXT_LIMIT_DEPTH:
            reason = check_destructive_lane(ops[0], lane, depth + 1, in_find)
            if reason:
                return reason
    elif prog == "cd":
        d = words[1] if len(words) > 1 else "~"
        if d == "-" or any(c in GLOB_CHARS for c in d):
            lane.here = None
        else:
            lane.here = os.path.join(lane.here or "/", os.path.expanduser(d)) if (lane.here or os.path.isabs(
                os.path.expanduser(d))) else None
    elif prog in ("pushd", "popd"):
        lane.here = None
    return None


def check_destructive_lane(command, lane, depth=0, in_find=False):
    if depth > TEXT_LIMIT_DEPTH:
        return "command nesting too deep to check"
    if "$'" in command and re.search(r"\b(rm|rmdir|unlink|shred|find|xargs|pkill|killall|kill|tmux|rsync)\b", command):
        return "ANSI-C quoting ($'...') hides what this command deletes or kills; use plain quotes"
    ev = _stream(command)
    if ev is None:
        if re.search(r"\b(rm|rmdir|unlink|shred|find|xargs|pkill|killall|kill|tmux|rsync)\b", command):
            return "cannot parse this command to check what it deletes or kills (unbalanced quotes?); simplify it"
        return None
    for e in ev:
        if e[0] == "open":
            lane.stack.append(lane.here)
        elif e[0] == "close":
            if lane.stack:
                lane.here = lane.stack.pop()
        elif e[0] == "sub":
            reason = check_destructive_lane(e[1], lane, depth + 1, in_find)
            if reason:
                return reason
        else:
            reason = _check_words(e[1], e[2], lane, depth, in_find)
            if reason:
                return reason
    return None


def check_destructive(command, root, lane_dirs, cwd, tmpdir=None):
    """None if the command deletes and kills only what the lane policy allows, else a reason that says what to do instead.
    TMPDIR counts as a lane folder only when it is private: strictly inside the worktree or one of the lane folders."""
    dirs = list(lane_dirs or [])
    tops = [root] + dirs
    priv = private_tmp(None, tops) if tmpdir is None else (private_tmp({"TMPDIR": tmpdir}, tops) if tmpdir else None)
    if priv:
        dirs.append(priv)
    # PAIR42: as in 1.1.1, a delete or kill target must be a literal path; no variable is read for it (the PAIR40 reading
    # of "certain" variables took values bash does not hold: after `&&` at a line end, in a comment, after `. file`).
    return check_destructive_lane(command, _Lane(root, dirs, cwd))


# ---------------------------------------------------------------- entry points

def _parse(argv):
    root, allowed, rest = None, [], []
    i = 0
    while i < len(argv):
        if argv[i] == "--root":
            root = argv[i + 1]
            i += 2
        elif argv[i] == "--allow":
            allowed.append(argv[i + 1])
            i += 2
        else:
            rest.append(argv[i])
            i += 1
    return root, allowed, rest


class _BashContext:
    """What the checks of one Bash hook call need: the worktree, the task's paths, the hook's cwd, the lane's folders."""

    def __init__(self, root, allowed, cwd, lane_dirs, strict):
        self.root, self.allowed, self.cwd, self.lane_dirs, self.strict = root, allowed, cwd, lane_dirs, strict
        self.places = [root] + lane_dirs

    def scratch(self, body):
        return lambda: scratch_applies(body, self.root, self.allowed, self.cwd)

    def write_kill_rules(self, text):
        reason = check_write_targets(text, self.root, self.allowed, self.cwd) or (
            check_destructive(text, self.root, self.lane_dirs, self.cwd) if self.strict else None)
        if not reason and "<<" in text:  # PAIR40 H1, H3: once more as bash reads its here-documents (only refuses more)
            view = _bash_view(text)
            if view != text:
                reason = check_write_targets(view, self.root, self.allowed, self.cwd) or (
                    check_destructive(view, self.root, self.lane_dirs, self.cwd) if self.strict else None)
                if reason and reason.startswith(CANNOT_PARSE):
                    reason = None  # the view is an extra reading: what it cannot parse was read by the others
        return reason

    def script_rules(self, text, whole=None):
        """H1: a script is read with the rules of a typed command, not only the git rules: where it writes and, with
        --strict-destructive, what it deletes and kills. These are 1.1.1 rules (1.1.0 read a script with the git rules
        only), so when TEXT cannot be parsed as a whole they are not a refusal by themselves. Then WHOLE (the script with
        its `#` lines, as a typed command is read) is tried: a `#` line inside a quote that spans lines is part of the
        string (`echo 'a` then `# b'; pkill x` runs the pkill). When that cannot be parsed either (an apostrophe in a
        comment at the end of a line, `ls # it's`, which bash skips), each line of TEXT (continued lines joined) is read
        on its own, and a line that cannot be parsed on its own is left to the git rules, as in 1.1.0. Read on its own, a
        line does not see a `cd` or a variable set on an earlier line."""
        reason = self.write_kill_rules(text)
        if not (reason and reason.startswith(CANNOT_PARSE)):
            return reason
        if whole is not None and whole != text:
            reason = self.write_kill_rules(_join_continuations(whole))
            if reason and not reason.startswith(CANNOT_PARSE):
                return reason  # allowed as a whole: the lines are still read (an apostrophe in a comment may quote them)
        for line in _join_continuations(text).split("\n"):
            reason = self.write_kill_rules(line) if line.strip() else None
            if reason and not reason.startswith(CANNOT_PARSE):
                return reason
        return None


CANNOT_PARSE = "cannot parse this command"  # the start of the reasons of check_write_targets and check_destructive for it


def _checks_v110(command, ctx):
    """The checks of 1.1.0's hook, in its order, on COMMAND (the joined lines of what was typed): the git rules (with the
    scripts written by a here-document, read by _script_text_v110), where it writes, the scripts on disk it runs (the git
    rules on _script_text_v110), and with --strict-destructive what it deletes and kills."""
    reason = check_command(command, apply_ok=ctx.scratch(command), scratch=ctx.scratch) or check_write_targets(
        command, ctx.root, ctx.allowed, ctx.cwd)
    if not reason:
        reason = check_existing_scripts(command, ctx.cwd, ctx.places, scratch=ctx.scratch)
    if not reason and ctx.strict:
        reason = check_destructive(command, ctx.root, ctx.lane_dirs, ctx.cwd)
    return reason


def _checks_v111(raw, command, ctx):
    """The checks 1.1.1 adds (PAIR39: hook_main runs them only after _checks_v110 allowed, so they only refuse more):
    the checks of 1.1.0 once more on the typed command read by _script_text_v111 (its `#` lines dropped, so an apostrophe
    in one does not quote the lines after it; a backslash after a comment does not join), and the scripts it writes or
    runs read with the rules of a typed command (check_written_scripts_extra, check_existing_scripts with EXTRA)."""
    texts = [command]
    typed = _join_continuations(_script_text_v111(raw))
    if typed != command:  # the checks of 1.1.0 on it; where it writes, deletes and kills read as in a script (H1)
        reason = (check_command(typed, apply_ok=ctx.scratch(typed), scratch=ctx.scratch) or ctx.script_rules(typed, command)
                  or check_existing_scripts(typed, ctx.cwd, ctx.places, scratch=ctx.scratch))
        if reason:
            return reason
        texts.append(typed)
    for text in texts:
        reason = check_written_scripts_extra(text, ctx.script_rules) or check_existing_scripts(
            text, ctx.cwd, ctx.places, scratch=ctx.scratch, extra=ctx.script_rules)
        if reason:
            return reason
    return None


def hook_main(mode, argv):
    root, allowed, _ = _parse(argv)
    try:
        data = json.load(sys.stdin)
    except Exception as e:  # noqa: BLE001
        block("could not read hook input (%s)" % e)
    tool = data.get("tool_name", "")
    tin = data.get("tool_input") or {}
    cwd = data.get("cwd") or root or os.getcwd()
    root = root or os.environ.get("CLAUDE_PROJECT_DIR") or cwd
    if mode == "bash":
        raw = tin.get("command", "")
        _GIT_LISTS_TYPED[0] = not re.search(r"[$`]|[<>]\(", raw)  # PAIR42: the list forms of git only for such text
        # PAIR40: a provably simple command (no quotes, backslashes, substitutions, here-documents...: provably_simple) is
        # read without its comments, which bash does not run; any other command is read whole, as 1.1.0 read it.
        raw = cut_simple_comments(raw) or raw
        lane_dirs = [argv[k + 1] for k, a in enumerate(argv[:-1]) if a == "--lane-dir"]
        ctx = _BashContext(root, allowed, cwd, lane_dirs, "--strict-destructive" in argv)
        command = _join_continuations(raw)  # what the shell reads: every check sees the joined lines
        # PAIR39: the checks of 1.1.0, on the text 1.1.0 read; what they refuse is refused. Nothing is cut from the command.
        # The checks 1.1.1 adds run only when those allow, so they can only refuse more.
        reason = _checks_v110(command, ctx) or _checks_v111(raw, command, ctx)
        if not reason and "<<" in raw:  # PAIR40 H1, H3: once more as bash reads its here-documents (only refuses more)
            view = _join_continuations(_bash_view(raw))
            if view != command:
                reason = _checks_v110(view, ctx)
                if reason and reason.startswith(CANNOT_PARSE):
                    reason = None  # the view is an extra reading: what it cannot parse was read by the others
        if not reason and "<<" in raw and _odd_delimiter(raw):
            with _whole_word_delimiters():  # `<<E-1`: once more, with E-1 as the delimiter the shell reads
                command = _join_continuations(raw)
                reason = _checks_v110(command, ctx) or _checks_v111(raw, command, ctx)
    else:
        path = tin.get("file_path") or tin.get("notebook_path") or tin.get("path")
        reason = check_edit_path(path, root, allowed, cwd)
    if reason:
        block(reason + " [%s]" % tool)
    sys.exit(0)


def _find_real(name):
    here = os.path.dirname(os.path.abspath(sys.argv[0]))
    shim_dir = os.environ.get("PAI_SHIM_DIR", "")
    parts = [p for p in os.environ.get("PATH", "").split(os.pathsep)
             if p and _real(p) not in (_real(here), _real(shim_dir) if shim_dir else "")]
    return shutil.which(name, path=os.pathsep.join(parts))


def shim_main(argv):
    name, args = argv[0], argv[1:]
    if name in GH_NAMES:
        block("`%s` is disabled for pai-swarm workers" % name)
    # PAIR42: the shim gets the words git gets (no shell between), so the list forms are read-only unless GIT_* is set
    reason = check_git_args(args, lists_ok=not any(k.startswith("GIT_") for k in os.environ))
    if reason:
        block(reason)
    real = os.environ.get("PAI_REAL_GIT") or _find_real("git")
    if not real:
        block("real git not found")
    os.execv(real, [real] + args)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    mode = sys.argv[1]
    try:
        if mode in ("bash", "edit"):
            hook_main(mode, sys.argv[2:])
        elif mode == "shim":
            shim_main(sys.argv[2:])
        else:
            block("unknown mode %r" % mode)
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001  fail closed
        block("guard error: %r" % e)


if __name__ == "__main__":
    main()
