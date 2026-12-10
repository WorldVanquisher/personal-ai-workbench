"""`pai doctor`: local, read-only checks that report problems honestly.

Checks:
- the Python version;
- bundle integrity (SHA256SUMS and MANIFEST.json, when this is a release
  bundle; the package RECORD, when this is an installed package);
- the configuration file, and each project's registered roots and sources;
- where the JEV usage ledger is and which variable decided it (the file is not opened);
- with --agents, which agent executables are on PATH.

It never launches, authenticates, installs or probes anything remote: agent
detection is a PATH lookup only.
"""

import hashlib
import json
import os
import stat
import shutil
import sys

from pai import __version__, config

MIN_PYTHON = (3, 11)
AGENTS = ("claude", "codex")
EXTERNAL = ("syncthing",)
# Files that may exist in a bundle directory without being listed in its manifest.
LOCAL_ALLOWED = ("pai.local.toml",)


class Report:
    def __init__(self):
        self.lines, self.problems = [], 0

    def ok(self, msg):
        self.lines.append(f"ok       {msg}")

    def info(self, msg):
        self.lines.append(f"info     {msg}")

    def warn(self, msg):
        self.lines.append(f"WARNING  {msg}")

    def problem(self, msg, hint=""):
        self.problems += 1
        self.lines.append(f"PROBLEM  {msg}" + (f"\n         → {hint}" if hint else ""))


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 16), b""):
            h.update(block)
    return h.hexdigest()


def check_python(r):
    v = sys.version_info
    if v >= MIN_PYTHON:
        r.ok(f"Python {v.major}.{v.minor}.{v.micro} on {sys.platform} (requires ≥ {MIN_PYTHON[0]}.{MIN_PYTHON[1]}): "
             f"{sys.executable or 'interpreter path unknown'}")
    else:  # unreachable through the launchers and `-m pai`, which refuse earlier; kept for direct calls
        r.problem(f"Python {v.major}.{v.minor} is too old", "install Python 3.11 or newer")


def check_package(r, pkg=os.path.dirname(os.path.abspath(__file__))):
    """An installed package (uv tool install, pip): every file its RECORD lists with a hash still
    matches it. RECORD is written by the installer; it proves the files are unchanged since then."""
    import base64
    from importlib import metadata

    from pai import install
    try:
        dist = metadata.distribution(install.DIST)
    except metadata.PackageNotFoundError:
        r.warn(f"pai {__version__} runs from {pkg}, but no {install.DIST} package metadata is installed beside it, "
               "so its files cannot be checked")
        return
    files = [f for f in (dist.files or []) if f.hash]
    mine = os.path.realpath(os.path.join(pkg, "__init__.py"))
    if not any(os.path.realpath(f.locate()) == mine for f in files):
        r.warn(f"the {install.DIST} metadata found does not describe this pai ({pkg}), so its files cannot be checked")
        return
    bad = []
    for f in files:
        try:
            with open(f.locate(), "rb") as fh:
                digest = hashlib.new(f.hash.mode, fh.read()).digest()
        except (OSError, ValueError):
            bad.append(str(f))
            continue
        if base64.urlsafe_b64encode(digest).rstrip(b"=").decode() != f.hash.value:
            bad.append(str(f))
    fix = "reinstall it the way you installed it, for example: " + install.uv_command(force=True)
    if dist.version != __version__:
        r.problem(f"package metadata says {install.DIST} {dist.version}, the code is {__version__}", fix)
    if bad:
        r.problem(f"installed files modified or missing: {', '.join(bad[:5])}{', ...' if len(bad) > 5 else ''}", fix)
    if not bad and dist.version == __version__:
        r.ok(f"package {install.DIST} {__version__} intact: {len(files)} files match its RECORD ({pkg})")


def check_bundle(r, root=config.WORKBENCH):
    if config.PACKAGED and root == config.WORKBENCH:
        check_package(r)
        return
    sums = os.path.join(root, "SHA256SUMS")
    manifest = os.path.join(root, "MANIFEST.json")
    if not os.path.exists(sums):
        r.info(f"pai {__version__} running from {root}: no SHA256SUMS, so this is a development checkout, not a release bundle")
        return
    listed = {}
    try:
        with open(sums, encoding="utf-8") as f:
            lines = f.read().splitlines()
        for line in lines:
            if line.strip():
                digest, _, rel = line.partition("  ")
                listed[rel] = digest
    except (OSError, ValueError) as e:
        r.problem(f"cannot read SHA256SUMS: {e}", "re-extract the bundle")
        return
    bad = [rel for rel, d in sorted(listed.items())
           if not os.path.isfile(os.path.join(root, rel)) or _sha256(os.path.join(root, rel)) != d]
    try:
        with open(manifest, encoding="utf-8") as f:
            m = json.load(f)
        files = {f["path"] for f in m["files"]} | {"MANIFEST.json"}
        bversion = m.get("version")
    except (OSError, ValueError, KeyError, TypeError) as e:
        r.problem(f"cannot read MANIFEST.json: {e}", "re-extract the bundle")
        return
    unlisted = []
    for dirpath, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for n in names:
            rel = os.path.relpath(os.path.join(dirpath, n), root).replace(os.sep, "/")
            if rel in files or rel == "SHA256SUMS" or rel in LOCAL_ALLOWED or n.endswith(".pyc"):
                continue
            unlisted.append(rel)
    if set(listed) != files:
        r.problem("SHA256SUMS and MANIFEST.json list different files", "re-extract the bundle")
    if bversion != __version__:
        r.problem(f"bundle manifest version {bversion} differs from the code version {__version__}", "re-extract the bundle")
    if bad:
        r.problem(f"bundle files modified or missing: {', '.join(bad)}", "re-extract the bundle from a verified archive")
    if unlisted:
        r.problem(f"files not in the bundle manifest: {', '.join(sorted(unlisted))}",
                  "remove them, or re-extract into a new directory")
    if not bad and not unlisted and set(listed) == files and bversion == __version__:
        r.ok(f"bundle pai {__version__} intact: {len(listed)} files match SHA256SUMS ({root})")


def report_problems(r, problems):
    """Strict-check results (A3) as doctor lines: an error is a PROBLEM with its fix, a warning a WARNING."""
    errors = 0
    for p in problems:
        first, _, fix = str(p).partition("\n  fix: ")
        if p.level == "error":
            r.problem(first, fix)
            errors += 1
        else:
            r.warn(first + (" (" + fix + ")" if fix else ""))
    return errors


def check_config(r, path, only=None):
    path = config.config_path(path)
    inside_bundle = os.path.normcase(os.path.dirname(os.path.abspath(path))) == os.path.normcase(config.WORKBENCH)
    if os.path.isfile(path) and report_problems(r, config.check_file("core", path)):
        return  # A3: a configuration with a wrong field stops here; each line above names it
    try:
        path, data = config.read(path)
    except config.ConfigError as e:
        r.problem(str(e))
        return
    r.ok(f"configuration {path}")
    if inside_bundle and os.path.exists(os.path.join(config.WORKBENCH, "SHA256SUMS")):
        r.warn("the configuration lives inside the bundle directory; keep a copy, or set PAI_CONFIG to a path "
               "outside it, before replacing the bundle on update")
    projects = data.get("projects", {})
    if not projects:
        r.problem("no [projects.…] table in the configuration", "run `pai init …`")
        return
    keys = [only] if only else sorted(projects)
    for key in keys:
        if key not in projects:
            r.problem(f"project {key!r} is not registered", f"registered: {', '.join(sorted(projects))}")
            continue
        p = projects[key]
        before = r.problems
        for name in ("repo", "vault"):
            value = p.get(name)
            if not config.is_absolute(value):
                r.problem(f"{key}: {name} must be an absolute path (got {value!r})", "fix it in the configuration")
            elif not os.path.isdir(value):
                r.problem(f"{key}: {name} not found or not a directory: {value}",
                          "mount or create it, or correct the path (moved machines need new paths)")
            elif not os.access(value, os.R_OK | os.X_OK):
                r.problem(f"{key}: {name} is not readable: {value}")
        if r.problems > before:
            continue
        try:
            proj = config.from_dict(key, p)
        except config.ConfigError as e:
            r.problem(f"{key}: {e}")
            continue
        if not os.access(proj.inbox, os.W_OK):
            r.problem(f"{key}: inbox is not writable: {proj.inbox_rel}", "handoff new will fail until it is")
        __import__("pai.commands", fromlist=["x"]).doctor_checks(r, key, proj)  # core-lane checks (R6-COR-051)
        counts = {}
        for s in proj.sources:
            counts[s.status] = counts.get(s.status, 0) + 1
            if s.status == "missing" and s.kind == "instructions":  # R6-FIN-004 (core NOTES C10): not a failure
                r.warn(f"{key}: instructions source MISSING: {s.label} (not found; optional: pai context uses it when present)")
            elif s.status != "ok":
                r.warn(f"{key}: {s.kind} source {s.status.upper()}: {s.label} ({s.reason})")
        r.ok(f"{key}: roots valid; sources " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())))


# The rules `pai round launch --headless` refuses in [headless] allowed_tools: one that allows every command. Copied from
# swarm/round_headless.BROAD_RULES (doctor does not import swarm); tests/test_doctor_headless.py keeps the two equal.
BROAD_ALLOW_RULES = ("Bash", "Bash()", "Bash(*)", "Bash(:*)", "*")
# O14: the read-only rules every headless run allows besides the owner's. Copied from swarm/round_headless.DEFAULT_ALLOW
# (named in a hint only); tests/test_doctor_headless.py keeps the two equal.
DEFAULT_ALLOW_RULES = ("Bash(git apply --check:*)", "Bash(git status:*)", "Bash(git diff:*)", "Bash(git log:*)",
                       "Bash(git show:*)")


def _rule_shape_ok(x):
    """Same judgment as swarm/round_headless.rule_shape_ok (doctor does not import swarm): not blank, and the text as
    written does not begin with "-" (" -x" passes, as it does in launch). A test keeps the two equal."""
    return bool(x.strip()) and not x.startswith("-")


def _rule_problems(r, rpath, table):
    """[headless] allowed_tools / disallowed_tools: what launch refuses (empty, starting with "-"; a broad allow rule).
    A wrong type is reported by config.check_file already."""
    for key in ("allowed_tools", "disallowed_tools"):
        rules = table.get(key)
        if not isinstance(rules, list):
            continue
        for x in rules:
            if not isinstance(x, str):
                continue
            if not _rule_shape_ok(x):
                r.problem(f"[headless] {key}: {x!r} is not a permission rule (not empty, not starting with '-')",
                          f"fix or remove it in {rpath}")
            elif key == "allowed_tools" and x.strip() in BROAD_ALLOW_RULES:
                r.problem(f"[headless] {key}: {x!r} allows every command",
                          f"name the commands (for example Bash(go test:*)) in {rpath}; these read-only rules are "
                          f"allowed by default and need no entry: {', '.join(DEFAULT_ALLOW_RULES)}")


def _read_toml(path):
    import tomllib
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except (OSError, ValueError):
        return None


def _same(a, b):
    return bool(a and b) and os.path.normcase(os.path.realpath(os.path.expanduser(a))) == \
        os.path.normcase(os.path.realpath(os.path.expanduser(b)))


def check_others(r, core_path=None, only=None):
    """A3 for the other two files (round.toml, the workbench project files), and F21: the three agree."""
    rpath, rsrc = config.round_config_path()
    round_data = None
    if os.path.isfile(rpath):
        if not report_problems(r, config.check_file("round", rpath)):
            r.ok(f"round configuration {rpath} ({rsrc})")
            round_data = _read_toml(rpath)
            table = (round_data or {}).get("headless")
            table = table if isinstance(table, dict) else {}
            _rule_problems(r, rpath, table)
            mcp = table.get("mcp_config")
            if isinstance(mcp, str) and mcp.strip():  # S1: a headless run is refused with a file it cannot read
                mcp_path = os.path.expanduser(mcp)
                try:
                    if not stat.S_ISREG(os.stat(mcp_path).st_mode):
                        raise OSError(0, "not a regular file")
                    with open(mcp_path, encoding="utf-8") as f:
                        ok = isinstance(json.load(f), dict)
                except OSError as e:
                    r.problem(f"[headless] mcp_config {mcp_path} cannot be read ({e.strerror})",
                              f"fix the path in {rpath}, or remove the key (no MCP server then loads in headless runs)")
                except ValueError:
                    r.problem(f"[headless] mcp_config {mcp_path} is not JSON", f"fix the file, or remove the key from {rpath}")
                else:
                    if not ok:
                        r.problem(f"[headless] mcp_config {mcp_path} is not a JSON object", f"fix the file ({rpath} names it)")
    else:
        r.info(f"no round configuration at {rpath} ({rsrc}): only `pai round` needs one; `pai init` writes it")
    wb_home, wsrc = config.workbench_home()
    wb = {}
    pdir = os.path.join(wb_home, "projects")
    for fn in sorted(os.listdir(pdir)) if os.path.isdir(pdir) else ():
        name = fn[:-5]
        if not fn.endswith(".toml") or (only and name != only):
            continue
        fp = os.path.join(pdir, fn)
        if not report_problems(r, config.check_file("workbench", fp)):
            wb[name] = _read_toml(fp) or {}
    if wb:
        r.ok(f"workbench project file(s) {', '.join(sorted(wb))} in {pdir} ({wsrc})")
    core_data = _read_toml(config.config_path(core_path)) or {}
    for key, p in sorted((core_data.get("projects") or {}).items()):
        if only and key != only or not isinstance(p, dict):
            continue
        rp = ((round_data or {}).get("project") or {}).get(key)
        if isinstance(rp, dict) and round_data.get("vault") and not _same(round_data.get("vault"), p.get("vault")):
            r.problem(f"{key}: round.toml vault {round_data.get('vault')} is not the core configuration's vault "
                      f"{p.get('vault')}", f"make them the same folder ({rpath})")
        w = (wb.get(key) or {}).get("project") or {}
        if w.get("repo") and not _same(w.get("repo"), p.get("repo")):
            r.problem(f"{key}: the workbench project's repo {w.get('repo')} is not the core configuration's repo "
                      f"{p.get('repo')}", f"`pai init --update --repo {p.get('repo')}`, or correct the core file")
        check_manual(r, key, p.get("repo"), p.get("vault"))


def check_manual(r, key, repo, vault=None):
    """The mastermind manual in the main clone's CLAUDE.local.md (A10, A11), when this pai has the installer."""
    try:
        from pai import mastermind_local
    except ImportError:
        return
    if not repo or not os.path.isdir(repo) or not os.path.exists(os.path.join(repo, "CLAUDE.local.md")):
        r.info(f"{key}: no mastermind manual in {repo} (`pai init` writes it)")
        return
    try:
        from pai import initcfg
        st = mastermind_local.status(repo, initcfg.coordinator_text(key, vault))
    except Exception as e:  # a damaged block, a non-repository: reported, never fatal
        r.warn(f"{key}: mastermind manual: {e}")
        return
    if st.get("damaged"):
        r.problem(f"{key}: the mastermind manual block in CLAUDE.local.md is damaged", "run `pai init` in the clone")
        return
    if not st.get("installed"):
        r.info(f"{key}: no mastermind manual in {repo} (`pai init` writes it)")
        return
    why = [w for w, bad in (("older than this pai's (run `pai init` to update it)", st.get("stale")),
                            ("tracked by git (untrack it: git rm --cached CLAUDE.local.md)", st.get("tracked")),
                            ("also in lane worktrees: %s" % ", ".join(map(str, st.get("leaked") or [])), st.get("leaked")))
           if bad]
    for w in why:
        r.warn(f"{key}: the mastermind manual in CLAUDE.local.md is {w}")
    if not why:
        r.ok(f"{key}: mastermind manual installed in CLAUDE.local.md")


def usage_ledger():
    """(path, source) of the JEV usage ledger, decided as swarm/jev.py's usage_log_path() decides it (repeated here
    because this module also ships without the workbench). Looks at two variables; opens nothing."""
    path = os.environ.get("PAI_JEV_USAGE_LOG")
    if path:
        return os.path.expanduser(path), "PAI_JEV_USAGE_LOG"
    home = os.environ.get("PAI_SWARM_HOME")
    return (os.path.join(os.path.expanduser(home or os.path.join("~", ".cache", "pai-swarm")), "jev-usage.jsonl"),
            "PAI_SWARM_HOME" if home else "the default")


def ledger_line():
    """Doctor's line about the ledger. It follows neither PAI_HOME nor the other pai folders (F15), so at the default
    place the line also says how a test or a rehearsal keeps its lines out of it."""
    path, source = usage_ledger()
    note = "; tests and rehearsals: set PAI_SWARM_HOME or PAI_JEV_USAGE_LOG first" if source == "the default" else ""
    return "JEV usage ledger: %s (from %s%s)" % (path, source, note)


def config_rows(cwd=None):
    """The strict configuration check as rows of the workbench's `pai doctor` table ({tool, used_by, state, detail,
    fix}); fix's workbench.cmd_doctor adds them with one line (init proposal). Reads only."""
    rows = []
    for kind, (path, src) in (("core", (config.config_path(), "")), ("round", config.round_config_path(cwd))):
        if not os.path.isfile(path):
            rows.append({"tool": "config " + kind, "used_by": "-", "state": "info", "need": "info",
                         "detail": f"{path}: not there yet", "fix": "pai init"})
            continue
        probs = [p for p in config.check_file(kind, path) if p.level == "error"]
        rows.append({"tool": "config " + kind, "used_by": "pai " + ("handoff seal" if kind == "core" else "round"),
                     "state": "missing" if probs else "ok", "need": "essential" if probs else "info",
                     "detail": (str(probs[0]).split("\n")[0] + (" (+%d more)" % (len(probs) - 1) if len(probs) > 1
                                                                  else "")) if probs else path,
                     "fix": "nano %s" % path if probs else None})
    return rows


def check_agents(r):
    for name in AGENTS:
        p = shutil.which(name)
        r.info(f"agent {name}: {'found at ' + p if p else 'not found on PATH'} (not launched; login is external)")
    for name in EXTERNAL:
        p = shutil.which(name)
        r.info(f"{name}: {'found at ' + p if p else 'not found on PATH'} (external; pai never configures it)")


def run(config_path=None, project=None, agents=False):
    r = Report()
    check_python(r)
    check_bundle(r)
    check_config(r, config_path, project)
    check_others(r, config_path, project)
    r.info(ledger_line())
    if agents:
        check_agents(r)
    r.lines.append(f"\n{'NO PROBLEMS FOUND' if not r.problems else str(r.problems) + ' PROBLEM(S) FOUND'}")
    r.lines.append(next_step(r.problems))
    return r


REPO_URL = "https://github.com/WorldVanquisher/personal-ai-workbench"


def manual(name):
    """Where to read a manual: the copy in this bundle or checkout if there is one (an installed
    package has none), else the file on GitHub for this version."""
    from pai import __version__
    local = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", name)
    return local if os.path.isfile(local) else f"{REPO_URL}/blob/v{__version__}/docs/{name}"


def next_step(problems):
    """The last line of doctor: which manual section to read next."""
    if problems:  # each line has a Chinese twin (R6-FIN-030)
        return ("Next: fix each PROBLEM above (the → line says how), then run this doctor again. "
                f"Stuck? {manual('FIRST-USE.md')}, section 8 \"When something goes wrong\".\n"
                f"中文：按 → 那一行修好每个 PROBLEM，再跑一次。卡住了？{manual('FIRST-USE.zh-CN.md')} 第 8 节「出错时怎么办」。")
    return (f"Next: {manual('FIRST-USE.md')}, section 6 \"Your first round\"; "
            f"for a later round, {manual('REFRESH.md')}, part (b) \"Every round\".\n"
            f"中文：{manual('FIRST-USE.zh-CN.md')} 第 6 节「第一轮：一个 worker」；之后的轮次见 "
            f"{manual('REFRESH.zh-CN.md')} 的 (b) 部分「每一轮的刷新」。")
