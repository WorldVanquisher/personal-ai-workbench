"""The `pai` command: workbench commands (pai run, status, task, ...) go to the workbench, every
other command to PAI's own command line (pai/cli.py).

Two ways in, one routing:
  - bin/pai.py, used by bin/pai and bin/pai.cmd in a release archive or a checkout; the
    workbench is swarm/ beside pai/;
  - the `pai` console script of an installed package (`uv tool install ...`, pip); the
    workbench modules ship inside the package as pai/_workbench/.

`pai edit FILE.md` (the one-file browser editor, swarm/mdserver/edit.py) needs neither tmux nor
the task runner, so it is routed before anything else and runs on native Windows too.

Kept importable on old Pythons: on anything older than 3.11, every command ends in the version
message of pai/__main__.py.
"""
import os
import runpy
import sys

# PAI's own commands (init PROJECT --vault ..., doctor PROJECT, doctor --agents, check, context,
# handoff, install) always stay with the pai package. The workbench needs tmux, so on native
# Windows only PAI's own commands run.
WORKBENCH = {"run", "status", "attach", "logs", "trust", "resume", "pr", "next", "cleanup", "setup", "config", "jev",
             "server", "task", "paste", "web", "guide", "inspect", "recover", "worktree", "plan"}
WORKBENCH |= {"round", "decide"}  # R6 round lane: pai round ..., pai decide ...
PACKAGE = os.path.dirname(os.path.abspath(__file__))
NATIVE_WINDOWS = os.name == "nt"

QUICKSTART = """pai: run Claude Code and Codex on your Git repository, one task note per lane.

Try it first, offline (a synthetic project and a FAKE worker; no account needed):
  pai guide                plan -> dispatch -> status -> handoff in a disposable folder

Start here, inside your Git checkout (the workbench; docs/FIRST-USE.md walks these):
  pai doctor               check tools, agent logins and remote access (changes nothing)
  pai init                 set this repository up (asks; Enter keeps each suggested value)
  pai task new "TITLE"     preview a task note; add --write to save it
  pai run --dry-run        show what a run would do (changes nothing)
  pai run                  start the agents; then pai status, pai trust, pai attach LANE
  pai web                  the run in your browser: every lane's screen, typing, pasting, notes
  pai edit NOTE.md         one Markdown file in your browser, with a live preview

All commands: pai --help.  Guide: %s"""
WINDOWS_NOTE = """pai on native Windows: project context and handoffs (pai init PROJECT --vault ..., pai doctor --agents,
pai context, pai handoff) and the browser editor (pai edit NOTE.md) run here. The workbench
(pai run, status, task, web, ...) needs tmux: install pai inside WSL (Ubuntu) and run it there, in
a checkout under the Linux file system."""


def workbench_dir():
    """The folder holding workbench.py: pai/_workbench in an installed package, else swarm/ beside
    pai/ (release archive, checkout); None when neither is there."""
    for d in (os.path.join(PACKAGE, "_workbench"), os.path.join(os.path.dirname(PACKAGE), "swarm")):
        if os.path.isfile(os.path.join(d, "workbench.py")):
            return d
    return None


def registered(d=None):
    """The workbench commands with their own parser, from swarm/subcommands.py (R7-RUL-001): a lane adding one
    adds a line there, not here. Read by path, without importing the workbench; empty when it is not there."""
    import importlib.util
    d = workbench_dir() if d is None else d
    path = os.path.join(d, "subcommands.py") if d else None
    if not path or not os.path.isfile(path):
        return set()
    spec = importlib.util.spec_from_file_location("_pai_subcommands", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return set(mod.COMMANDS)


WORKBENCH |= registered()
LISTED = {"worktree", "plan", "round", "decide"}  # named in the hand-written `pai --help` lines below


def _more():
    """The `pai --help` line for registered commands that the hand-written list does not name yet."""
    more = [n for n in sorted(registered()) if n not in LISTED]
    return "    %s (`pai COMMAND --help`)\n" % ", ".join(more) if more else ""


def editor():
    """edit.py of the one-file browser editor (the workbench's mdserver/), or None."""
    d = workbench_dir()
    path = os.path.join(d, "mdserver", "edit.py") if d else None
    return path if path and os.path.isfile(path) else None


def guide():
    d = workbench_dir()
    if d and os.path.basename(d) == "_workbench":
        return os.path.join(d, "WORKBENCH.md")
    return "swarm/WORKBENCH.md in this folder."


# `pai init` is PAI's own one-step setup (pai/cli.py, docs/INIT.md; D-INIT-1 = A). The workbench's init, which saves only
# the workbench's project defaults, keeps the forms scripts already use: the options only it acts on, `--no-input`,
# `--update` and its own `--jev ask|skip`. An option of the one-step flow or of the older core form wins over those.
# `--project` is no init option at all: pai/cli.py refuses it and names the command to type.
INIT_CORE_FLAGS = {"--yes", "--new", "--clone", "--where", "--api", "--edit", "--remote-url", "--no-manual",
                   "--vault", "--memory", "--inbox", "--project"}
INIT_WORKBENCH_FLAGS = {"--no-input", "--update", "--tasks", "--worktree-root", "--workers", "--remote"}


def _jev_values(rest):
    for i, a in enumerate(rest):
        if a.startswith("--jev="):
            yield a.split("=", 1)[1]
        elif a == "--jev" and i + 1 < len(rest):
            yield rest[i + 1]


def _workbench_init(rest):
    names = {a.split("=")[0] for a in rest}
    values = set(_jev_values(rest))
    if INIT_CORE_FLAGS & names or values & {"none", "store", "file", "env"}:
        return False
    return bool(INIT_WORKBENCH_FLAGS & names or values & {"ask", "skip"})


def workbench_command(args):
    if not args or args[0].startswith("-"):
        return None
    cmd, rest = args[0], args[1:]
    if cmd in WORKBENCH:
        return cmd
    if cmd == "init" and _workbench_init(rest):
        return cmd
    if cmd == "doctor" and "--agents" not in rest and not _positionals(rest, ("--agent", "--project")):
        return cmd
    return None


def _positionals(rest, valued):
    """Arguments that are not options or an option's value (`--agent codex`: codex is a value)."""
    out, skip = [], False
    for a in rest:
        if skip:
            skip = False
        elif a in valued:
            skip = True
        elif not a.startswith("-"):
            out.append(a)
    return out


def _core():
    # pai/__main__.py: the Python version check, UTF-8 output on Windows, then pai.cli.main()
    runpy.run_module("pai", run_name="__main__", alter_sys=True)
    return 0


def main(argv=None):
    """Every `pai` command. A reader that stops early (`pai status | head`, quitting `less`) closes
    the pipe: that ends the command quietly with exit 141 like other Unix tools, not a traceback."""
    try:
        try:
            return _route(argv)
        finally:
            sys.stdout.flush()  # inside the try: buffered output (help, argparse exits) fails here, not at exit
    except BrokenPipeError:
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())  # the interpreter's final flush must not fail again
        except (OSError, ValueError):
            pass
        return 141


def _route(argv=None):
    if argv is not None:
        sys.argv[1:] = list(argv)
    args = sys.argv[1:]
    if sys.version_info < (3, 11):
        return _core()
    if args[:1] == ["edit"]:
        path = editor()
        if not path:
            sys.stderr.write("pai edit is part of the pai workbench (swarm/mdserver/), which is not in this folder; "
                             "install pai 0.4.0 or later, or run it from a checkout.\n")
            return 2
        sys.path.insert(0, os.path.dirname(path))
        import edit

        return edit.main(args[1:])
    swarm = workbench_dir()
    cmd = workbench_command(args)
    if cmd:
        if not swarm or NATIVE_WINDOWS:
            if cmd in ("init", "doctor"):
                cmd = None  # PAI's own init/doctor
            elif NATIVE_WINDOWS:
                sys.stderr.write("pai %s: %s\n" % (cmd, WINDOWS_NOTE))
                return 2
            else:
                sys.stderr.write("pai %s is part of the pai workbench (swarm/), which is not in this folder; "
                                 "install a pai bundle of version 0.3.0 or later, or run it from a checkout.\n" % cmd)
                return 2
        if cmd:
            # F19 (docs/INIT.md section 4): the workbench and `pai round` read their files from variables; set the unset
            # ones from $PAI_HOME or the repository's `git config pai.*`, so workers they start see the same files.
            # PAI's own commands look these up themselves (and `pai init --where` must still name the rule).
            from pai import config

            for var, (value, _how) in config.discover_env().items():
                os.environ.setdefault(var, value)
            sys.path.insert(0, swarm)
            import workbench

            return workbench.main(args)
    if not args and (swarm or NATIVE_WINDOWS):
        print(WINDOWS_NOTE if NATIVE_WINDOWS else QUICKSTART % guide())  # bare `pai`: the shortest useful path
        return 0
    if args in (["-h"], ["--help"]) and swarm and not NATIVE_WINDOWS:
        print(QUICKSTART % guide() + "\n")
        # R6-FIN-026 (newbie F14): the argparse part below is PAI's own init/doctor, not the ones above
        print("PAI's own commands (project context and handoffs; every `pai init` form and\n"
              "`pai doctor PROJECT` are these, `pai doctor` above is the workbench's):\n")
        try:
            return _core()
        finally:
            print("\nworkbench commands (`pai COMMAND --help`):\n"
                  "  first use (docs/FIRST-USE.md, in this order):\n"
                  "    doctor, guide, init, task, run, status, trust, resume, attach, logs, pr, cleanup\n"
                  "  later:\n"
                  "    inspect, recover, next, setup, config, jev, server (experimental Markdown server),\n"
                  "    paste (text into a lane in one piece), web (the run in your browser),\n"
                  "    edit (one Markdown file in your browser; also on native Windows),\n"
                  "    worktree (list, refresh, verify, preview, publish, init), plan,\n"
                  "    round, decide (a round of parallel lanes and its decision sheets; `pai round --help`)\n"
                  "%s"
                  "\ntwo `pai init` and two `pai doctor`, told apart by their arguments:\n"
                  "  pai init                      one step (docs/INIT.md): configuration, manual, check, workbench defaults\n"
                  "  pai init PROJECT --vault ...  PAI's own older form: one project's context and handoff config\n"
                  "  pai init --no-input ...       the workbench's defaults only (also --update, --tasks, --worktree-root)\n"
                  "  pai doctor                    workbench: git, tmux, agent logins, remote access; run it first\n"
                  "  pai doctor PROJECT            PAI's own (listed above): that project's config and roots\n"
                  "                                (`pai doctor --agents` checks the agent CLIs)\n\n"
                  "exit codes (every command; scripts may rely on them across upgrades):\n"
                  "  0  done, or a preview with nothing in the way\n"
                  "  1  refused or needs a person (a REFUSED / CONFLICT / MISMATCH line says what to do);\n"
                  "     pai status: a lane waits for you, has no task yet, or its agent has exited\n"
                  "     (0 while every agent runs with its task, even busy); pai doctor: an ESSENTIAL gap (0.5.0)\n"
                  "  2  usage error, or input that cannot be read; nothing was changed" % _more())
    if args in (["-h"], ["--help"]) and NATIVE_WINDOWS:
        print(WINDOWS_NOTE + "\n")
    return _core()


if __name__ == "__main__":
    sys.exit(main())
