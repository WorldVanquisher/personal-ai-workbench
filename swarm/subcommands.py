"""Workbench commands that bring their own parser: one registry line each (R7-RUL-001; R7 limitation L5).

`pai round ...`, `pai worktree ...` and the like are workbench commands whose module parses its own
arguments (`main(argv) -> exit code`). Before R7 each one needed an edit in three hot files: the routing set
of pai/launch.py, the dispatch in swarm/workbench.py and a stub parser there for `--help`. Both now read
this table, so a lane adding such a command adds one line below and touches neither file:

    "rules": ("rules_view", "show the rules a worker really sees (L0 + L1 + L2, each with its source)"),

The key is the command (`pai rules ...`), the module is a file of this folder (swarm/, or pai/_workbench in an
installed package) with a `main(argv)` function, the text is its one-line help in `pai COMMAND --help` lists.
The module is imported only when its command runs. Standard library only and no imports at load time:
pai/launch.py reads this file by path to route the command, also where the workbench cannot run.

Commands parsed by workbench.parser() itself (run, status, ...) and PAI's own commands (pai/cli.py, with
their pai/commands.py Feature registry) are not listed here.
"""

COMMANDS = {
    # name: (module in this folder with main(argv), one-line help)
    "worktree": ("refresh", "list | refresh | verify | preview | publish | init: one worktree after a merge, its PR, "
                 "its AGENTS.md"),
    "plan": ("splitplan", "propose | check | assign | accept: split a goal into worker slices and queue them"),
    "round": ("round", "a round of parallel lanes: new | l2 | launch | status | collect | integrate | close ..."),
    "decide": ("decide", "the round's decision sheets: list | answer ..."),
    "rules": ("rules_view", "show the rules a worker really sees (L0 + L1 + L2, each with its source)"),
    "agents": ("agents_inbox", "AGENTS proposals: seal | inbox | approve | reject | modify | prplan | log | revert; plan"),
}


def names():
    """The registered command names, in registration order."""
    return list(COMMANDS)


def run(name, argv):
    """Run command NAME with ARGV (the arguments after the command name); its exit code."""
    module, _ = COMMANDS[name]
    return __import__(module).main(list(argv))
