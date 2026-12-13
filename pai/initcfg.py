"""`pai init`: build a local configuration from explicit paths.

- Without --write it only previews. It prints the TOML and the validation
  result and writes nothing.
- With --write it creates the file exclusively (O_EXCL). It refuses if the
  file exists. On POSIX systems the file gets mode 0600 (owner read/write).
  Windows ignores POSIX modes: the file inherits the folder's ACLs, so keep it
  in a folder only you can read.
- It looks only at the paths it is given: no scanning of home, vault or
  credential stores. It creates no vault folder and edits no note.
"""

import json
import os
import re
import tomllib
import urllib.parse

from pai import config

PROJECT_KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def _q(value):
    # JSON string escapes (\" \\ \n \uXXXX) are valid TOML basic strings.
    return json.dumps(value, ensure_ascii=False)


def _list(values):
    return "[" + ", ".join(_q(v) for v in values) + "]"


def render(key, a):
    lines = [
        "# pai local configuration, created by `pai init`. It holds this machine's paths: keep it private.",
        "# Edit by hand to add more projects; `pai init` never overwrites it.",
        "",
        f"[projects.{key}]",
        f"name = {_q(a['name'] or key)}",
        f"repo = {_q(a['repo'])}",
        f"instructions = {_list(a['instructions'])}",
        f"repo_docs = {_list(a['repo_docs'])}",
        f"instruction_always = {_list(a['instruction_always'])}",
        f"vault = {_q(a['vault'])}",
        f"memory = {_q(a['memory'])}",
        f"inbox = {_q(a['inbox'])}",
        f"markdown_roots = {_list(a['markdown_roots'])}",
        f"project_notes = {_list(a['project_notes'])}",
        f"proposal_files = {_list(a['proposal_files'])}",
        "exclude = []",
        f"budget_chars = {int(a['budget'])}",
        "max_section_chars = 2500",
        "required_section_chars = 1500",
        "",
    ]
    return "\n".join(lines)


def prepare(key, a):
    """(toml_text, project) after full validation; raises ConfigError with an actionable message."""
    if not PROJECT_KEY.match(key or ""):
        raise config.ConfigError("project key must be 1-32 characters of [a-z0-9_-], starting with a letter or digit")
    for name in ("repo", "vault"):
        if not config.is_absolute(a.get(name)):
            raise config.ConfigError(f"--{name} must be an absolute path to an existing directory")
    if not a.get("memory") or not a.get("inbox"):
        raise config.ConfigError("--memory and --inbox are required (paths relative to the vault)")
    text = render(key, a)
    try:
        data = tomllib.loads(text)  # the file we would write must parse
    except tomllib.TOMLDecodeError as e:
        raise config.ConfigError("a path or name contains a control character that a configuration file cannot hold "
                                 "(%s); nothing was written" % e)
    project = config.from_dict(key, data["projects"][key])
    return text, project


def write(path, text):
    parent = os.path.dirname(os.path.abspath(path)) or "."
    if not os.path.isdir(parent) and config.PACKAGED and os.path.abspath(path) == os.path.abspath(config.DEFAULT_CONFIG):
        os.makedirs(parent, mode=0o700, exist_ok=True)  # an installed package's own default folder
    if not os.path.isdir(parent):
        raise config.ConfigError(f"directory for the configuration does not exist: {parent} (create it first)")
    if os.path.lexists(path):
        raise config.ConfigError(f"{path} already exists; pai init never overwrites it. Edit it by hand "
                                 "(append the previewed [projects.…] table) or pass --config NEW_PATH")
    try:  # O_EXCL also covers a file created between the check above and this call
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise config.ConfigError(f"{path} appeared while writing; pai init never overwrites it")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


# ---------------------------------------------------------------- one-step init templates (R7-INIT-002, docs/INIT.md)

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "init")
# template file -> (where init writes it, relative to its group root; rendered as TOML?)
TEMPLATES = {
    "example.config": ("config.toml", True),
    "round.example.config": ("round.toml", True),
    "AGENTS.md.template": ("AGENTS.md", False),
    "CLAUDE.md.template": ("CLAUDE.md", False),
    "env.example": (".env.example", False),
    "gitignore.template": (".gitignore", False),
}
PLACEHOLDER = re.compile(r"\{\{([A-Z][A-Z0-9_]*)\}\}")


def template(name):
    """The text of one template in pai/templates/init/."""
    if name not in TEMPLATES:
        raise config.ConfigError(f"no init template {name!r} (known: {', '.join(sorted(TEMPLATES))})")
    with open(os.path.join(TEMPLATE_DIR, name), encoding="utf-8") as f:
        return f.read()


def render_template(text, values, toml=False):
    """Fill {{NAME}} placeholders. A value of None comments out every line that uses it (an optional
    field, e.g. github vs origin_url). In TOML templates every placeholder sits inside a quoted
    string, so values are escaped as TOML basic-string content. A placeholder without a value is an
    error: nothing half-filled is ever written."""
    missing = sorted({m for m in PLACEHOLDER.findall(text) if m not in values})
    if missing:
        raise config.ConfigError("init template placeholders without a value: " + ", ".join(missing))
    out = []
    for line in text.split("\n"):
        names = PLACEHOLDER.findall(line)
        if any(values[n] is None for n in names):
            if not line.lstrip().startswith("#"):
                line = "# " + line
            line = PLACEHOLDER.sub(lambda m: "" if values[m.group(1)] is None else str(values[m.group(1)]), line)
        else:
            line = PLACEHOLDER.sub(lambda m: _q(str(values[m.group(1)]))[1:-1] if toml else str(values[m.group(1)]),
                                   line)
        out.append(line)
    return "\n".join(out)


def permission_note():
    """What protects the written file on this platform, stated without overclaiming."""
    if os.name == "nt":
        return ("POSIX mode 0600 does not apply on Windows; the file inherits the folder's ACLs, "
                "so keep it in a folder only you can read")
    return "mode 0600: readable and writable by the owner only"


# ---------------------------------------------------------------- the write preview (F23; R7-INIT-004)

GITIGNORE_LINES = (".env", ".env.*", "!.env.example")
REPO_FILES = ("AGENTS.md", "CLAUDE.md", ".env.example", ".gitignore")
VAULT_OWN = "PAI"  # in an owner's vault pai writes below this folder only (F23)
INBOX_DIR = "Agent Inbox"  # ... plus this one folder, which init creates when it is missing (PFX-014)


class PlanItem:
    """One line of the preview: group (repository | configuration | vault), root, path relative to the
    root (absolute when it lies elsewhere), state (new | exists | update) and a short note."""
    __slots__ = ("group", "root", "rel", "state", "note")

    def __init__(self, group, root, rel, state, note=""):
        self.group, self.root, self.rel, self.state, self.note = group, root, rel, state, note

    def path(self):
        return self.rel if os.path.isabs(self.rel) else os.path.join(self.root, self.rel)

    def __repr__(self):
        return f"PlanItem({self.group}, {self.rel!r}, {self.state})"

    def __eq__(self, other):
        return isinstance(other, PlanItem) and all(getattr(self, k) == getattr(other, k) for k in self.__slots__)


def _read_text(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def vault_rel_problem(rel, managed):
    """Why pai init may not write `rel` into the vault, or None. A vault path is relative, without '..';
    in an owner's vault (managed False) it must lie below PAI/ (F23), except the one folder `Agent Inbox/` itself,
    which `pai round` and the handoffs need (PFX-014): created empty, nothing is ever put there by init."""
    norm = rel.replace("\\", "/")
    if not norm or norm.startswith("/") or os.path.isabs(rel) or ".." in norm.split("/") or re.match(r"^[A-Za-z]:", norm):
        return f"vault path {rel!r} must be relative, without '..'"
    if not managed and norm.rstrip("/") != INBOX_DIR and norm.split("/")[0] != VAULT_OWN:
        return f"vault path {rel!r} is outside {VAULT_OWN}/: pai init writes only below {VAULT_OWN}/ in your vault"
    return None


def plan_files(project, repo, configs, vault, vault_managed, vault_files=(), manual=True, manual_action=None,
               git_pointers=None, exists=os.path.lexists, read=_read_text):
    """What `pai init` would write, as PlanItems in three groups; writes nothing (F23).

    project: the project name; repo: the main clone; configs: {"core": path, "round": path, "workbench": path};
    vault: its root; vault_managed: True for pai's own folder, False for the owner's vault (then every
    vault_files entry must be below PAI/, else ConfigError); vault_files: paths relative to the vault, a
    trailing / for a folder; manual: whether the mastermind manual is written (manual_action: the
    `action` of mastermind_local.install's preview, create | update | unchanged, when known);
    git_pointers: {key: value} pai init sets in the repository's Git configuration, None to skip.
    exists/read are the only ways it looks at the disk (tests pass fakes)."""
    for rel in vault_files:
        why = vault_rel_problem(rel, vault_managed)
        if why:
            raise config.ConfigError(why)
    items = []
    for name in REPO_FILES:
        path = os.path.join(repo, name)
        if not exists(path):
            note = {"AGENTS.md": "constitution skeleton (L0)", "CLAUDE.md": "@AGENTS.md",
                    ".env.example": "variable names only", ".gitignore": "ignores .env"}[name]
            items.append(PlanItem("repository", repo, name, "new", note))
            continue
        text = read(path) or ""
        if name == ".gitignore":
            have = {l.strip() for l in text.splitlines()}
            missing = [l for l in GITIGNORE_LINES if l not in have]
            items.append(PlanItem("repository", repo, name, "update" if missing else "exists",
                                  "+ " + ", ".join(missing) if missing else "left alone"))
        elif name == "CLAUDE.md" and not any(l.strip() == "@AGENTS.md" for l in text.splitlines()):
            items.append(PlanItem("repository", repo, name, "exists",
                                  "left alone; it has no @AGENTS.md line, so Claude Code does not read AGENTS.md: "
                                  "add that line yourself"))
        else:
            items.append(PlanItem("repository", repo, name, "exists", "left alone"))
    if manual:
        action = manual_action or ("update" if exists(os.path.join(repo, "CLAUDE.local.md")) else "create")
        state = {"create": "new", "update": "update", "unchanged": "exists"}[action]
        items.append(PlanItem("repository", repo, "CLAUDE.local.md", state,
                              "mastermind manual (untracked; .git/info/exclude)"))
    if git_pointers:
        items.append(PlanItem("repository", repo, os.path.join(".git", "config"), "update",
                              "[pai] " + ", ".join(sorted(k.split(".", 1)[-1] for k in git_pointers))))
    home = os.path.dirname(configs["core"])
    for kind, table, note in (("core", "projects", "core: [projects.%s]"), ("round", "project", "round: [project.%s]"),
                              ("workbench", None, "workbench project %s")):
        path = configs[kind]
        rel = os.path.relpath(path, home) if config.inside(path, home) else path
        if not exists(path):
            items.append(PlanItem("configuration", home, rel, "new", note % project))
        elif table is None:
            items.append(PlanItem("configuration", home, rel, "exists", "left alone (pai init --update changes it)"))
        else:
            try:
                data = tomllib.loads(read(path) or "")
            except tomllib.TOMLDecodeError:
                items.append(PlanItem("configuration", home, rel, "exists", "not valid TOML: `pai doctor` shows the "
                                      "line; fix it, then run pai init again"))
                continue
            have = isinstance(data.get(table), dict) and project in data[table]
            items.append(PlanItem("configuration", home, rel, "exists" if have else "update",
                                  "left alone: it has [%s.%s]" % (table, project) if have else "+ " + note % project))
    for rel in vault_files:
        path = os.path.join(vault, rel.rstrip("/"))
        note = "folder" if rel.endswith("/") else ""
        if rel.rstrip("/") == INBOX_DIR:
            note = "folder (handoffs and rounds)"
        items.append(PlanItem("vault", vault, rel, "exists" if exists(path) else "new", note))
    return items


def needs_vault_confirmation(items, vault_managed):
    """An owner's vault gets its own question before anything is written there (F23)."""
    return not vault_managed and any(i.group == "vault" and i.state != "exists" for i in items)


def format_plan(items, vault_managed=True):
    """The preview as text, one block per group (docs/INIT.md, step 9)."""
    out, seen = [], None
    for it in items:
        if it.group != seen:
            seen = it.group
            extra = "" if it.group != "vault" else ("   (pai's own folder)" if vault_managed else
                                                    "   (your vault: only below PAI/, and the folder Agent Inbox/)")
            out.append(f"{it.group}  {it.root}{extra}")
        out.append(f"  {it.state:8} {it.rel:28} {it.note}".rstrip())
    return "\n".join(out) + "\n"


# ================================================================ the one-step `pai init` (Block B; docs/INIT.md)

import datetime
import hashlib
import shutil
import sys

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")  # core, round and workbench all accept it
GITHUB_URL = re.compile(r"github\.com[:/]+([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
MANAGED_VAULT_DIRS = ("Agent Inbox/", "PAI/memory/", "PAI/prompts/", "PAI/templates/")
OWNER_VAULT_DIRS = ("Agent Inbox/", "PAI/memory/", "PAI/prompts/", "PAI/templates/")
JEV_FILE = "jev.env"


class InitStop(Exception):
    """pai init stops: code 1 (refused, needs you) or 2 (usage); the message says what to do."""

    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------- git (A1, A13)

def _gitprep():
    """The workbench's git module: pai's core runs no programs itself, so every git command of init goes through
    swarm/gitprep.py (non-interactive, no terminal prompts)."""
    from pai import launch
    d = launch.workbench_dir()
    if not d:
        raise InitStop("the pai workbench (swarm/) is not in this installation; the one-step init needs it", 2)
    if d not in sys.path:
        sys.path.insert(0, d)
    import gitprep
    if not shutil.which(gitprep.git_bin()):  # git_bin() always names something ("git" at worst), so look it up
        raise InitStop("git is not installed: install it first (pai doctor shows how)", 2)
    return gitprep


def git(cwd, *args, timeout=120, net=False):
    g = _gitprep()
    try:
        return (g.git_net if net else g.git)(cwd, *args, timeout=timeout)
    except OSError as e:
        raise InitStop("git %s: %s" % (args[0] if args else "", e))
    except Exception as e:  # subprocess.TimeoutExpired, without importing subprocess here
        if type(e).__name__ == "TimeoutExpired":
            raise InitStop("git %s did not finish within %ds" % (args[0] if args else "", timeout))
        raise


def _git_out(cwd, *args):
    p = git(cwd, *args)
    return p.stdout.strip() if p.returncode == 0 else None


def repo_state(start):
    """("main", root) inside a main clone (any subfolder), ("linked", main clone or None) inside a linked worktree,
    ("gitdir", None) inside a .git folder or a bare repository, ("none", start) outside any repository."""
    if not os.path.isdir(start):
        return "none", start
    top = _git_out(start, "rev-parse", "--show-toplevel")
    if not top:
        if _git_out(start, "rev-parse", "--is-inside-git-dir") == "true":
            return "gitdir", None  # inside a .git folder or a bare repository: never a place for a new one
        return "none", start
    common = _git_out(start, "rev-parse", "--path-format=absolute", "--git-common-dir")
    gitdir = _git_out(start, "rev-parse", "--absolute-git-dir")
    if common and gitdir and os.path.realpath(common) != os.path.realpath(gitdir):
        main = os.path.normpath(os.path.dirname(common)) if os.path.basename(common) == ".git" else None  # git says C:/x
        return "linked", main
    return "main", os.path.realpath(top)


def create_repo(path, branch="main"):
    os.makedirs(path, exist_ok=True)
    p = git(path, "init", "-q", "-b", branch)
    if p.returncode:
        raise InitStop("git init failed in %s: %s" % (path, p.stderr.strip()))
    return os.path.realpath(path)


def clone_repo(url, dest):
    p = git(os.path.dirname(dest) or ".", "clone", "-q", url, dest, timeout=600, net=True)
    if p.returncode:
        raise InitStop("git clone %s failed: %s" % (url, p.stderr.strip()[-400:]))
    return os.path.realpath(dest)


def clone_dest(url, folder):
    """An empty folder takes the clone itself; otherwise ./NAME inside it."""
    if os.path.isdir(folder) and not os.listdir(folder):
        return folder
    name = re.sub(r"\.git$", "", url.rstrip("/").replace("\\", "/").split("/")[-1].split(":")[-1]) or "repo"
    return os.path.join(folder, name)


def remote_url(repo, remote="origin"):
    return _git_out(repo, "remote", "get-url", remote)


def github_slug(url):
    m = GITHUB_URL.search(url or "")
    return "%s/%s" % (m.group(1), m.group(2)) if m else None


def default_base(repo):
    """The remote's default branch when known, else the current branch, else main."""
    ref = _git_out(repo, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD")
    if ref and "/" in ref:
        return ref.split("/", 1)[1]
    return _git_out(repo, "symbolic-ref", "--short", "-q", "HEAD") or "main"


def has_commit(repo):
    return git(repo, "rev-parse", "-q", "--verify", "HEAD").returncode == 0


def identity_problem(repo):
    """None when git can make a commit here; else the two lines that set an identity (pai never sets one)."""
    name = os.environ.get("GIT_AUTHOR_NAME") or _git_out(repo, "config", "user.name")
    email = os.environ.get("GIT_AUTHOR_EMAIL") or _git_out(repo, "config", "user.email")
    if name and email:
        return None
    return ("git does not know who you are, so pai init made no commit. Set it once, then run pai init again:\n"
            '  git config --global user.name "Your Name"\n  git config --global user.email "you@example.com"')


def local_origin(path):
    """The origin URL to record for a bare repository at `path`. A path with whitespace cannot be an origin_url (the
    configuration refuses spaces), so it becomes a file:// URL with the same bytes percent-encoded; git decodes it."""
    if not re.search(r"\s", path):
        return path
    return "file://" + urllib.parse.quote(os.path.abspath(path), safe="/")


def make_local_remote(repo, bare, branch):
    """A bare repository on this machine as origin (FIRST-USE 2a, done by init)."""
    if os.path.exists(bare):
        raise InitStop("%s already exists; choose another remote, or add it yourself: git remote add origin %s" % (bare, bare))
    os.makedirs(os.path.dirname(bare), exist_ok=True)
    p = git(os.path.dirname(bare), "init", "-q", "--bare", "-b", branch, bare)
    if p.returncode:
        raise InitStop("git init --bare failed: %s" % p.stderr.strip())
    add_remote(repo, local_origin(bare))
    return bare


def add_remote(repo, url):
    p = git(repo, "remote", "add", "origin", url)
    if p.returncode:
        raise InitStop("git remote add origin failed: %s" % p.stderr.strip())


def first_commit(repo, files, branch, push):
    """Commit exactly these files (a new repository only) and push to a local remote pai created."""
    why = identity_problem(repo)
    if why:
        return why
    p = git(repo, "add", "--", *files)
    if p.returncode == 0:
        p = git(repo, "commit", "-q", "-m", "Start the repository (pai init)")
    if p.returncode:
        return "first commit failed: %s" % (p.stderr.strip() or p.stdout.strip())
    if push:
        p = git(repo, "push", "-q", "-u", "origin", branch, net=True)
        if p.returncode:
            return "push to the local remote failed: %s" % p.stderr.strip()
    return None


# ---------------------------------------------------------------- where everything goes (F13, F19, F21)

def paths(name, repo, env=None):
    """Every place one-step init writes, decided the way the readers find them (docs/INIT.md §4)."""
    env = os.environ if env is None else env
    exp = lambda p: os.path.abspath(os.path.expanduser(p))  # noqa: E731
    home = exp(env["PAI_HOME"]) if env.get("PAI_HOME") else None
    xdg_config = exp(env.get("XDG_CONFIG_HOME") or "~/.config")
    xdg_data = exp(env.get("XDG_DATA_HOME") or "~/.local/share")
    config_root = home or os.path.join(xdg_config, "pai")
    data_root = home or os.path.join(xdg_data, "pai")
    if env.get("PAI_CONFIG"):
        core = exp(env["PAI_CONFIG"])
    elif home:
        core = os.path.join(home, "config.toml")
    elif config.PACKAGED or os.path.exists(config.DEFAULT_CONFIG):
        core = config.DEFAULT_CONFIG  # the place every core command already looks
    else:
        core = os.path.join(config_root, "config.toml")  # not inside a pai checkout; found through pai.config
    round_home = exp(env["PAI_ROUND_HOME"]) if env.get("PAI_ROUND_HOME") else home
    round_cfg = exp(env["PAI_ROUND_CONFIG"]) if env.get("PAI_ROUND_CONFIG") else (
        os.path.join(round_home, "round.toml") if round_home else os.path.join(xdg_config, "pai", "round.toml"))
    wb_home = exp(env["PAI_WORKBENCH_HOME"]) if env.get("PAI_WORKBENCH_HOME") else (
        os.path.join(home, "workbench") if home else os.path.join(xdg_config, "pai-workbench"))
    return {
        "home": home, "config_root": config_root, "data_root": data_root, "core": core, "round": round_cfg,
        "round_home": round_home, "workbench_home": wb_home,
        "workbench": os.path.join(wb_home, "projects", name + ".toml"),
        "record": os.path.join(config_root, "init", name + ".json"), "jev_file": os.path.join(config_root, JEV_FILE),
        "remote": os.path.join(data_root, "remotes", name + ".git"), "vault": os.path.join(data_root, "vault"),
        "trusted_root": os.path.join(round_home, "workers", "{round}") if round_home else
        os.path.join(os.path.dirname(repo), name + "-workers", "{round}"),
        "work_root": os.path.join(round_home, "cache", "{project}-{round}") if round_home else
        os.path.join(exp("~/.cache"), "pai", "{project}-{round}"),
    }


# ---------------------------------------------------------------- shared writers: core and round configuration (R7-INIT-013)

def _split(name, marker):
    """(before, from marker line to the end) of a template; marker is the line that opens the project table."""
    text = template(name)
    i = text.index(marker)
    j = text.rfind("\n", 0, text.rfind("\n", 0, i)) + 1  # keep the one comment line above the table
    return text[:j], text[j:]


def _bare(text, table, name):
    """[table."name"] -> [table.name] when the name is a bare TOML key (the templates quote it so they parse raw)."""
    if re.fullmatch(r"[A-Za-z0-9_-]+", name):
        text = text.replace('[%s."%s"]' % (table, name), "[%s.%s]" % (table, name))
    return text


def _append_text(path, text, note):
    with open(path, encoding="utf-8") as f:
        old = f.read()
    sep = "" if old.endswith("\n") or not old else "\n"
    return old + sep + "\n# " + note + "\n" + text


def _write_new(path, text):
    os.makedirs(os.path.dirname(path) or ".", mode=0o700, exist_ok=True)
    write(path, text)


def _write_replace(path, text):
    tmp = "%s.%d.tmp" % (path, os.getpid())
    if os.path.lexists(tmp):  # left by an earlier run that stopped with the same process id
        os.remove(tmp)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def core_project(path, key, repo, vault, *, memory="PAI/memory", inbox="Agent Inbox", header=None, note="pai init",
                 write=False):
    """Make sure [projects.KEY] is in the core configuration at path: {"path", "project", "state": ok | add | create |
    problem, "text" (what is or would be written), "problem"}. One writer for `pai init` and `pai round new` (F21):
    the table comes from the commented template; a new file gets `header` (the template's [pai]/[secrets] part,
    rendered) or a short comment; an existing file gets the table appended and nothing else changes. The result is
    checked (strict check of the whole file, then the project's paths) before anything is written."""
    out = {"path": path, "project": key, "state": "ok", "text": None, "problem": None}
    if not PROJECT_KEY.match(key or ""):
        out.update(state="problem", problem="project name %r: 1-32 characters of a-z, 0-9, _ and -, starting with a "
                                            "letter or digit" % key)
        return out
    head, table = _split("example.config", '[projects."{{PROJECT}}"]')
    values = {"PROJECT": key, "REPO": repo, "VAULT": vault, "MEMORY": memory, "INBOX": inbox}
    table = _bare(render_template(table, values, toml=True), "projects", key)
    exists = os.path.exists(path)
    if exists:
        try:
            _, data = config.read(path)
        except config.ConfigError as e:
            out.update(state="problem", problem=str(e))
            return out
        if key in (data.get("projects") or {}):
            return out
        full = _append_text(path, table, "added by %s" % note)
    else:
        if header is None:
            header = ("# pai core configuration (pai-config/1), written by %s from pai/templates/init/example.config.\n"
                      "# It holds this machine's paths: keep it private. Fields: docs/CONFIG.md.\n\n" % note)
        full = header + table
    errors = _own_errors(config.check_core(full, path), ("projects", key), exists)
    if errors:
        out.update(state="problem", problem="\n".join(str(p) for p in errors))
        return out
    try:
        config.from_dict(key, tomllib.loads(full)["projects"][key])
    except (config.ConfigError, KeyError) as e:
        out.update(state="problem", problem=str(e))
        return out
    out.update(state="add" if exists else "create", text=full)
    if write:
        (_write_replace if exists else _write_new)(path, full)
    return out


def _own_errors(problems, table, appended):
    """The errors that stop a write. A new file must be clean; when a table is appended to an existing file, only
    the file's syntax and the new table count: a mistake in another project's table is `pai doctor`'s to report, and
    never a reason to refuse adding this one."""
    errors = [p for p in problems if p.level == "error"]
    if not appended:
        return errors
    mine = config._dotted(table)
    return [p for p in errors if p.field == "(file)" or p.field == mine or p.field.startswith(mine + ".")]


def core_header(p, jev="none"):
    head, _ = _split("example.config", '[projects."{{PROJECT}}"]')
    return render_template(head, {"CORE_CONFIG": p["core"], "ROUND_CONFIG": p["round"],
                                  "WORKBENCH_PROJECT": p["workbench"], "PAI_HOME": p["config_root"], "JEV_WHERE": jev},
                           toml=True)


def round_project(path, name, *, vault, search, base_branch, trusted_root, work_root, github=None, origin_url=None,
                  core_config=None, workbench_project=None, note="pai init", write=False):
    """Make sure [project.NAME] is in round.toml at path; same states as core_project. A new file is the whole template
    (vault, search, [pai], the project, the commented [routing]); an existing one gets the project table appended.
    Exactly one of github / origin_url is written (F4)."""
    out = {"path": path, "project": name, "state": "ok", "text": None, "problem": None}
    head, rest = _split("round.example.config", '[project."{{PROJECT}}"]')
    k = rest.index("# Which model and effort")
    table, tail = rest[:k], rest[k:]
    values = {"PROJECT": name, "GITHUB": github if github else None, "ORIGIN_URL": None if github else origin_url,
              "BASE_BRANCH": base_branch, "TRUSTED_ROOT": trusted_root, "WORK_ROOT": work_root,
              "VAULT": vault, "SEARCH": search, "CORE_CONFIG": core_config or "", "WORKBENCH_PROJECT": workbench_project or ""}
    exists = os.path.exists(path)
    if exists:
        with open(path, encoding="utf-8") as f:
            old = f.read()
        try:
            data = tomllib.loads(old)
        except tomllib.TOMLDecodeError as e:
            out.update(state="problem", problem="%s is not valid TOML: %s" % (path, e))
            return out
        if name in (data.get("project") or {}):
            return out
        full = _append_text(path, _bare(render_template(table, values, toml=True), "project", name), "added by %s" % note)
    else:
        full = _bare(render_template(head + table + tail, values, toml=True), "project", name)
        if not core_config:
            full = full.replace('core_config = ""\n', "")
        if not workbench_project:
            full = full.replace('workbench_project = ""\n', "")
    errors = _own_errors(config.check_round(full, path), ("project", name), exists)
    if errors:
        out.update(state="problem", problem="\n".join(str(p) for p in errors))
        return out
    out.update(state="add" if exists else "create", text=full)
    if write:
        (_write_replace if exists else _write_new)(path, full)
    return out


# ---------------------------------------------------------------- repository files (A8) and the manual (A10, A11)

def repo_file_text(name, values):
    """The text init writes for one repository file, from its template."""
    tname = {"AGENTS.md": "AGENTS.md.template", "CLAUDE.md": "CLAUDE.md.template", ".env.example": "env.example",
             ".gitignore": "gitignore.template"}[name]
    return render_template(template(tname), values)


def write_repo_files(repo, values, items):
    """Write the repository files the preview marked new or update; returns the paths written."""
    done = []
    for it in items:
        if it.group != "repository" or it.rel not in REPO_FILES or it.state == "exists":
            continue
        path = os.path.join(repo, it.rel)
        if it.state == "new":
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(repo_file_text(it.rel, values))
        else:  # .gitignore: append only the missing lines
            with open(path, encoding="utf-8") as f:
                have = {l.strip() for l in f.read().splitlines()}
            missing = [l for l in GITIGNORE_LINES if l not in have]
            with open(path, "a", encoding="utf-8", newline="\n") as f:
                f.write("\n# pai init: secrets stay out of Git\n" + "\n".join(missing) + "\n")
        done.append(path)
    return done


NO_ROUND_YET = "<ROUND>"  # PFX-004: the manual explains it; nothing has to be re-rendered after pai round new


def coordinator_text(project=None, vault=None):
    """The mastermind manual init installs and doctor compares with: rendered for this project by the man lane's
    `promptlib.render_coordinator` when this pai has it (F12), else the packaged COORDINATOR.md as it is (which is
    also what mastermind_local.status() compares with by default). Same inputs, same text: init and doctor agree."""
    from pai import promptlib
    render = getattr(promptlib, "render_coordinator", None)
    if render and project and vault:
        try:
            return render({"PROJECT": project, "RUN_ID": NO_ROUND_YET, "VAULT": vault})
        except Exception as e:  # promptlib.PromptError: fall back to the packaged text, said by the caller's output
            if type(e).__name__ != "PromptError":
                raise
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompts", "COORDINATOR.md"), encoding="utf-8") as f:
        return f.read()


def manual(repo, write=False, project=None, vault=None):
    """{"state": preview action | written | skipped | refused, "detail"} of the agents lane's installer."""
    try:
        from pai import mastermind_local
    except ImportError:
        return {"state": "skipped", "action": None,
                "detail": "this pai has no pai/mastermind_local.py (agents lane); the manual is not installed"}
    try:
        res = mastermind_local.install(repo, coordinator_text(project, vault), write=write)
    except Exception as e:  # mastermind_local.MastermindError: its message names the fix
        if type(e).__name__ != "MastermindError":
            raise
        return {"state": "refused", "action": None, "detail": str(e)}
    return {"state": "written" if write else "preview", "action": res.get("action"), "detail": res.get("path", "")}


# ---------------------------------------------------------------- the project's test entry point (PFX-005)

NPM_PLACEHOLDER = "no test specified"  # the script `npm init` writes: not a test


def detect_tests(repo):
    """[(command, where it was found)] of the project's test entry points, best first. Reads a few files at the
    repository root; runs nothing. A Makefile target wins (verify before test): it is what the project itself calls
    its check; then PAI's own tools/verify.py, package.json, go.mod and Python's usual layouts."""
    def read(name):
        try:
            with open(os.path.join(repo, name), encoding="utf-8", errors="replace") as f:
                return f.read(1 << 20)
        except OSError:
            return None
    found = []
    make = next((t for t in (read(n) for n in ("GNUmakefile", "makefile", "Makefile")) if t is not None), None)
    if make is not None:
        for target in ("verify", "test"):
            if re.search(r"^%s[ \t]*:(?![=:])" % target, make, re.M):
                found.append(("make %s" % target, "Makefile target %s" % target))
    if os.path.isfile(os.path.join(repo, "tools", "verify.py")):
        found.append(("python3 -B tools/verify.py", "tools/verify.py"))
    try:
        script = (json.loads(read("package.json") or "{}").get("scripts") or {}).get("test")
    except (ValueError, AttributeError):
        script = None
    if isinstance(script, str) and script.strip() and NPM_PLACEHOLDER not in script:
        found.append(("npm test", "package.json scripts.test"))
    if os.path.isfile(os.path.join(repo, "go.mod")):
        found.append(("go test ./...", "go.mod"))
    pytest_cfg = next((n for n, marker in (("pytest.ini", ""), ("conftest.py", ""), ("pyproject.toml", "[tool.pytest"),
                                           ("tox.ini", "[pytest]"), ("setup.cfg", "[tool:pytest]"))
                       if (read(n) is not None and marker in read(n))), None)
    if pytest_cfg:
        found.append(("python3 -B -m pytest", pytest_cfg))
    else:
        tests = os.path.join(repo, "tests")
        if os.path.isdir(tests) and any(n.startswith("test") and n.endswith(".py") for n in os.listdir(tests)):
            found.append(("python3 -B -m unittest discover -s tests", "tests/test*.py"))
    return found


def _check_of(path):
    """The review.checks.test of an existing workbench project file, or None."""
    try:
        with open(path, "rb") as f:
            return ((tomllib.load(f).get("review") or {}).get("checks") or {}).get("test")
    except (OSError, ValueError, AttributeError):
        return None


# ---------------------------------------------------------------- the workbench project file

def _workbench():
    from pai import launch
    d = launch.workbench_dir()
    if not d:
        return None
    if d not in sys.path:
        sys.path.insert(0, d)
    import workbench
    return workbench


def workbench_argv(name, repo, base, agent, model, effort, checks, update=False):
    argv = ["init", "--repo", repo, "--no-input", "--jev", "skip"] + (["--name", name] if name else [])
    if base:
        argv += ["--base", base]
    if agent or not update:
        argv += ["--default-agent", agent or "none"]  # without a terminal the workbench needs it said
    if model:
        argv += ["--model", model]
    if effort:
        argv += ["--effort", effort]
    for c in checks or ():
        argv += ["--check", c]
    if update:
        argv.append("--update")
    return argv


def run_workbench_init(argv, wb_home):
    """The workbench's own `pai init`, in this process, with its own parser and writer: (exit code, its output)."""
    import contextlib
    import io
    wb = _workbench()
    if wb is None:
        return 2, "the pai workbench (swarm/) is not in this installation"
    old = os.environ.get("PAI_WORKBENCH_HOME")
    os.environ["PAI_WORKBENCH_HOME"] = wb_home
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            try:
                code = wb.cmd_init(wb.parser().parse_args(argv))
            except wb.Stop as e:
                print(str(e))
                code = getattr(e, "code", 1)
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else 2
    finally:
        if old is None:
            os.environ.pop("PAI_WORKBENCH_HOME", None)
        else:
            os.environ["PAI_WORKBENCH_HOME"] = old
    return code, buf.getvalue()


# ---------------------------------------------------------------- the API key (A2): its place only, never the value

JEV_PLACES_ORDER = ("none", "store", "file", "env")


def set_secret_place(core_path, place):
    """Record where the JEV key is kept: the `jev = ...` line of [secrets] (the table is added when missing)."""
    if place not in JEV_PLACES_ORDER:
        raise InitStop("--jev: one of %s" % ", ".join(JEV_PLACES_ORDER), 2)
    with open(core_path, encoding="utf-8") as f:
        lines = f.read().split("\n")
    line = 'jev = "%s"' % place
    head = next((i for i, l in enumerate(lines) if re.match(r"^\s*\[\s*secrets\s*\]", l)), None)
    if head is None:
        at = next((i for i, l in enumerate(lines) if re.match(r"^\s*\[", l)), len(lines))
        lines[at:at] = ["[secrets]", line, ""]
    else:
        end = next((i for i in range(head + 1, len(lines)) if re.match(r"^\s*\[", lines[i])), len(lines))
        idx = next((i for i in range(head + 1, end) if re.match(r"^\s*jev\s*=", lines[i])), None)
        if idx is None:
            lines.insert(head + 1, line)
        else:
            lines[idx] = line
    text = "\n".join(lines)
    errors = [p for p in config.check_core(text, core_path) if p.level == "error"]
    if errors:
        raise InitStop("not changed: " + "; ".join(str(p) for p in errors))
    _write_replace(core_path, text)


def store_key(place, key, jev_file):
    """Keep the key where the user chose; returns a sentence that never contains the key."""
    if place == "store":
        where = None
        if _workbench() is not None:
            import jev  # the workbench's module, on sys.path now
            where = jev.store_put(key)
        if not where:
            raise InitStop("no credential store here (secret-tool or the macOS Keychain); choose `file` or `env`")
        return "saved in your credential store (%s)" % where
    if place == "file":
        os.makedirs(os.path.dirname(jev_file), mode=0o700, exist_ok=True)
        tmp = "%s.%d.tmp" % (jev_file, os.getpid())
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write("# JEV key for pai (pai init --api). Load it with: set -a; . %s; set +a\nTYPESAFE_API_KEY=%s\n"
                    % (jev_file, key))
        os.replace(tmp, jev_file)
        return "saved in %s (mode 0600); load it in your shell with: set -a; . %s; set +a" % (jev_file, jev_file)
    return "not saved: export TYPESAFE_API_KEY yourself" if place == "env" else "not saved (JEV stays off)"


# ---------------------------------------------------------------- the flow

def _ask_factory(yes, out, inp):
    def ask(question, default, choices=None):
        if yes:
            return default
        while True:
            out("%s [%s]: " % (question, default), end="")
            try:
                ans = inp().strip()
            except EOFError:
                ans = ""
            ans = ans or default
            if choices is None or ans in choices:
                return ans
            out("  answer one of: %s" % ", ".join(choices))
    return ask


def _confirm(ask, question, default_yes=True):
    return ask(question + " (y/n)", "y" if default_yes else "n", ("y", "n", "yes", "no")) in ("y", "yes")


def _manual_for_new_repo():
    """The manual's preview for a repository init has not created yet: a new file, when this pai has the installer."""
    try:
        from pai import mastermind_local  # noqa: F401
    except ImportError:
        return {"state": "skipped", "action": None,
                "detail": "this pai has no pai/mastermind_local.py (agents lane); the manual is not installed"}
    return {"state": "preview", "action": "create", "detail": ""}


def _key_after_init(place, jev_file, yes, getkey=None):
    """Step 7's key itself, when the user chose a place pai keeps it in: a hidden prompt, never printed."""
    if getkey is None:
        if yes or not sys.stdin.isatty():
            return "no key entered yet: run `pai init --api` in a terminal"
        import getpass
        getkey = lambda: getpass.getpass("JEV API key (hidden; Enter to skip): ")  # noqa: E731
    key = (getkey() or "").strip()
    if not key:
        return "no key entered yet: run `pai init --api`"
    try:
        return store_key(place, key, jev_file)
    except InitStop as e:
        return "not saved: %s" % e


def run(a, out=print, inp=input, env=None, getkey=None):
    """`pai init` without a project argument: from any folder to a repository that can act as mastermind.
    Returns the exit code. Every question has a default; --yes takes them all."""
    env = os.environ if env is None else env
    yes = bool(getattr(a, "yes", False))
    if not yes and not sys.stdin.isatty() and inp is input:
        raise InitStop("not a terminal, so pai init cannot ask: add --yes to take every default (and flags such as "
                       "--name, --default-agent, --check to change one)", 2)
    ask = _ask_factory(yes, lambda s, end="\n": print(s, end=end, file=sys.stderr, flush=True), inp)
    start = os.path.abspath(getattr(a, "repo", None) or os.getcwd())
    new_repo, created_remote, remote_action = False, None, None
    log = []  # (path, action)

    # 1. repository: a clone happens now (the preview lists its files); a new repository after the preview
    state, root = repo_state(start)
    if state == "linked":
        raise InitStop("%s is a linked worktree. Run pai init in the main clone%s: the mastermind manual belongs only "
                       "there." % (start, (" (" + root + ")") if root else ""))
    if state not in ("none", "gitdir") and config.pointers_off(root or start, env):
        raise InitStop("%s is the repository of a running lane (%s is set): pai init would change the pai.* keys every "
                       "worktree of it shares. Run it outside the lane." % (root or start, config.NO_POINTERS_VAR))
    if state == "gitdir":
        raise InitStop("%s is inside a .git folder or a bare repository; run pai init in the working folder" % start, 2)
    clone = getattr(a, "clone", None)
    if state == "none":
        if clone:
            choice = "clone"
        elif getattr(a, "new", False):
            choice = "new"
        else:
            choice = ask("No Git repository here (%s). new here / clone URL / cancel" % start, "new", None)
            if choice.startswith("clone "):
                clone, choice = choice.split(None, 1)[1], "clone"
            elif choice not in ("new", "cancel"):
                raise InitStop("answer new, clone URL or cancel", 2)
        if choice == "cancel":
            out("Nothing was changed.")
            return 1
        if choice == "clone":
            dest = clone_dest(clone, start)
            if not yes and not _confirm(ask, "Clone %s into %s?" % (clone, dest)):
                out("Nothing was changed.")
                return 1
            root = clone_repo(clone, dest)
            out("cloned      %s -> %s   (undo: remove that folder)" % (clone, root))
            log.append((root, "clone"))
        else:
            new_repo, root = True, os.path.realpath(start)
    elif clone:
        raise InitStop("--clone: %s is already inside a Git repository (%s)" % (start, root), 2)
    repo = root

    # 3. project name (asked before the remote: the local remote is named after it)
    default_name = re.sub(r"[^a-z0-9-]+", "-", os.path.basename(repo).lower()).strip("-")[:32] or "project"
    name = getattr(a, "name", None) or ask("Project name", default_name)
    if not NAME_RE.match(name):
        raise InitStop("project name %r: 1-32 characters of a-z, 0-9 and -, starting with a letter or digit" % name, 2)
    p = paths(name, repo, env)

    # 2. remote: decided now, made after the preview
    url = None if new_repo else remote_url(repo)
    if url and getattr(a, "remote_url", None) and a.remote_url != url:
        out("note        origin is already %s; --remote-url was not used (pai init never rewrites origin)" % url)
    if not url:
        want = getattr(a, "remote_url", None)
        how = "url" if want else ask("No origin remote. local (a bare repository at %s) / url / none" % p["remote"],
                                      "local", ("local", "url", "none"))
        if how == "url" and not want:
            want = ask("Remote URL", "")
            if not want:
                raise InitStop("no URL given; nothing was changed", 2)
        if how == "local":
            if os.path.exists(p["remote"]):
                raise InitStop("%s already exists. Nothing was changed. Use it yourself (git remote add origin %s), or "
                               "choose another project name or remote" % (p["remote"], _shq(p["remote"])))
            remote_action, url = "local", p["remote"]
        elif how == "url":
            remote_action, url = "url", want
    if getattr(a, "base", None):
        base = a.base
    elif clone and not new_repo:
        base = default_base(repo)  # the clone's own default branch
    else:
        base = ask("Base branch", "main" if new_repo else default_base(repo))

    # 4-5. agent and checks
    agent = getattr(a, "default_agent", None)
    if agent is None:
        installed = [n for n in ("claude", "codex") if shutil.which(n)]
        agent = ask("Default agent (claude, codex, none)", installed[0] if len(installed) == 1 else "none",
                    ("claude", "codex", "none"))
    agent = None if agent == "none" else agent
    checks = list(getattr(a, "check", None) or [])
    found = [] if checks else detect_tests(repo)  # PFX-005: the project's own test entry point is the default
    if not checks:
        suggestion = "test=%s" % found[0][0] if found else "-"
        c = suggestion if yes else ask("Review check NAME=COMMAND (- for none)", suggestion)
        checks = [] if c.strip() in ("", "-") else [c]

    # 6. vault
    vault_arg = getattr(a, "vault", None)
    if vault_arg is None and not yes:
        ans = ask("Notes folder: own (pai's own folder %s) or the absolute path of your Obsidian vault" % p["vault"], "own")
        vault_arg = None if ans == "own" else ans
    managed = vault_arg is None
    vault = p["vault"] if managed else os.path.abspath(os.path.expanduser(vault_arg))
    if not managed and not os.path.isdir(vault):
        raise InitStop("vault %s %s" % (vault, "is a file, not a folder" if os.path.exists(vault) else "does not exist"), 2)
    inbox = os.path.join(vault, INBOX_DIR)
    if os.path.lexists(inbox) and not os.path.isdir(inbox):
        raise InitStop("%s exists and is not a folder; pai keeps handoffs and rounds in a folder of that name. Rename "
                       "it, then run pai init again. Nothing was changed." % inbox)

    # 7. key place
    jev = getattr(a, "jev", None) or ("none" if yes else ask("Where to keep the JEV key (optional): none, store, file, env",
                                                             "none", JEV_PLACES_ORDER))

    # 8. manual
    want_manual = not getattr(a, "no_manual", False)

    # 9. preview
    pointers = {"pai.config": p["core"], "pai.roundconfig": p["round"], "pai.workbenchhome": p["workbench_home"]}
    vault_files = MANAGED_VAULT_DIRS if managed else OWNER_VAULT_DIRS
    man = None
    if want_manual:
        man = manual(repo, project=name, vault=vault) if not new_repo else _manual_for_new_repo()
    items = plan_files(name, repo, {"core": p["core"], "round": p["round"], "workbench": p["workbench"]}, vault, managed,
                       vault_files, manual=bool(man and man["state"] == "preview"),
                       manual_action=man and man.get("action"), git_pointers=pointers)
    first = []
    if new_repo:
        first.append(PlanItem("repository", repo, ".git/", "new", "git init -b %s (undo: rm -rf .git)" % base))
    if remote_action:
        first.append(PlanItem("repository", repo, "origin", "new", "local bare repository %s" % url
                              if remote_action == "local" else "%s (pai never pushes to it)" % url))
    items = first + items
    test_cmd = next((c.split("=", 1)[1] for c in checks if c.split("=", 1)[0].strip() == "test" and "=" in c), None)
    check_line = None
    if test_cmd:
        origin = next((" (found: %s)" % where for cmd, where in found if cmd == test_cmd), "")
        check_line = "review.checks.test = %s%s" % (test_cmd, origin)
        for it in items:
            if it.group == "configuration" and it.note.startswith("workbench project") and it.state == "new":
                it.note += "; " + check_line
    out("\n" + format_plan(items, managed), end="")
    if not test_cmd:
        out("  review.checks.test: no test entry point found or given; `pai round integrate --test` needs one:\n"
            "    pai init --update --check 'test=COMMAND'")
    elif len(found) > 1:
        out("  other test entry points seen: %s" % ", ".join(c for c, _ in found if c != test_cmd))
    if man and man["state"] != "preview":
        out("  %-8s %-28s %s" % ("skipped", "CLAUDE.local.md", man["detail"]))
    if not yes and not _confirm(ask, "Write these?"):
        out("Nothing was written.")
        return 1
    if needs_vault_confirmation(items, managed) and not yes and not _confirm(
            ask, "Write %d item(s) into your vault under %s (%s)?" % (
                sum(1 for i in items if i.group == "vault" and i.state != "exists"), vault,
                ", ".join(i.rel for i in items if i.group == "vault" and i.state != "exists")), False):
        out("Nothing was written.")
        return 1

    # 10. write
    problems = []
    if new_repo:
        create_repo(repo, base)
        out("created     Git repository %s   (undo: rm -rf %s)" % (repo, _shq(os.path.join(repo, ".git"))))
        log.append((repo, "repository"))
    if remote_action == "local":
        created_remote = make_local_remote(repo, url, base)
        out("created     local remote %s as origin   (undo: git remote remove origin; rm -rf %s)" % (url, _shq(url)))
        log.append((url, "remote"))
        url = local_origin(url)  # what origin is, and what round.toml records as origin_url
    elif remote_action == "url":
        add_remote(repo, url)
        out("added       origin %s (not pushed; when ready: git push -u origin %s)" % (url, base))
    gh = github_slug(url) if url else None
    for rel in vault_files:
        d = os.path.join(vault, rel.rstrip("/"))
        if not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
            log.append((d, "vault folder"))
    core = core_project(p["core"], name, repo, vault, header=core_header(p, jev), write=True)
    if core["state"] == "problem":
        problems.append("core configuration %s: %s" % (p["core"], core["problem"]))
    elif core["state"] != "ok":
        log.append((p["core"], core["state"]))
    rnd = round_project(p["round"], name, vault=vault, search=os.path.dirname(repo), base_branch=base,
                        trusted_root=p["trusted_root"], work_root=p["work_root"], github=gh,
                        origin_url=None if gh else url, core_config=p["core"], workbench_project=p["workbench"],
                        write=True)
    if rnd["state"] == "problem":
        problems.append("round configuration %s: %s" % (p["round"], rnd["problem"]))
    elif rnd["state"] != "ok":
        log.append((p["round"], rnd["state"]))
    if url:
        code, text = run_workbench_init(workbench_argv(name, repo, base, agent, getattr(a, "model", None),
                                                       getattr(a, "effort", None), checks), p["workbench_home"])
        if code == 0:
            log.append((p["workbench"], "create"))
        elif "already configured" in text:
            out("exists      %s (left alone; pai init --update changes it)" % p["workbench"])
            want = test_cmd or (found[0][0] if found else None)
            if want and not _check_of(p["workbench"]):
                out("suggested   it has no test check; set it:  pai init --update --check %s" % _shq("test=" + want))
        else:
            problems.append("workbench project file: " + text.strip().splitlines()[-1] if text.strip() else
                            "workbench project file: exit %s" % code)
    else:
        out("skipped     workbench project file: no origin remote yet (pai run needs one; add it, then pai init again)")
        if check_line:
            out("            so %s is not saved yet either" % check_line)
    have = config.git_pointers(repo)
    for key, value in pointers.items():
        if have.get(key) == value:
            continue
        if git(repo, "config", "--local", key, value).returncode == 0:
            log.append((os.path.join(repo, ".git", "config"), key))
    if managed:
        try:
            from pai import promptlib
            promptlib.install(promptlib.PACKAGED, os.path.join(vault, "PAI", "prompts"), write=True, out=lambda s: None)
            promptlib.install_templates(promptlib.TEMPLATES, os.path.join(vault, "PAI", "templates"), write=True,
                                        out=lambda s: None)
        except Exception as e:  # the library is a convenience; the configuration is init's job
            problems.append("prompt library: %s" % e)
    test_cmd = test_cmd or next((c.split("=", 1)[1] for c in checks if "=" in c), None)
    values = {"PROJECT": name, "TEST_COMMAND": ("`%s`" % test_cmd) if test_cmd else
              "(none yet: add one with `pai init --update --check 'test=COMMAND'`)"}
    for path in write_repo_files(repo, values, items):
        log.append((path, "repository file"))
    if man and man["state"] == "preview":
        res = manual(repo, write=True, project=name, vault=vault)
        if res["state"] == "written":
            log.append((os.path.join(repo, "CLAUDE.local.md"), "manual " + str(res.get("action"))))
        else:
            problems.append("mastermind manual: " + res["detail"])
    if new_repo and not has_commit(repo):
        files = [f for f in REPO_FILES if os.path.exists(os.path.join(repo, f))]
        if yes or _confirm(ask, "Make the first commit with %s%s?" % (", ".join(files), " and push it to the local remote"
                                                                        if created_remote else "")):
            why = first_commit(repo, files, base, push=bool(created_remote))
            if why:
                problems.append(why)
            else:
                out("committed   %s%s" % (", ".join(files), " and pushed to the local remote" if created_remote else ""))
    elif not new_repo:
        new_files = [it.rel for it in items if it.group == "repository" and it.rel in REPO_FILES and it.state != "exists"]
        if new_files:
            out("commit them when you are ready (pai never commits in an existing repository):\n"
                "  git add %s && git commit -m 'pai init'" % " ".join(new_files))
    if jev in ("store", "file") and core["state"] != "problem":
        jev_note = _key_after_init(jev, p["jev_file"], yes, getkey)
    else:
        jev_note = None
    record(p["record"], name, log)

    # 11. report
    out("")
    for label, path in (("core", p["core"]), ("round", p["round"]), ("workbench", p["workbench"])):
        out("config      %-9s %s" % (label, path))
    out("Edit any of them with nano; `pai doctor %s` checks every field (docs/CONFIG.md)." % name)
    out("JEV key: %s%s (change it with `pai init --api`)." % (jev, "; " + jev_note if jev_note else ""))
    for pr in problems:
        out("PROBLEM     " + pr)
    if problems:
        out("Fix each PROBLEM, then run pai init again: written parts are kept and left alone.")
        return 1
    out("Next: pai doctor %s; then open Claude Code here (`claude`) and say what you want in one sentence." % name)
    return 0


def _shq(path):
    return "'" + path.replace("'", "'\\''") + "'" if re.search(r"[^A-Za-z0-9_./-]", path) else path


def record(path, name, log):
    """$PAI_HOME/init/NAME.json: what this init created, with sha256 of the files (for pai init --undo)."""
    entries = []
    for p_, action in log:
        sha = None
        if os.path.isfile(p_):
            with open(p_, "rb") as f:
                sha = hashlib.sha256(f.read()).hexdigest()
        entries.append({"path": p_, "action": action, "sha256": sha})
    old = []
    try:
        with open(path, encoding="utf-8") as f:
            old = json.load(f).get("entries", [])
    except (OSError, ValueError):
        pass
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    data = {"format": "pai-init-record/1", "project": name,
            "at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "entries": old + entries}
    _write_replace(path, json.dumps(data, indent=1) + "\n")


def where(name=None, cwd=None, env=None, out=print):
    """`pai init --where`: the three configuration files and what chose each."""
    env = os.environ if env is None else env
    found = config.discover_env(cwd, env)
    core = (env["PAI_CONFIG"], "$PAI_CONFIG") if env.get("PAI_CONFIG") else found.get(
        "PAI_CONFIG", (config.DEFAULT_CONFIG, "built-in default"))
    rows = (("core", core), ("round", config.round_config_path(cwd, env)),
            ("workbench", (lambda h: (os.path.join(h[0], "projects"), h[1]))(config.workbench_home(cwd, env))))
    for label, (path, src) in rows:
        out("%-10s %s   (%s%s)" % (label, path, src, "" if os.path.exists(path) else "; does not exist yet"))
    if config.pointers_off(cwd, env):
        out("note       the pai.* keys of this repository are not followed here (%s is set, as for a headless lane)"
            % config.NO_POINTERS_VAR)
    return 0


def api(a, out=print, env=None, getkey=None):
    """`pai init --api`: change where the JEV key is kept, and the key itself; never prints it."""
    env = os.environ if env is None else env
    core = config.config_path(getattr(a, "config", None))
    if not os.path.isfile(core):
        raise InitStop("no core configuration at %s: run pai init first" % core)
    place = getattr(a, "jev", None)
    tty = sys.stdin.isatty()
    if place is None:
        if not tty:
            raise InitStop("not a terminal: give the place with --jev none|store|file|env", 2)
        place = _ask_factory(False, lambda s, end="\n": print(s, end=end, file=sys.stderr, flush=True), input)(
            "Where to keep the JEV key: none, store, file, env", "store", JEV_PLACES_ORDER)
    key = ""
    if place in ("store", "file"):
        if getkey is None:
            if not tty:
                raise InitStop("not a terminal: the key is read only from a hidden prompt, never from a flag", 2)
            import getpass
            getkey = lambda: getpass.getpass("JEV API key (hidden; Enter keeps the current one): ")  # noqa: E731
        key = (getkey() or "").strip()
    jev_file = paths("x", os.getcwd(), env)["jev_file"]  # the configuration folder, never beside a checkout's file
    if key:
        out("JEV key: " + store_key(place, key, jev_file))
    elif place == "none" and os.path.exists(jev_file):
        os.remove(jev_file)
        out("JEV key: removed %s" % jev_file)
    set_secret_place(core, place)
    out("recorded    [secrets] jev = \"%s\" in %s (the key itself is never written there)" % (place, core))
    return 0


def edit(a, out=print):
    """`pai init --edit`: the core configuration's path and the command that opens it (pai's core starts no
    programs, so it does not open the editor itself)."""
    core = config.config_path(getattr(a, "config", None))
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "nano"
    out(core)
    out("open it with:  %s %s" % (editor, _shq(core)))
    out("then check it: pai doctor")
    return 0
