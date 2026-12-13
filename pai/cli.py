"""Command line: `python3 -m pai COMMAND …` (`pai --help` lists the commands)."""

import argparse
import os
import sys

from pai import __version__, config, context, doctor, handoff, initcfg, install, privacy, workqueue
from pai import commands, promptlib, vault  # registry: one `commands.use` line per feature (R6-COR-049)

commands.use(handoff.CLI)  # pai-handoff/2: handoff new v2 flags, seal, approve, reject (R6-COR-019..040)
commands.use(vault.CLI)  # pai vault lint|wait|schema (R6-COR-039..044)
commands.use(commands.CONTEXT_WORKTREE)  # pai context --worktree PATH (R6-COR-061)
commands.use(commands.SECRETS_WHERE)  # pai secrets where (R6-COR-069)
commands.use(promptlib.CLI)  # pai prompt ...; pai init installs the library (R6-PRM-011, R6-PRM-082)

INIT_EPILOG = """one step, in any folder (docs/INIT.md; every field: docs/CONFIG.md): pai init asks a few
questions (Enter keeps each default), shows every file it would write, then writes them. Options:
  --yes        every default, no question (scripts, CI)
  --where      the three configuration files and what chose each
  --api        where the JEV key is kept, and the key (hidden prompt; never printed)
  --edit       the core configuration's path and the line that opens it in an editor
  --update     change single workbench defaults (agent, checks, remote, ...)

only the core configuration, from explicit paths (the older form; preview unless --write):
  pai init flh --repo /abs/path/repo --vault /abs/path/vault \\
    --memory "Memory/PAI-001-X" --inbox "Agent Inbox" --write
  (Windows: --repo "C:\\path\\to\\repo" --vault "D:\\path\\to\\vault"; on PowerShell continue lines with `)
paths after --vault are relative to the vault; --instructions/--repo-doc are relative to the repo."""


def _parser():
    p = argparse.ArgumentParser(prog="pai", description="Project context and draft handoffs for agent sessions "
                                "(standard library; no network, model or command execution).")
    p.add_argument("--config", help="configuration file (default: $PAI_CONFIG, else %s)" % (
        config.DEFAULT_CONFIG.replace("%", "%%") if config.PACKAGED else "pai.local.toml in the pai directory"))
    p.add_argument("--version", action="version", version=f"pai {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)  # the usage line lists every command (R6-COR-080)

    i = sub.add_parser("init", help="set up this repository for pai in one step (asks; --yes takes every default)",
                       epilog=INIT_EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    i.add_argument("project", nargs="?", help="older form only: short project key for the core configuration, e.g. flh")
    i.add_argument("--project", dest="project_flag", metavar="NAME", help=argparse.SUPPRESS)  # refused with the right command
    g = i.add_argument_group("one step (no project argument)")
    g.add_argument("--yes", action="store_true", help="take every default; ask nothing")
    g.add_argument("--new", action="store_true", help="outside a repository: create one here without asking")
    g.add_argument("--clone", metavar="URL", help="outside a repository: clone URL here (or into ./NAME)")
    g.add_argument("--remote-url", metavar="URL", help="no origin yet: add this one (never pushed by pai)")
    g.add_argument("--base", help="base branch (default: the remote's default, else main)")
    g.add_argument("--default-agent", choices=("claude", "codex", "none"), help="agent for every lane")
    g.add_argument("--model", help="default model for that agent")
    g.add_argument("--effort", help="default reasoning effort for that agent")
    g.add_argument("--check", action="append", metavar="NAME=COMMAND", help="approved review check (repeatable)")
    g.add_argument("--jev", choices=("none", "store", "file", "env"), help="where the JEV key is kept (default none)")
    g.add_argument("--no-manual", action="store_true", help="do not write the mastermind manual into CLAUDE.local.md")
    g.add_argument("--where", action="store_true", help="show the three configuration files and what chose each")
    g.add_argument("--api", action="store_true", help="change where the JEV key is kept, and the key (hidden prompt)")
    g.add_argument("--edit", action="store_true", help="open the core configuration in $EDITOR")
    w = i.add_argument_group("workbench defaults (with --update, as the workbench's own init)")
    w.add_argument("--update", action="store_true", help="change an existing workbench configuration (only what you pass)")
    w.add_argument("--remote")
    w.add_argument("--tasks", help="task notes folder")
    w.add_argument("--worktree-root")
    w.add_argument("--workers", type=int)
    w.add_argument("--no-input", action="store_true", help="never ask (as --yes)")
    i.add_argument("--repo", help="the repository (default: the one around this folder); older form: required")
    i.add_argument("--vault", help="your Obsidian vault (default: pai's own folder); older form: required")
    i.add_argument("--name", default="", help="project name (default: the folder name); older form: display name")
    o = i.add_argument_group("older form: core configuration only (pai init PROJECT ...)")
    o.add_argument("--memory", help="memory-package directory, relative to the vault")
    o.add_argument("--inbox", help="existing inbox folder for draft handoffs, relative to the vault")
    o.add_argument("--markdown-root", action="append", default=[], help="permitted vault folder for project notes (repeatable)")
    o.add_argument("--project-note", action="append", default=[], help="project note, relative to the vault (repeatable)")
    o.add_argument("--instructions", action="append", default=None, help="instruction file in the repo (repeatable; default AGENTS.md)")
    o.add_argument("--repo-doc", action="append", default=[], help="repository document to consider (repeatable)")
    o.add_argument("--instruction-always", action="append", default=[], help="instruction heading always included (repeatable)")
    o.add_argument("--proposal-file", action="append", default=None, help="memory file holding proposals (default knowledge-proposals.md)")
    o.add_argument("--budget", type=int, default=24000, help="default context budget in characters (default 24000)")
    o.add_argument("--write", action="store_true", help="write the previewed configuration (refuses to overwrite)")

    d = sub.add_parser("doctor", help="check Python, bundle integrity, configuration and roots (read-only)")
    d.add_argument("project", nargs="?", help="check only this project")
    d.add_argument("--agents", action="store_true", help="also report agent executables on PATH (never launched)")

    ins = sub.add_parser("install", help="copy this verified bundle to a user-local folder and put `pai` on PATH "
                         "(no sudo; see `pai install --help`)", description=install.__doc__,
                         formatter_class=argparse.RawDescriptionHelpFormatter)
    ins.add_argument("--prefix", help="install folder (default: ~/.local/share/pai-workbench; Windows: "
                     "%%LOCALAPPDATA%%\\pai-workbench)")
    ins.add_argument("--bin-dir", help="folder for the `pai` launcher (default: ~/.local/bin, or PREFIX/bin with --prefix; "
                     "Windows: PREFIX\\bin)")
    ins.add_argument("--dry-run", action="store_true", help="show what would happen; write nothing")
    k = sub.add_parser("check", help="validate one project and list source status")
    k.add_argument("project")

    c = sub.add_parser("context", help="print task context as Markdown")
    c.add_argument("project")
    c.add_argument("--task", required=True, help="the task, in a sentence")
    c.add_argument("--budget", type=int, help="maximum output characters (default: project budget_chars)")

    c.add_argument("--handoffs", type=int, default=0, help="include up to N subsequent reports (0..20; default 0)")

    h = sub.add_parser("handoff", help="draft handoffs")
    hs = h.add_subparsers(dest="hcmd", required=True)
    listing = hs.add_parser("list", help="list validated project handoffs and discovery problems")
    listing.add_argument("project")
    n = hs.add_parser("new", help="create a new draft handoff in the project inbox (never overwrites)")
    n.add_argument("project")
    n.add_argument("--task-id", required=True)
    n.add_argument("--summary", default="")
    for state in handoff.STATES:
        n.add_argument(f"--{state}", metavar="TEXT", help=f"{state} state as you observed it (default UNKNOWN)")
    n.add_argument("--evidence", action="append", default=[], metavar="TEXT")
    n.add_argument("--blocker", action="append", default=[], metavar="TEXT")
    n.add_argument("--next", action="append", default=[], metavar="TEXT")
    n.add_argument("--proposal", action="append", default=[], metavar="TEXT")
    n.add_argument("--decision", action="append", default=[], metavar="TEXT",
                   help="a decision made within your authority: what, why, how to reverse it (repeatable)")
    n.add_argument("--needs-owner", action="append", default=[], metavar="TEXT",
                   help="a decision above your authority, not acted on: options, trade-offs, recommendation (repeatable)")
    n.add_argument("--preview", action="store_true", help="print the draft and what the privacy filter removes; "
                   "write nothing")
    n.add_argument("--keep-private", action="store_true", help="keep agent session links and credential-like text "
                   "(removed by default, so a handoff can be shared)")
    commands.add_all(sub, {"init": i, "handoff": hs, "handoff new": n, "context": c})
    workqueue.add_parser(sub)
    return p


def _init(a):
    """Which init: the one-step flow (no project argument), its helpers, the workbench's --update, or the older
    core-only form (a project argument, or --memory/--inbox)."""
    if a.project_flag is not None:
        name = a.project_flag or "NAME"
        raise initcfg.InitStop(
            "--project is not an option of pai init; nothing was changed.\n"
            "  one-step setup (configuration, manual, test check):  pai init --yes --name %s\n"
            "  the same, asking each question:                       pai init --name %s --vault /abs/path/vault\n"
            "  workbench defaults only:                              pai init --name %s --default-agent claude"
            % (name, name, name), 2)
    if a.where:
        return initcfg.where()
    if a.api:
        return initcfg.api(a)
    if a.edit:
        return initcfg.edit(a)
    if a.update:
        argv = initcfg.workbench_argv(a.name or None, os.path.abspath(a.repo or os.getcwd()), a.base,
                                      a.default_agent, a.model, a.effort, a.check, update=True)
        for flag, value in (("--remote", a.remote), ("--tasks", a.tasks), ("--worktree-root", a.worktree_root),
                            ("--workers", a.workers)):
            if value is not None:
                argv += [flag, str(value)]
        wb_home = config.discover_env().get("PAI_WORKBENCH_HOME", (os.environ.get("PAI_WORKBENCH_HOME"),))[0]
        code, text = initcfg.run_workbench_init(argv, wb_home or initcfg.paths("x", os.getcwd())["workbench_home"])
        print(text, end="")
        return code
    if a.project or a.memory or a.inbox:
        missing = [f for f in ("repo", "vault", "memory", "inbox") if not getattr(a, f)]
        if not a.project or missing:
            raise config.ConfigError("the older form needs a project key and --%s (or leave them all out for the "
                                     "one-step init)" % ", --".join(missing or ["project"]))
        return _init_core(a)
    ignored = [f for f in ("remote", "tasks", "worktree_root", "workers") if getattr(a, f) is not None]
    if ignored:
        flags = ", ".join("--" + f.replace("_", "-") for f in ignored)
        raise initcfg.InitStop(
            "the one-step init does not use %s; nothing was changed. Run it without, then set them:  "
            "pai init --update %s" % (flags, " ".join("--%s VALUE" % f.replace("_", "-") for f in ignored)), 2)
    a.yes = a.yes or a.no_input
    env = dict(os.environ, PAI_CONFIG=os.path.abspath(a.config)) if a.config else None  # `pai --config FILE init`
    return initcfg.run(a, env=env)


def _init_core(a):
    values = {
        "name": a.name, "repo": a.repo, "vault": a.vault, "memory": a.memory, "inbox": a.inbox,
        "markdown_roots": a.markdown_root, "project_notes": a.project_note,
        "instructions": a.instructions or ["AGENTS.md"], "repo_docs": a.repo_doc,
        "instruction_always": a.instruction_always,
        "proposal_files": a.proposal_file or list(config.DEFAULT_PROPOSAL_FILES), "budget": a.budget,
    }
    if not 2000 <= a.budget <= 200000:
        raise config.ConfigError("--budget must be between 2000 and 200000")
    path = os.path.abspath(config.config_path(a.config))
    text, project = initcfg.prepare(a.project, values)
    print(f"# {'Writing' if a.write else 'DRY RUN (nothing written); would write'}: {path}\n")
    print(text)
    print("# Validation: roots valid. Sources:")
    for s in project.sources:
        print(f"#   {s.status:8} {s.kind:12} {s.label}{'  (' + s.reason + ')' if s.reason else ''}")
    print("".join(f"# WARNING: {w}\n" for w in handoff.layout_warnings(project)), end="")  # R6-COR-016
    commands.hook("init before-write", a)  # registered features (R6-COR-081)
    if not a.write:
        print(f"\n# Re-run with --write to create {path}. Existing files are never overwritten.")
        return 0
    initcfg.write(path, text)
    commands.hook("init after-write", a)
    print(f"\n# Wrote {path} ({initcfg.permission_note()}). Next: pai doctor {a.project}")
    return 0


def main(argv=None):
    a = _parser().parse_args(argv)
    try:
        if a.cmd == "init":
            return _init(a)
        if a.cmd == "install":
            return install.main(a)
        if a.cmd == "queue":
            return workqueue.main(a)
        if (code := commands.dispatch(a, lambda: config.load(a.project, a.config))) is not None:
            return code
        if a.cmd == "doctor":
            r = doctor.run(a.config, a.project, a.agents)
            print("\n".join(r.lines))
            return 1 if r.problems else 0
        project = config.load(a.project, a.config)
        if a.cmd == "check":
            print(f"project {project.key}: repo {project.repo}; vault {project.vault}")
            print(f"memory {project.memory_rel}; inbox {project.inbox_rel}; budget {project.budget_chars}")
            bad = 0
            for s in project.sources:
                print(f"{s.status:8} {s.kind:12} {s.label}{'  (' + s.reason + ')' if s.reason else ''}")
                bad += s.status != "ok"
            return 1 if bad else 0
        if a.cmd == "context":
            if a.budget is not None and not 2000 <= a.budget <= 200000:
                raise config.ConfigError("--budget must be between 2000 and 200000")
            sys.stdout.write(context.build(project, a.task, a.budget, handoffs=a.handoffs))
            return 0
        if a.cmd == "handoff" and a.hcmd == "list":
            text, problems = handoff.listing(project)
            sys.stdout.write(text)
            return 1 if problems else 0
        if a.cmd == "handoff" and a.hcmd == "new":
            states = {s: getattr(a, s) for s in handoff.STATES}
            summary, lists = a.summary, [a.evidence, a.blocker, a.next, a.proposal, a.decision, a.needs_owner]
            if not a.keep_private:  # session links and credentials stay out of a shared handoff by default
                removed = []

                def clean(value, field):
                    text, rem = privacy.scrub(value or "")
                    removed.extend((field, r) for r in rem)
                    return text if value is not None else None
                states = {k: clean(v, k) for k, v in states.items()}
                summary = clean(summary, "summary")
                lists = [[clean(x, "%s %d" % (name, i)) for i, x in enumerate(items, 1)]
                         for name, items in zip(("evidence", "blocker", "next", "proposal", "decision", "needs-owner"),
                                                 lists)]
                for field, r in removed:
                    print(f"removed  {field}: {r['kind']} ({r['sample']})", file=sys.stderr)
            if a.preview:
                print("PREVIEW (nothing written; %s)" % ("privacy filter off: --keep-private" if a.keep_private else
                                                        "the privacy filter's removals are listed above"))
                print(handoff.create(project, a.task_id, states, summary, *lists[:4], decisions=lists[4],
                                     needs_owner=lists[5], preview=True, **handoff.v2_args(a)), end="")
                return 0
            path = handoff.create(project, a.task_id, states, summary, *lists[:4], decisions=lists[4],
                                  needs_owner=lists[5], **handoff.v2_args(a))
            print(path)
            return 0
    except initcfg.InitStop as e:
        print(f"pai init: {e}", file=sys.stderr)
        return e.code
    except (config.ConfigError, handoff.HandoffError) as e:
        print(f"pai: {e}", file=sys.stderr)
        return 2
    return 2
