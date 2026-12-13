"""Explicit, validated project configuration.

A project registers:

- a repository root, with instruction files and optional documents inside it;
- a vault root, with a memory package, an inbox and permitted Markdown roots
  inside it.

Every file the tool reads is named in the configuration, or sits directly
inside the registered memory-package directory (non-recursive). Explicit handoff
discovery additionally reads direct Inbox task directories and HANDOFF.md only.
After symlinks
(and, on Windows, junctions and other reparse points) are resolved, every path
must stay inside its declared root. Containment compares path components, never
string prefixes. Anything else is refused, never followed.
"""

import difflib
import fnmatch
import json
import os
import re
import tomllib
from collections import namedtuple
from dataclasses import dataclass, field

WORKBENCH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# An installed package (`uv tool install ...`, pip) has no bin/pai.py beside the pai package, and
# its folder is replaced on every upgrade: its default configuration lives in the user's
# configuration folder instead of next to the code.
PACKAGED = not os.path.isfile(os.path.join(WORKBENCH, "bin", "pai.py"))


def user_config():
    """~/.config/pai/config.toml (XDG_CONFIG_HOME), or %LOCALAPPDATA%\\pai\\config.toml on Windows."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "pai", "config.toml")


DEFAULT_CONFIG = user_config() if PACKAGED else os.path.join(WORKBENCH, "pai.local.toml")


def checkout_user_config():
    """~/.config/pai/config.toml (XDG_CONFIG_HOME) on every platform: where one-step init puts the core file for a
    checkout that has no pai.local.toml (initcfg.paths), so where config_path() looks for it (docs/INIT.md section 4)."""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "pai", "config.toml")

# Never read, whatever the configuration says.
DENY_PATTERNS = (".*", "*.env", "*secret*", "*credential*", "*password*", "*token*",
                 "*.key", "*.pem", "id_rsa*", "id_ed25519*")

DEFAULT_ALWAYS = ("human decision", "constraint", "freeze", "frozen", "limitation", "unknown",
                  "blocker", "contradiction", "conflict", "inapplicable", "sync",
                  "verified vs unverified")
DEFAULT_PROPOSAL_FILES = ("knowledge-proposals.md",)


class ConfigError(Exception):
    pass


@dataclass
class Source:
    kind: str          # instructions | repo-doc | vault-note | memory
    label: str         # display path, relative to its root
    path: str          # absolute, resolved
    status: str        # ok | missing | refused | excluded
    reason: str = ""


@dataclass
class Project:
    key: str
    name: str
    repo: str
    vault: str
    memory: str             # absolute memory-package directory
    memory_rel: str
    inbox: str              # absolute inbox directory
    inbox_rel: str
    markdown_roots: list
    instructions: list
    repo_docs: list
    project_notes: list
    exclude: list
    always_include: list
    instruction_always: list
    proposal_files: list
    budget_chars: int
    max_section_chars: int
    required_section_chars: int
    sources: list = field(default_factory=list)


def config_path(explicit=None):
    """--config, else $PAI_CONFIG, else $PAI_HOME/config.toml, else `pai.config` in the Git configuration of the
    repository around the current folder (written by the one-step `pai init`), else the built-in default; a checkout
    without its pai.local.toml also looks at the user folder's config.toml (F19)."""
    if explicit or os.environ.get("PAI_CONFIG"):
        return explicit or os.environ.get("PAI_CONFIG")
    found = discover_env().get("PAI_CONFIG")
    if found:
        return found[0]
    if not PACKAGED and not os.path.exists(DEFAULT_CONFIG) and os.path.isfile(checkout_user_config()):
        return checkout_user_config()  # a checkout without pai.local.toml: the one-step init's file in the user folder
    return DEFAULT_CONFIG


# The repository's Git configuration (shared by every worktree of it) names this project's files (docs/INIT.md §4).
POINTERS = {"PAI_CONFIG": "pai.config", "PAI_ROUND_CONFIG": "pai.roundconfig", "PAI_WORKBENCH_HOME": "pai.workbenchhome"}
# The Git directory of a repository whose pointers are not followed: `pai round launch --headless` sets it for a worker, to
# the worker's own repository (swarm/round_headless.py no_pointers_env). Other repositories are not affected.
NO_POINTERS_VAR = "PAI_NO_GIT_POINTERS"


def git_common_dir(start=None):
    """The Git directory shared by every worktree of the repository around `start` (its `.git` folder, also from a
    linked worktree or a subfolder), or None. Reads files only: pai's core runs no programs."""
    d = os.path.abspath(start or os.getcwd())
    while True:
        dot = os.path.join(d, ".git")
        gitdir = None
        if os.path.isdir(dot):
            gitdir = dot
        elif os.path.isfile(dot):
            try:
                with open(dot, encoding="utf-8") as f:
                    line = f.read().strip()
            except (OSError, UnicodeDecodeError):
                line = ""
            if line.startswith("gitdir:"):
                gitdir = os.path.normpath(os.path.join(d, line[7:].strip()))
        if gitdir:
            try:
                with open(os.path.join(gitdir, "commondir"), encoding="utf-8") as f:
                    return os.path.normpath(os.path.join(gitdir, f.read().strip()))
            except (OSError, UnicodeDecodeError):
                return gitdir
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def _git_value(v):
    """A value as git wrote it: double quotes group, and a backslash escapes the next character (n, t, b, a quote or
    another backslash) with or without quotes, so git stores the Windows path C:\\x as C:\\\\x."""
    out, i = [], 0
    while i < len(v):
        c = v[i]
        if c == "\\" and i + 1 < len(v) and v[i + 1] in '\\"ntb':
            out.append({"n": "\n", "t": "\t", "b": "\b"}.get(v[i + 1], v[i + 1]))
            i += 2
            continue
        if c != '"':
            out.append(c)
        i += 1
    return "".join(out)


def git_pointers(cwd=None):
    """{"pai.key": value} from the [pai] section of the repository configuration around cwd; {} outside a repository.
    Never the user's global configuration: the pointers belong to one repository. Reads the file (git's own format:
    case-insensitive names, values optionally in double quotes)."""
    cdir = git_common_dir(cwd)
    if not cdir:
        return {}
    try:
        with open(os.path.join(cdir, "config"), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return {}
    out, section = {}, None
    for raw in lines:
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        m = re.match(r"^\[\s*([A-Za-z0-9.-]+)\s*(\"[^\"]*\")?\s*\]\s*(.*)$", line)
        if m:
            section = m.group(1).lower() if not m.group(2) else None
            line = m.group(3).strip()
            if not line:
                continue
        if section != "pai":
            continue
        k, sep, v = line.partition("=")
        if not sep:
            continue
        out["pai." + k.strip().lower()] = _git_value(v.strip())
    return out


def round_config_path(cwd=None, env=None):
    """(path, source) of round.toml as `pai round` finds it once the launcher has exported discover_env()."""
    env = os.environ if env is None else env
    found = discover_env(cwd, env)
    if env.get("PAI_ROUND_CONFIG"):
        return os.path.expanduser(env["PAI_ROUND_CONFIG"]), "$PAI_ROUND_CONFIG"
    if "PAI_ROUND_CONFIG" in found:
        return found["PAI_ROUND_CONFIG"]
    home = env.get("PAI_ROUND_HOME") or (found.get("PAI_ROUND_HOME") or (None,))[0]
    if home:
        return os.path.join(os.path.expanduser(home), "round.toml"), "$PAI_ROUND_HOME" if env.get("PAI_ROUND_HOME") else "PAI_HOME"
    base = env.get("XDG_CONFIG_HOME") or os.path.join("~", ".config")  # as swarm/round.py default_config
    return os.path.expanduser(os.path.join(base, "pai", "round.toml")), "built-in default"


def workbench_home(cwd=None, env=None):
    """(folder, source) of the workbench configuration (its projects/NAME.toml files)."""
    env = os.environ if env is None else env
    if env.get("PAI_WORKBENCH_HOME"):
        return os.path.realpath(os.path.expanduser(env["PAI_WORKBENCH_HOME"])), "$PAI_WORKBENCH_HOME"
    found = discover_env(cwd, env)
    if "PAI_WORKBENCH_HOME" in found:
        return found["PAI_WORKBENCH_HOME"]
    base = env.get("XDG_CONFIG_HOME") or os.path.join("~", ".config")
    return os.path.realpath(os.path.expanduser(os.path.join(base, "pai-workbench"))), "built-in default"


def pointers_off(cwd, env):
    """True when NO_POINTERS_VAR names the Git directory of the repository around cwd."""
    off = env.get(NO_POINTERS_VAR)
    common = git_common_dir(cwd) if off else None
    return bool(common) and os.path.normcase(os.path.realpath(common)) == os.path.normcase(os.path.realpath(off))


def discover_env(cwd=None, env=None):
    """{variable: (value, source)} for each configuration variable that is not set yet and that PAI_HOME or the
    repository's `pai.*` keys decide. The launcher may export them so every command and every worker it starts sees
    the same files; config_path() uses the PAI_CONFIG entry itself. Reads only."""
    env = os.environ if env is None else env
    out = {}
    home = env.get("PAI_HOME")
    if home:
        home = os.path.abspath(os.path.expanduser(home))
        for var, value in (("PAI_CONFIG", os.path.join(home, "config.toml")), ("PAI_ROUND_HOME", home),
                           ("PAI_WORKBENCH_HOME", os.path.join(home, "workbench"))):
            if not env.get(var):
                out[var] = (value, "PAI_HOME")
    wanted = [v for v in POINTERS if not env.get(v) and v not in out
              and not (v == "PAI_ROUND_CONFIG" and (env.get("PAI_ROUND_HOME") or "PAI_ROUND_HOME" in out))]
    if wanted and not pointers_off(cwd, env):
        found = git_pointers(cwd)
        for var in wanted:
            if found.get(POINTERS[var]):
                out[var] = (found[POINTERS[var]], "git config " + POINTERS[var])
    return out


def is_absolute(path):
    """Absolute on this platform. On Windows this needs a drive or UNC share: a rooted path such as
    \\notes is relative to the current drive, so it is not accepted."""
    if not isinstance(path, str) or not path or not os.path.isabs(path):
        return False
    return os.name != "nt" or bool(os.path.splitdrive(path)[0])


def _real_dir(path, what):
    if not is_absolute(path):
        raise ConfigError(f"{what} must be an absolute path (got {path!r})")
    real = os.path.realpath(path)
    if not os.path.isdir(real):
        raise ConfigError(f"{what} does not exist or is not a directory: {path}")
    return real


def inside(path, root):
    """True when the resolved path is root or below it, compared by components (case-folded on Windows).

    Paths on different drives are never inside each other.
    """
    path, root = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(root))
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:  # different drives, or a mix of absolute and relative paths
        return False


def _rel(rel, what):
    bad = (not isinstance(rel, str) or not rel or os.path.isabs(rel) or rel[0] in "/\\"
           or ".." in rel.replace("\\", "/").split("/"))
    # Windows: no drive-relative paths (C:notes) and no alternate data streams (note.md:hidden).
    if not bad and os.name == "nt" and (os.path.splitdrive(rel)[0] or ":" in rel):
        bad = True
    if bad:
        raise ConfigError(f"{what} must be a relative path without '..' (got {rel!r})")
    return rel


def excluded(name, patterns):
    low = name.lower()
    return any(fnmatch.fnmatch(low, p.lower()) for p in tuple(patterns) + DENY_PATTERNS)


def resolve_file(root, rel, kind, exclude, extra_roots=None):
    """A Source for root/rel: refused if it escapes root (or extra_roots), excluded by name, or missing."""
    label = rel.replace(os.sep, "/")
    full = os.path.join(root, rel)
    if any(excluded(part, exclude) for part in rel.replace("\\", "/").split("/")):
        return Source(kind, label, full, "excluded", "matches an exclusion pattern")
    if not os.path.lexists(full):
        return Source(kind, label, full, "missing", "not found")
    real = os.path.realpath(full)
    if not inside(real, root):
        return Source(kind, label, full, "refused", "symlink escapes its root")
    if extra_roots is not None and not any(inside(real, r) for r in extra_roots):
        return Source(kind, label, full, "refused", "outside the permitted Markdown roots")
    if not os.path.isfile(real):
        return Source(kind, label, full, "missing", "not a regular file")
    return Source(kind, label, real, "ok")


def read(path=None):
    """(path, parsed TOML) of the configuration, with actionable errors."""
    path = config_path(path)
    try:
        with open(path, "rb") as f:
            return path, tomllib.load(f)
    except FileNotFoundError:
        raise ConfigError(f"no configuration at {path}; create one with `pai init …` (see `pai init --help`)"
                          + ("" if PACKAGED else " or copy pai.example.toml"))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"invalid TOML in {path}: {e}")


def load(project_key, path=None):
    path, data = read(path)
    with open(path, encoding="utf-8") as f:
        text = f.read()
    mine = _dotted(("projects", project_key))
    errors = [p for p in check_core(text, path) if p.level == "error"  # another project's table is doctor's to report
              and not (p.field.startswith("projects.") and p.field != mine and not p.field.startswith(mine + "."))]
    if errors:  # A3: a wrong field stops every command that uses this project; `pai doctor` lists them all
        raise ConfigError("\n".join(str(p) for p in errors) + "\n(every field: docs/CONFIG.md; check again with `pai doctor %s`)"
                          % project_key)
    projects = data.get("projects", {})
    if project_key not in projects:
        known = ", ".join(sorted(projects)) or "none"
        raise ConfigError(f"project {project_key!r} not registered in {path}; known: {known}")
    return from_dict(project_key, projects[project_key])


def from_dict(project_key, p):
    """Validate one project table and resolve its sources (no file is written)."""
    if not isinstance(p, dict):
        raise ConfigError(f"[projects.{project_key}] must be a table")
    repo = _real_dir(p.get("repo"), "repo")
    from pai import vault as vaultmod  # one resolver for every command (R6-COR-043)
    if not is_absolute(p.get("vault")):
        raise ConfigError(f"vault must be an absolute path (got {p.get('vault')!r})"
                          + vaultmod.container_hint(p.get("vault")))
    try:
        vault = vaultmod.resolve(config_vault=p.get("vault"), env={}, inbox=p.get("inbox") or "Agent Inbox")[0]
    except vaultmod.VaultError as e:
        raise ConfigError(str(e))
    if inside(repo, vault) or inside(vault, repo):
        raise ConfigError("repo and vault must not contain each other")
    roots = []
    for r in p.get("markdown_roots", []):
        real = os.path.realpath(os.path.join(vault, _rel(r, "markdown_roots entry")))
        if not inside(real, vault):
            raise ConfigError(f"markdown root escapes the vault: {r}")
        roots.append(real)
    memory_rel = _rel(p.get("memory", ""), "memory")
    memory = os.path.realpath(os.path.join(vault, memory_rel))
    inbox_rel = _rel(p.get("inbox", ""), "inbox")
    inbox = os.path.realpath(os.path.join(vault, inbox_rel))
    for name, real in (("memory", memory), ("inbox", inbox)):
        if not inside(real, vault) or real == vault:
            raise ConfigError(f"{name} must resolve to a directory inside the vault")
    if not os.path.isdir(inbox):
        raise ConfigError(f"inbox does not exist: {inbox_rel} (create that folder in the vault yourself; pai does not create it)")
    budget = int(p.get("budget_chars", 16000))
    if not 2000 <= budget <= 200000:
        raise ConfigError("budget_chars must be between 2000 and 200000")
    proj = Project(
        key=project_key, name=p.get("name", project_key), repo=repo, vault=vault,
        memory=memory, memory_rel=memory_rel, inbox=inbox, inbox_rel=inbox_rel, markdown_roots=roots,
        instructions=[_rel(x, "instructions entry") for x in p.get("instructions", ["AGENTS.md"])],
        repo_docs=[_rel(x, "repo_docs entry") for x in p.get("repo_docs", [])],
        project_notes=[_rel(x, "project_notes entry") for x in p.get("project_notes", [])],
        exclude=list(p.get("exclude", [])),
        always_include=[s.lower() for s in p.get("always_include", DEFAULT_ALWAYS)],
        instruction_always=[s.lower() for s in p.get("instruction_always", [])],
        proposal_files=list(p.get("proposal_files", DEFAULT_PROPOSAL_FILES)),
        budget_chars=budget, max_section_chars=int(p.get("max_section_chars", 2500)),
        required_section_chars=int(p.get("required_section_chars", 1500)),
    )
    proj.sources = gather_sources(proj)
    return proj


def gather_sources(proj):
    """Resolve every registered source. The memory package is listed non-recursively, *.md only."""
    out = []
    for rel in proj.instructions:
        out.append(resolve_file(proj.repo, rel, "instructions", proj.exclude))
    for rel in proj.repo_docs:
        out.append(resolve_file(proj.repo, rel, "repo-doc", proj.exclude))
    for rel in proj.project_notes:
        out.append(resolve_file(proj.vault, rel, "vault-note", proj.exclude, extra_roots=proj.markdown_roots or None))
    if not os.path.isdir(proj.memory):
        out.append(Source("memory", proj.memory_rel, proj.memory, "missing", "memory package directory not found"))
    else:
        for name in sorted(os.listdir(proj.memory)):
            rel = os.path.join(proj.memory_rel, name)
            if not name.lower().endswith(".md"):
                continue
            out.append(resolve_file(proj.vault, rel, "memory", proj.exclude,
                                    extra_roots=[proj.memory]))
    return out


# ---------------------------------------------------------------- strict checks (A3; R7-INIT-003, docs/CONFIG.md)
# One table per file: every field, its kind, its default and what it is for. check_core / check_round /
# check_workbench read only the text (never the paths it names), so the launcher can run them before
# every command; `pai doctor` adds the checks that look at the disk. Each problem names the file,
# the line, the field, what is wrong and how to fix it.

Field = namedtuple("Field", "kind default required doc")
CONFIG_FORMAT = "pai-config/1"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
JEV_PLACES = ("store", "file", "env", "none")
CORE_KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
ROUND_PROJECT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
ROUND_LANE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
GITHUB = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
BRANCH = re.compile(r"^(?!/)(?!.*(?:\.\.|//|@\{|\.lock$|/$))[A-Za-z0-9._/-]{1,200}$")
SECRET_KEY = re.compile(r"(api[_-]?key|token|secret|password|passphrase|credential)", re.I)

# Table patterns: "" is the top level, "*" one name chosen by the user (a project, a lane, a kind).
CORE_FIELDS = {
    "pai": {
        "format": Field(f"const:{CONFIG_FORMAT}", CONFIG_FORMAT, False, "format of this file"),
        "home": Field("abspath", None, False, "the pai home: this file, round.toml, the key file, init records"),
        "round_config": Field("abspath", None, False, "this project's round.toml"),
        "workbench_project": Field("abspath", None, False, "this project's workbench file"),
    },
    "secrets": {
        "jev": Field("enum:" + "|".join(JEV_PLACES), "none", False, "where the JEV key is kept (never the key)"),
    },
    "projects.*": {
        "name": Field("str", "the table name", False, "display name"),
        "repo": Field("abspath", None, True, "the main clone"),
        "vault": Field("abspath", None, True, "the Markdown folder (Obsidian vault or pai's own)"),
        "memory": Field("relpath", None, True, "memory package, relative to the vault"),
        "inbox": Field("relpath", None, True, "handoffs and rounds, relative to the vault; must exist"),
        "instructions": Field("relpaths", ["AGENTS.md"], False, "instruction files in the repo"),
        "repo_docs": Field("relpaths", [], False, "more repository documents for pai context"),
        "instruction_always": Field("strs", [], False, "instruction headings always included"),
        "markdown_roots": Field("relpaths", [], False, "vault folders project notes may come from"),
        "project_notes": Field("relpaths", [], False, "project notes, relative to the vault"),
        "proposal_files": Field("strs", list(DEFAULT_PROPOSAL_FILES), False, "memory files that hold proposals"),
        "exclude": Field("strs", [], False, "file name patterns never read"),
        "always_include": Field("strs", "built-in list", False, "section words pai context always keeps"),
        "budget_chars": Field("int:2000:200000", 16000, False, "pai context output budget in characters"),
        "max_section_chars": Field("int:100:200000", 2500, False, "longest single section pai context keeps"),
        "required_section_chars": Field("int:0:200000", 1500, False, "room kept for required sections"),
    },
}
ROUND_FIELDS = {
    "": {
        "vault": Field("path", None, False, "the vault (must have an Agent Inbox folder)"),
        "search": Field("paths", ["~", "/srv"], False, "where pai round looks for the main clone"),
        "search_depth": Field("int:1:10", 5, False, "folder levels below each search entry"),
    },
    "pai": {
        "core_config": Field("abspath", None, False, "this project's core configuration"),
        "workbench_project": Field("abspath", None, False, "this project's workbench file"),
    },
    "project.*": {
        "github": Field("github", None, False, "OWNER/NAME of a GitHub origin"),
        "origin_url": Field("url", None, False, "the exact origin URL when it is not GitHub (F4)"),
        "base_branch": Field("branch", "main", False, "the branch rounds start from"),
        "prompt": Field("str", None, False, "round prompt note, relative to the vault or absolute"),
        "trusted_root": Field("path", "~/workspace/{project}-workers/{round}", False, "lane worktrees ({round})"),
        "work_root": Field("path", "~/.cache/{project}-{round}", False, "lane work folders ({project}, {round})"),
        "tmux_session": Field("str", "PROJECT-ROUND", False, "tmux session of the round"),
        "window_prefix": Field("str", "", False, "prefix of each lane's tmux window"),
        "session_name": Field("str", "{PROJECT} {round} {lane}", False, "agent session name"),
        "lanes": Field("lanes", [], False, "lanes when neither --lane nor LANES.toml names them"),
        "core_project": Field("str", "the project name", False, "its key in the core configuration (R7-RUL-033)"),
    },
    "routing": {
        "default_model": Field("model", None, False, "model for a lane without its own (F17)"),
        "default_effort": Field("effort", None, False, "effort for a lane without its own (F17)"),
    },
    "routing.kinds.*": {
        "who": Field("str", None, False, "who does this kind of work"),
        "model": Field("model", None, False, "model for this kind"),
        "effort": Field("effort", None, False, "effort for this kind"),
    },
    "routing.lanes.*": {
        "model": Field("model", None, False, "this lane's model (LANES.toml wins)"),
        "effort": Field("effort", None, False, "this lane's effort (LANES.toml wins)"),
    },
    "budget": {
        "jev_usd_per_mtok": Field("float:0:1000", 0.042, False, "JEV price per million tokens, USD"),
        "pause_at_usd": Field("float:0.01:1000000", None, False, "pause the round once pai round budget's total reaches this, USD (unset: off)"),
    },
    "run": {
        "add_round_docs": Field("bool", False, False, "give every lane --add-dir for the round's state folder and the prompt "
                                "library (a12 F2)"),
    },
    "headless": {
        "max_budget_usd": Field("float:0.01:1000", None, False, "cap of one `pai round launch --headless` run, USD "
                                "(PFX-011; the flag wins)"),
        "allowed_tools": Field("strs", [], False, "Claude Code allow rules of every headless run, passed as "
                               "--allowedTools; permission rules are the owner's decision (manual §6)"),
        "mcp_config": Field("path", None, False, "the one MCP config file (JSON) of headless runs, passed as --mcp-config "
                            "(--strict-mcp-config is always on; unset: no MCP server loads)"),
        "disallowed_tools": Field("strs", [], False, "Claude Code deny rules added to the built-in list of every headless "
                                  "run (--disallowedTools); a built-in rule cannot be removed"),
        "quiet_after_s": Field("float:1:10000000", None, False, "seconds without any output after which pai round status "
                               "marks a headless run quiet too long (unset: 900)"),
    },
}


class Problem:
    """One mistake in a configuration file. str() is the line pai prints."""

    def __init__(self, path, line, field, message, fix="", level="error"):
        self.path, self.line, self.field, self.message, self.fix, self.level = path, line, field, message, fix, level

    def __str__(self):
        where = f"{self.path} line {self.line}" if self.line else str(self.path)
        return f"{where}: {self.field}: {self.message}" + (f"\n  fix: {self.fix}" if self.fix else "")

    def __repr__(self):
        return f"Problem({self!s})"


def _key_path(fragment):
    """The key path of a TOML header (`[a."b c"]`) or key (`a.b`) as a tuple, or None."""
    try:
        data = tomllib.loads(fragment)
    except tomllib.TOMLDecodeError:
        return None
    path = []
    while isinstance(data, dict) and len(data) == 1:
        k, data = next(iter(data.items()))
        path.append(k)
        if isinstance(data, list):  # [[array of tables]]
            data = data[0] if data else None
    return tuple(path)


def line_map(text):
    """{key path tuple: 1-based line} for every table header and key line. Lines inside multi-line
    strings or arrays may be missed; a problem then falls back to its table's line."""
    out, table = {}, ()
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^\[\[?\s*([^\[\]]+?)\s*\]\]?\s*(#.*)?$", line)
        if m:
            p = _key_path("[%s]" % m.group(1))
            if p is not None:
                table = p
                for i in range(1, len(p) + 1):  # [a.b] also locates a
                    out.setdefault(p[:i], n)
            continue
        m = re.match(r"^((?:[A-Za-z0-9_-]+|\"[^\"]*\"|'[^']*')(?:\s*\.\s*(?:[A-Za-z0-9_-]+|\"[^\"]*\"|'[^']*'))*)\s*=", line)
        if m:
            p = _key_path(m.group(1) + " = 0")
            if p is not None:
                out.setdefault(table + p, n)
    return out


def _line(lines, path):
    path = tuple(path)
    while path:
        if path in lines:
            return lines[path]
        path = path[:-1]
    return None


def _dotted(path):
    return ".".join(p if re.fullmatch(r"[A-Za-z0-9_-]+", p) else json.dumps(p, ensure_ascii=False) for p in path)


def _typename(v):
    return {str: "a string", int: "an integer", float: "a number", bool: "true/false", list: "a list",
            dict: "a table"}.get(type(v), type(v).__name__)


def _value_problem(kind, v):
    """What is wrong with value v of this kind, or None."""
    name, _, arg = kind.partition(":")
    if name in ("str", "abspath", "path", "relpath", "github", "url", "branch", "model", "effort", "enum", "const"):
        if not isinstance(v, str):
            return f"must be a string (got {_typename(v)})"
        if name != "str" and not v.strip():
            return "must not be empty"
    if name == "const" and v != arg:
        return f"must be \"{arg}\" (got {v!r})"
    if name == "abspath" and not is_absolute(v):
        return f"must be an absolute path (got {v!r})"
    if name == "path" and not (is_absolute(v) or v == "~" or v.startswith(("~/", "~\\"))):
        return f"must be an absolute path or start with ~/ (got {v!r})"
    if name == "relpath":
        try:
            _rel(v, "value")
        except ConfigError:
            return f"must be a path relative to its root, without '..' (got {v!r})"
    if name == "enum" and v not in arg.split("|"):
        return "must be one of %s (got %r)" % (", ".join(arg.split("|")), v)
    if name == "effort" and v not in EFFORTS:
        return "must be one of %s (got %r)" % (", ".join(EFFORTS), v)
    if name == "model" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,63}", v):  # = round_launch.MODEL_RE
        return f"must be a model name such as sonnet or claude-sonnet-5-5 (got {v!r})"
    if name == "github" and not GITHUB.match(v):
        return f"must be \"OWNER/NAME\" (got {v!r})"
    if name == "url":
        if re.search(r"\s", v):
            return "must not contain spaces"
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://[^/@]*:[^/@]*@", v):
            return "contains a password: give the URL without it (Git's credential helper keeps it)"
    if name == "branch" and not BRANCH.match(v):
        return f"must be a branch name such as main (got {v!r})"
    if name == "bool" and not isinstance(v, bool):
        return f"must be true/false (got {_typename(v)})"
    if name in ("relpaths", "strs", "paths", "lanes"):
        if not isinstance(v, list):
            return f"must be a list (got {_typename(v)})"
        each = {"relpaths": "relpath", "strs": "str", "paths": "path", "lanes": "str"}[name]
        for i, x in enumerate(v, 1):
            why = _value_problem(each, x)
            if why:
                return f"entry {i}: {why}"
            if name == "lanes" and not ROUND_LANE.match(x):
                return f"entry {i}: lane names are letters, digits, _ and - (got {x!r})"
    if name in ("int", "float"):
        lo, hi = (float(x) for x in arg.split(":"))
        ok = isinstance(v, int) and not isinstance(v, bool) if name == "int" else (
            isinstance(v, (int, float)) and not isinstance(v, bool))
        if not ok:
            return f"must be {'a whole number' if name == 'int' else 'a number'} (got {_typename(v)})"
        if not lo <= v <= hi:
            return "must be between %s and %s (got %s)" % (f"{lo:g}", f"{hi:g}", v)
    return None


def _fix(table, key, f):
    hint = {"abspath": "an absolute path, for example \"/path/to/folder\"", "path": "an absolute path or ~/…",
            "relpath": "a relative path (no leading / and no ..)", "github": "\"OWNER/NAME\"",
            "effort": "one of " + ", ".join(EFFORTS)}.get(f.kind.partition(":")[0])
    shown = f"under [{table}]" if table else "at the top of the file"
    return f"set {key} {shown}" + (f" to {hint}" if hint else "") + "; docs/CONFIG.md lists every field"


def _check(data, fields, lines, path, known_tables):
    problems = []

    def add(p, message, fix="", level="error"):
        problems.append(Problem(path, _line(lines, p), _dotted(p) if p else "(file)", message, fix, level))

    def walk(table_pattern, prefix, body):
        spec = fields[table_pattern]
        for key, value in body.items():
            p = prefix + (key,)
            if key in spec:
                why = _value_problem(spec[key].kind, value)
                if why:
                    add(p, why, _fix(_dotted(prefix), key, spec[key]))
                continue
            child = (table_pattern + "." if table_pattern else "") + key
            star = (table_pattern + "." if table_pattern else "") + "*"
            if isinstance(value, dict) and (child in fields or star in fields or any(
                    t.startswith(child + ".") for t in fields)):
                continue  # a sub-table, checked on its own
            if SECRET_KEY.search(key) and isinstance(value, str):
                add(p, "looks like a key or password: keys never belong in a configuration file",
                    "remove the line; keep the key with `pai init --api` (credential store or the key file)")
                continue
            close = difflib.get_close_matches(key, list(spec), n=1)
            add(p, "unknown field" + (f" (did you mean {close[0]}?)" if close else ""),
                f"remove it or correct its name; known here: {', '.join(spec)}")
        for key, f in spec.items():
            if f.required and key not in body:
                add(prefix, f"{key} is missing; it is required", _fix(_dotted(prefix), key, f))

    def tables(pattern_parts, prefix, node):
        """Every concrete table matching a pattern such as project.* -> (prefix tuple, dict)."""
        if not pattern_parts:
            yield prefix, node
            return
        head, rest = pattern_parts[0], pattern_parts[1:]
        if not isinstance(node, dict):
            return
        items = node.items() if head == "*" else ([(head, node[head])] if head in node else [])
        for k, v in items:
            if isinstance(v, dict):
                yield from tables(rest, prefix + (k,), v)
            else:
                add(prefix + (k,), f"must be a table (got {_typename(v)})", "write it as [%s]" % _dotted(prefix + (k,)))

    top_fields = fields.get("", {})
    for top, value in data.items():
        if top in top_fields or top in known_tables:  # a known table of the wrong type: tables() says so
            continue
        what = "table" if isinstance(value, dict) else "field"
        names = list(known_tables) if what == "table" else list(top_fields)
        if what == "field" and SECRET_KEY.search(top) and isinstance(value, str):
            add((top,), "looks like a key or password: keys never belong in a configuration file",
                "remove the line; keep the key with `pai init --api` (credential store or the key file)")
            continue
        close = difflib.get_close_matches(top, names, n=1)
        add((top,), f"unknown {what}" + (f" (did you mean {close[0]}?)" if close else ""),
            "remove it or correct its name; known: " + (", ".join(names) or "none at the top of this file"))
    for pattern in fields:
        if pattern == "":
            walk("", (), {k: v for k, v in data.items() if k in top_fields})
            continue
        for prefix, body in tables(pattern.split("."), (), data):
            walk(pattern, prefix, body)
    problems.sort(key=lambda p: (p.line or 0, p.field))
    return problems


def _parse(text, path):
    try:
        return tomllib.loads(text), None
    except tomllib.TOMLDecodeError as e:
        m = re.search(r"line (\d+)", str(e))
        return None, Problem(path, int(m.group(1)) if m else None, "(file)", f"not valid TOML: {e}",
                             "correct that line (quotes around text, = between name and value)")


def check_core(text, path="config.toml"):
    """Every problem of a core configuration (A3), from its text only."""
    data, bad = _parse(text, path)
    if bad:
        return [bad]
    problems = _check(data, CORE_FIELDS, line_map(text), path, ("pai", "secrets", "projects"))
    lines = line_map(text)
    projects = data.get("projects")
    if not isinstance(projects, dict) or not projects:
        problems.append(Problem(path, None, "projects", "no [projects.NAME] table", "run `pai init` in your repository"))
    else:
        for key in projects:
            if not CORE_KEY.match(key):
                problems.append(Problem(path, _line(lines, ("projects", key)), _dotted(("projects", key)),
                                        "project name must be 1-32 characters of a-z, 0-9, _ and -, starting with a "
                                        "letter or digit", "rename the table"))
    return sorted(problems, key=lambda p: (p.line or 0, p.field))


def check_round(text, path="round.toml"):
    """Every problem of a round.toml (A3), from its text only. Fields: ROUND_FIELDS (shared with the rules lane)."""
    data, bad = _parse(text, path)
    if bad:
        return [bad]
    lines = line_map(text)
    problems = _check(data, ROUND_FIELDS, lines, path, ("pai", "project", "routing", "budget", "headless",
                                                       "run"))
    for name, body in (data.get("project") or {}).items() if isinstance(data.get("project"), dict) else ():
        p = ("project", name)
        if not ROUND_PROJECT.match(name):
            problems.append(Problem(path, _line(lines, p), _dotted(p), "project name: letters, digits, . _ - only",
                                    "rename the table"))
        if isinstance(body, dict) and not body.get("github") and not body.get("origin_url"):
            problems.append(Problem(path, _line(lines, p), _dotted(p), "neither github nor origin_url: pai round new "
                                    "needs --github or --origin-url each time",
                                    "add github = \"OWNER/NAME\" or origin_url = \"URL\" (pai init writes the one "
                                    "that fits)", level="warning"))
    for name in ((data.get("routing") or {}).get("lanes") or {}) if isinstance(data.get("routing"), dict) else ():
        if not ROUND_LANE.match(name):
            p = ("routing", "lanes", name)
            problems.append(Problem(path, _line(lines, p), _dotted(p), "lane names are letters, digits, _ and -",
                                    "rename the table"))
    return sorted(problems, key=lambda p: (p.line or 0, p.field))


def check_workbench(text, path="project.toml", scope="project"):
    """Every problem of a workbench file, with line numbers: the workbench's own rules (swarm/wbconfig.py)."""
    data, bad = _parse(text, path)
    if bad:
        return [bad]
    import sys
    from pai import launch
    d = launch.workbench_dir()
    if not d:
        return [Problem(path, None, "(file)", "the pai workbench is not in this installation, so this file cannot "
                        "be checked", level="warning")]
    if d not in sys.path:
        sys.path.insert(0, d)
    import wbconfig
    lines = line_map(text)
    out = []
    for key, why in wbconfig.validate(data, scope):
        p = tuple(key.split("."))
        out.append(Problem(path, _line(lines, p), key, why, "correct it with `pai config edit`, or re-run `pai init --update`"))
    return sorted(out, key=lambda p: (p.line or 0, p.field))


def check_file(kind, path):
    """check_core / check_round / check_workbench on a file; a missing or unreadable file is one problem."""
    fn = {"core": check_core, "round": check_round, "workbench": check_workbench}[kind]
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        return [Problem(path, None, "(file)", "does not exist", "run `pai init` in your repository")]
    except (OSError, UnicodeDecodeError) as e:
        return [Problem(path, None, "(file)", f"cannot be read: {e}", "check its permissions and encoding (UTF-8)")]
    return fn(text, path)
