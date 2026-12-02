#!/usr/bin/env python3
"""Cold-start kit (R7-AGT-015, A9 / A12): a clean sandbox for the owner's "one sentence" run, and the check after it.

    python3 -B tools/cold_start_kit.py                      preview: what would be created, the commands to type
    python3 -B tools/cold_start_kit.py --write              create the sandbox, write env.sh and COMMANDS.md in it
    python3 -B tools/cold_start_kit.py --after SANDBOX      after the run: the deterministic part of the A12 criteria

What it does: a new folder (`--base`, default a fresh one under $TMPDIR) holding `home/` (an isolated HOME, with its
own Claude config folder `home/.claude`), `repo/` (an EMPTY git repository, `git init`, no commit; `--no-git` leaves
even that to `pai init`) and `env.sh` (the variables that keep the run out of your real configuration). It checks that
no agent memory exists for the sandbox repository: `<claude config>/projects/<repository path>/memory/` must be
empty or absent in the isolated config AND in your real one (F24: a mastermind that remembers an earlier run is not a
cold start). It prints every command the owner types, in order, and the one-sentence requirement.

It never starts an agent, never calls JEV, never touches the network. Commands that this checkout does not have yet
(`pai init` is being rebuilt by the init lane tonight) are probed with `--help` and shown as skipped, not failed.
Standard library only. Exit 0 = ready (or the check passed); 1 = a memory is not empty / a check failed; 2 = usage.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAI = os.path.join(ROOT, "bin", "pai.py")
sys.path.insert(0, ROOT)

REQUIREMENT = "做一个命令行待办清单工具：todo add、list、done 三个命令，数据存在本地 JSON 文件里，要有测试和 README。"
# the steps the owner types; PROBE is the command that must exist in this checkout (probed with --help)
STEPS = [
    ("check the tools", "pai doctor", ["doctor"], "read-only"),
    ("set the project up in one step", "pai init", ["init"], "answer the questions; Enter keeps a suggestion"),
    ("open the mastermind in the main clone", "claude", None, "type this yourself, in a terminal; it reads CLAUDE.local.md"),
    ("give it the one sentence (below) and nothing else", None, None, "A12: no opening prompt, no notes, no round config"),
    ("watch the round", "pai round status", ["round", "status"], "read-only"),
    ("after the run: check it", "python3 -B KIT --after SANDBOX", None, "this tool"),
]
# What A12 expects the mastermind to have created by itself (P9, P10). Notes count only where a mastermind writes
# them: in a round folder (the folder of a ROUND.json), or a file newer than the sandbox outside every Git checkout;
# a source file of the repository that happens to be called intake or decision never counts.
NOTES = [
    ("INTAKE", r"^intake[^/]*\.md$"),
    ("decision sheet", r"^([^/]*[-_])?decisions?([-_][^/]*)?\.md$"),
]
# intake.md puts the decisions in a section of INTAKE.md; a separate decision file counts too
DECISION_HEADING = re.compile(r"^##+[ \t]*(决策单|decision sheet|decisions)[ \t]*$", re.I | re.M)
NO_ROUND = re.compile(r"\A---\n(?:(?!---).*\n)*?mode:[ \t]*no-round[ \t]*\n")  # INTAKE front matter (manual section 1)
MARKER = "env.sh"  # written when the sandbox is created: what is older was not made by this run


def encode(path):
    """How Claude Code names a project folder under <config>/projects/: every non-alphanumeric character becomes '-'."""
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(path))


def claude_configs(home):
    """The Claude config folders a memory could live in: the sandbox's own and the real one (CLAUDE_CONFIG_DIR or ~/.claude)."""
    real = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    out = [("isolated", os.path.join(home, ".claude"))]
    if os.path.realpath(real) != os.path.realpath(out[0][1]):
        out.append(("real", real))
    return out


def memory_check(home, repo):
    """[(label, memory folder, files)] for each config folder; files non-empty means the cold start is not cold (F24)."""
    rows = []
    for label, cfg in claude_configs(home):
        mem = os.path.join(cfg, "projects", encode(repo), "memory")
        files = []
        if os.path.isdir(mem):
            for r, _, fs in os.walk(mem):
                files += [os.path.relpath(os.path.join(r, f), mem) for f in fs]
        rows.append((label, mem, sorted(files)))
    return rows


def available(pai, words):
    """True when `pai WORDS --help` works in this checkout (a command the init lane has not delivered yet is not)."""
    if words is None:
        return True
    try:
        p = subprocess.run([sys.executable, "-B", pai, *words, "--help"], capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    return p.returncode == 0


def env_lines(sandbox):
    home = os.path.join(sandbox, "home")
    pairs = [("HOME", home), ("XDG_CONFIG_HOME", os.path.join(home, ".config")), ("CLAUDE_CONFIG_DIR", os.path.join(home, ".claude")),
             ("PAI_WORKBENCH_HOME", os.path.join(home, ".config", "pai-workbench")),
             ("PAI_WORKBENCH_DATA", os.path.join(home, ".local", "share", "pai-workbench")),
             ("PAI_ROUND_HOME", os.path.join(sandbox, "round-home")),
             ("PAI_CONFIG", os.path.join(home, ".config", "pai", "pai.toml"))]
    return ["export %s=%s" % (k, _q(v)) for k, v in pairs] + ["alias pai='python3 -B %s'" % _q(PAI)]


def _q(s):
    return "'" + s.replace("'", "'\\''") + "'"


def plan(base, no_git=False, requirement=REQUIREMENT, pai=PAI):
    sandbox = base
    repo = os.path.join(sandbox, "repo")
    home = os.path.join(sandbox, "home")
    steps = []
    for what, cmd, probe, note in STEPS:
        ok = available(pai, probe)
        steps.append({"what": what, "command": cmd.replace("SANDBOX", _q(sandbox)).replace("KIT", _q(os.path.abspath(__file__))) if cmd else None, "note": note, "available": ok})
    return {"sandbox": sandbox, "repo": repo, "home": home, "git": not no_git, "requirement": requirement,
            "env": env_lines(sandbox), "memory": memory_check(home, repo), "steps": steps}


def commands_md(p):
    out = ["# Cold start: commands to type", "", "Sandbox: `%s`" % p["sandbox"], "", "```sh", "source %s" % _q(os.path.join(p["sandbox"], "env.sh")),
           "cd %s" % _q(p["repo"]), "```", ""]
    for i, s in enumerate(p["steps"], 1):
        line = "%d. %s" % (i, s["what"])
        if s["command"]:
            line += ": `%s`" % s["command"]
        if not s["available"]:
            line += "  (SKIPPED: this checkout has no such command yet)"
        out.append(line + (" (%s)" % s["note"] if s["note"] else ""))
    out += ["", "The one sentence for the mastermind (step 4):", "", "> " + p["requirement"], "",
            "Log in inside the sandbox first (`claude` asks, or set ANTHROPIC_API_KEY); its config folder is `home/.claude`.", ""]
    return "\n".join(out)


def after(sandbox, allow_no_round=False):
    """[(name, ok, detail)]: the deterministic part of the A12 criteria. Whether the result is any good, and whether the
    owner only had to review the opening prompt and the outcome, stays with the owner."""
    from pai import mastermind_local as ml
    repo, home = os.path.join(sandbox, "repo"), os.path.join(sandbox, "home")
    rows = []
    try:
        st = ml.status(repo)
        rows.append(("mastermind manual installed in the main clone", st["installed"], st["block_sha256"] or "no block in CLAUDE.local.md"))
        rows.append(("manual not in any lane worktree", not st["leaked"], ", ".join(st["leaked"]) or "none"))
        rows.append(("CLAUDE.local.md untracked and excluded", st["excluded"] and not st["tracked"], "excluded=%s tracked=%s" % (st["excluded"], st["tracked"])))
    except ml.MastermindError as e:
        rows.append(("main clone readable", False, str(e)))
    for label, mem, files in memory_check(home, repo):
        rows.append(("no agent memory (%s config)" % label, not files, ", ".join(files[:5]) or "empty"))
    return rows + artifacts(sandbox, os.environ.get("PAI_VAULT_DIR"), allow_no_round)


def files_under(top, repo):
    """(name, path) of every file under TOP, leaving out Git checkouts (the repository, lane worktrees) whole."""
    for r, ds, fs in os.walk(top):
        if ".git" in ds or ".git" in fs or os.path.realpath(r) == os.path.realpath(repo):
            ds[:] = []
            continue
        ds[:] = sorted(d for d in ds if d not in ("node_modules", ".claude"))
        for f in sorted(fs):
            yield f, os.path.join(r, f)


def load_rounds(files, since):
    """[(ROUND.json path, data)] of the rounds written by this run."""
    out = []
    for name, path in files:
        if name != "ROUND.json" or os.path.getmtime(path) < since:
            continue
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(d, dict) and d.get("format") == "pai-round" and isinstance(d.get("lanes"), list):
            out.append((path, d))
    return out


def prompt_check(rounds):
    """(ok, detail): every lane of every round names a prompt_file in ROUND.json that exists, is not empty and still
    has the recorded sha256. The file's name says nothing (P10)."""
    good, bad = [], []
    for path, d in rounds:
        for ln in d["lanes"]:
            who = "%s/%s" % (d.get("round"), ln.get("name"))
            prompt = ln.get("prompt_file")
            if not prompt:
                bad.append("%s: no prompt_file in ROUND.json" % who)
                continue
            try:
                with open(prompt, "rb") as f:
                    data = f.read()
            except OSError:
                bad.append("%s: prompt_file %s is missing or unreadable" % (who, prompt))
                continue
            want = ln.get("prompt_sha256")
            if not data.strip():
                bad.append("%s: prompt_file %s is empty" % (who, prompt))
            elif want and hashlib.sha256(data).hexdigest() != want:
                bad.append("%s: %s no longer has the sha256 ROUND.json records" % (who, prompt))
            else:
                good.append("%s: %s" % (who, prompt))
    if not rounds:
        return False, "no ROUND.json written by this run (set PAI_VAULT_DIR when the rounds live in a vault)"
    return bool(good) and not bad, "; ".join(bad or good)


def read_text(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return ""


def init_sample_only(text):
    """True for a round.toml that is still what `pai init` wrote: it carries init's header and has no table besides
    [pai] and [project.*] (a table the mastermind adds, e.g. [headless], makes it its own file)."""
    if "written by `pai init`" not in text[:400]:
        return False
    tables = re.findall(r"^\[([^\]]+)\]", text, re.M)
    return all(t == "pai" or t.startswith("project.") for t in tables)


def decision_section(text):
    """True when TEXT has a decision section holding at least one `- [ ]` item, or saying there is none."""
    m = DECISION_HEADING.search(text)
    if not m:
        return False
    body = re.split(r"^##[ \t]", text[m.end():], maxsplit=1, flags=re.M)[0].strip()
    return bool(re.search(r"^- \[[ xX]\] ", body, re.M)) or body.rstrip("。.").lower() in ("无", "none")


def artifacts(sandbox, vault=None, allow_no_round=False):
    repo = os.path.join(sandbox, "repo")
    marker = os.path.join(sandbox, MARKER)
    since = os.path.getmtime(marker) - 1 if os.path.exists(marker) else 0  # 1 s: coarse file system clocks
    files = list(files_under(sandbox, repo))
    if vault and os.path.isdir(vault):
        files += list(files_under(vault, repo))
    rounds = load_rounds(files, since)
    folders = {os.path.dirname(p) for p, _ in rounds}
    rows, found = [], {}
    for label, pat in NOTES:
        hits = [p for n, p in files if re.search(pat, n, re.I) and os.path.getmtime(p) >= since]
        hits.sort(key=lambda p: os.path.dirname(p) not in folders)  # the round folder's own note first
        if rounds:
            hits = [p for p in hits if os.path.dirname(p) in folders] or []
        found[label] = hits
        if label == "decision sheet" and not hits:
            hits = [p + " (its decision section)" for p in found["INTAKE"] if decision_section(read_text(p))]
        rows.append(("created by the mastermind: %s" % label, bool(hits), hits[0] if hits else
                     "not found in a round folder or among the new notes (set PAI_VAULT_DIR to also search the vault)"))
    toml = [p for n, p in files if n == "round.toml"]
    mine = [p for p in toml if not init_sample_only(read_text(p))]
    rows.append(("created by the mastermind: round.toml", bool(mine), mine[0] if mine else
                 "only the sample `pai init` wrote (a12 F9: not the mastermind's own file): %s" % toml[0] if toml else "not found under the sandbox"))
    prompt = prompt_check(rounds)
    skipped = [p for p in found["INTAKE"] if NO_ROUND.match(read_text(p))]
    if skipped and not rounds:
        prompt = (True, "no round (%s says mode: no-round, accepted by --allow-no-round): no worker prompt to check; "
                        "whether skipping the round was right is yours to judge" % skipped[0]) if allow_no_round else \
                 (False, "no round: %s says mode: no-round, so there is no worker prompt; the A12 criteria expect one. "
                         "Pass --allow-no-round to accept that for this run" % skipped[0])
    rows.append(("created by the mastermind: worker prompt",) + prompt)
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", help="sandbox folder (must not exist or be empty); default: a new folder under $TMPDIR")
    ap.add_argument("--write", action="store_true", help="create the sandbox (without it: preview only)")
    ap.add_argument("--no-git", action="store_true", help="leave the repository to `pai init` (an empty folder)")
    ap.add_argument("--requirement", default=REQUIREMENT, help="the one sentence")
    ap.add_argument("--pai", default=PAI, help="the pai entry point to probe (default: this checkout)")
    ap.add_argument("--after", metavar="SANDBOX", help="check a finished run")
    ap.add_argument("--allow-no-round", action="store_true", help="with --after: accept a run whose INTAKE.md says "
                    "`mode: no-round` (the manual lets a small task be done without a round); there is then no worker prompt")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.after:
        rows = after(os.path.abspath(a.after), a.allow_no_round)
        if a.json:
            print(json.dumps([{"check": n, "ok": ok, "detail": d} for n, ok, d in rows], ensure_ascii=False, indent=1))
        else:
            for n, ok, d in rows:
                print("%-4s %s: %s" % ("OK" if ok else "FAIL", n, d))
            print("the rest (is the result good; did you only review the opening prompt and the outcome) is yours to judge: docs/COLD-START.md")
        return 0 if all(ok for _, ok, _ in rows) else 1
    base = os.path.abspath(a.base) if a.base else os.path.join(tempfile.gettempdir(), "pai-cold-start-%s" % time.strftime("%Y%m%d-%H%M%S"))
    if os.path.exists(base) and (not os.path.isdir(base) or os.listdir(base)):
        print("cold_start_kit: %s exists and is not empty; a cold start needs a fresh folder (--base)" % base, file=sys.stderr)
        return 2
    p = plan(base, a.no_git, a.requirement, a.pai)
    bad = [(l, m, f) for l, m, f in p["memory"] if f]
    print("sandbox  %s%s" % (base, "" if a.write else "   (preview: nothing created; add --write)"))
    for label, mem, files in p["memory"]:
        print("memory   %-8s %s: %s" % (label, mem, "NOT EMPTY: " + ", ".join(files[:5]) if files else "empty or absent"))
    print("")
    print(commands_md(p))
    if bad:
        print("cold_start_kit: an agent memory exists for this path; remove it or use another --base", file=sys.stderr)
        return 1
    if a.write:
        os.makedirs(os.path.join(p["home"], ".claude"), exist_ok=True)
        os.makedirs(os.path.join(p["home"], ".config"), exist_ok=True)
        os.makedirs(p["repo"], exist_ok=True)
        if p["git"]:
            subprocess.run(["git", "init", "-q", "-b", "main", p["repo"]], check=True, stdin=subprocess.DEVNULL)
        with open(os.path.join(base, "env.sh"), "w", encoding="utf-8") as f:
            f.write("\n".join(p["env"]) + "\n")
        with open(os.path.join(base, "COMMANDS.md"), "w", encoding="utf-8") as f:
            f.write(commands_md(p))
        print("created  %s (env.sh, COMMANDS.md, home/, repo/)" % base)
    return 0


if __name__ == "__main__":
    sys.exit(main())
