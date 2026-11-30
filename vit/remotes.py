"""Working with Git remotes on any host: GitHub, Gitea, a server on the LAN.

Vit talks to a remote only through the `git` binary, so any Git server works.
This module is the part that used to assume GitHub:

  - pushing to several remotes in one go (a local server and an online one),
    where one being unreachable doesn't stop the other
  - reading a failure and saying what to do about it on *that* host
  - never hanging on a sign-in prompt when nobody is at a terminal
  - never printing a password or token that sits in a remote's address
"""

import ipaddress
import os
import re
import subprocess
import sys
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from .core import git_current_branch, git_remote_list

# How long one remote gets before it counts as unreachable
PUSH_TIMEOUT = 120
PULL_TIMEOUT = 120
CHECK_TIMEOUT = 20

# The sign-in part of an http(s) address: everything up to the last "@"
# before the path starts
_SIGN_IN = re.compile(r"(?i)\b(https?://)[^/\s'\"@]*(?:@[^/\s'\"@]*)*@")


def parse_url(url: str) -> Tuple[str, str]:
    """Return (kind, host) for a remote URL. kind: https, http, ssh, file."""
    url = (url or "").strip()
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme in ("http", "https", "ssh", "git"):
            return ("ssh" if scheme == "git" else scheme), (parts.hostname or "")
        return "file", ""
    # scp-like: git@host:user/repo.git (but not a Windows path like C:\repo)
    m = re.match(r"^(?:[^@/\\]+@)?([^:/\\]{2,}):(?!\\)", url)
    if m:
        return "ssh", m.group(1)
    return "file", ""


def scrub(text: str) -> str:
    """The text with the sign-in part of every http(s) address replaced by ***.

    The whole of it goes, not only the password: a token is often put where
    the user name belongs (https://TOKEN@host/..., or
    https://TOKEN:x-oauth-basic@host/...), and nothing tells the two apart.
    SSH addresses (git@host:...) carry no secret and are left alone.
    """
    return _SIGN_IN.sub(lambda m: f"{m.group(1)}***@", text or "")


def display_url(url: str) -> str:
    """The URL with any user name, password or token removed, safe to print."""
    return scrub(url)


def is_local_host(host: str) -> bool:
    """True for this machine or a private network: localhost, 192.168.x, name.local."""
    host = (host or "").lower().strip("[]")
    if not host:
        return True  # a path on disk
    if host == "localhost" or host.endswith((".local", ".lan", ".home", ".internal")):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return "." not in host  # a bare machine name


def suggest_name(url: str, taken: List[str]) -> str:
    """A remote name for a URL: origin first, then local or online."""
    if "origin" not in taken:
        return "origin"
    kind, host = parse_url(url)
    base = "local" if (kind == "file" or is_local_host(host)) else "online"
    name, n = base, 2
    while name in taken:
        name, n = f"{base}{n}", n + 1
    return name


_ERROR_KINDS = [
    ("tls", ["ssl certificate problem", "certificate verify failed",
             "self signed certificate", "self-signed certificate",
             "unable to get local issuer", "server certificate verification failed"]),
    ("rejected", ["non-fast-forward", "fetch first", "[rejected]",
                  "updates were rejected"]),
    ("auth", ["invalid username or token", "invalid username or password",
              "password authentication is not supported", "authentication failed",
              "could not read username", "could not read password",
              "terminal prompts disabled", "permission denied", "access denied",
              "remote: forbidden", "unauthorized", "returned error: 401",
              "returned error: 403"]),
    ("not_found", ["repository not found", "returned error: 404",
                   "does not appear to be a git repository", "not found"]),
    ("unreachable", ["could not resolve host", "failed to connect",
                     "connection refused", "connection timed out", "timed out",
                     "network is unreachable", "couldn't connect",
                     "no route to host", "could not read from remote repository"]),
]


def classify_error(error: str) -> str:
    """auth, tls, unreachable, not_found, rejected or other."""
    lower = (error or "").lower()
    for kind, markers in _ERROR_KINDS:
        if any(m in lower for m in markers):
            return kind
    return "other"


def _credential_helper_hint() -> str:
    if sys.platform == "darwin":
        return "git config --global credential.helper osxkeychain"
    if sys.platform.startswith("win"):
        return "git config --global credential.helper manager"
    return "git config --global credential.helper store   (saves it unencrypted in ~/.git-credentials)"


def advice(url: str, remote: str, kind: str, interactive: bool = True,
           action: str = "push") -> List[str]:
    """What to do about a failed push, pull or check, for this host."""
    proto, host = parse_url(url)
    where = host or display_url(url)
    github = host.lower() in ("github.com", "www.github.com")

    if kind == "auth":
        if proto == "ssh":
            lines = [f"{where} refused your SSH key.",
                     "Add your public key (cat ~/.ssh/id_ed25519.pub) to your account there:"]
            lines.append("  GitHub: https://github.com/settings/ssh/new" if github else
                         "  Gitea: Settings > SSH / GPG Keys > Add Key")
            if not github:
                lines.append("If the server's SSH port isn't 22, use the long form: "
                             "ssh://git@host:2222/user/repo.git")
            return lines
        if github:
            return ["GitHub doesn't accept account passwords over HTTPS.",
                    "Use a personal access token as the password, or switch to SSH:",
                    "  1. ssh-keygen -t ed25519",
                    "  2. Add ~/.ssh/id_ed25519.pub at https://github.com/settings/ssh/new",
                    f"  3. git remote set-url {remote} git@github.com:user/repo.git"]
        lines = [f"{where} didn't accept the sign-in.",
                 "Over HTTPS, sign in with your username and an access token as the password.",
                 "  Gitea: Settings > Applications > Generate New Token, with repository read and write.",
                 "To have it remembered so later pushes don't ask:",
                 f"  {_credential_helper_hint()}"]
        if not interactive:
            lines.append("This ran without a terminal, so git couldn't ask you. Run "
                         f"'vit {action} --remote {remote}' once in a terminal to sign in.")
        return lines

    if kind == "tls":
        return [f"{where}'s certificate isn't trusted on this computer (self-signed?).",
                "Point git at the server's certificate instead of turning the check off:",
                f"  git config --global http.https://{host}/.sslCAInfo /path/to/server-cert.pem"]

    if kind == "unreachable":
        lines = [f"Couldn't reach {where}."]
        if proto == "file" or is_local_host(host):
            lines.append("Is the server running, and is this computer on the same network? "
                         "A Gitea on this machine is usually http://localhost:3000.")
        else:
            lines.append("Check the internet connection and the address.")
        return lines

    if kind == "not_found":
        return [f"{where} has no repository at that address, or this account can't see it.",
                "Create an empty repository there first (no README, no licence), "
                "and check the URL with 'vit remote list'."]

    if kind == "rejected":
        return [f"{where} has changes this folder doesn't.",
                f"Run 'vit pull --remote {remote}' first, then push again."]

    return []


def _env(interactive: bool) -> Optional[Dict[str, str]]:
    """Environment for git. Without a terminal, make git fail instead of waiting."""
    if interactive:
        return None
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "Never"
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")
    return env


def is_interactive() -> bool:
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


def _git_both(args: List[str], project_dir: str, interactive: bool,
              timeout: int) -> Tuple[bool, str, str]:
    """Run git. Returns (ok, stdout, stderr)."""
    try:
        result = subprocess.run(
            ["git"] + args, cwd=project_dir, capture_output=True, text=True,
            env=_env(interactive), timeout=timeout,
            stdin=None if interactive else subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return False, "", f"timed out after {timeout} seconds"
    return result.returncode == 0, result.stdout.strip(), result.stderr.strip()


def _git(args: List[str], project_dir: str, interactive: bool,
         timeout: int) -> Tuple[bool, str]:
    ok, out, err = _git_both(args, project_dir, interactive, timeout)
    return ok, (err or out)


def _result(name: str, url: str, ok: bool, output: str, interactive: bool,
            action: str = "push") -> dict:
    kind = None if ok else classify_error(output)
    return {
        "remote": name,
        "url": display_url(url),
        "ok": ok,
        "detail": scrub(output),
        "kind": kind,
        "advice": [] if ok else advice(url, name, kind, interactive, action),
    }


def result_lines(result: dict, done: str = "Pushed to", full: bool = False) -> List[str]:
    """One remote's outcome as lines of text, with what to do if it failed.

    A failure shows the last line git printed; `full` shows all of them,
    for a pull, where the reason (a conflict, local changes in the way) can
    be anywhere in the output.
    """
    if result["ok"]:
        return [f"{done} {result['remote']}  ({result['url']})".lstrip()]
    lines = [f"Failed: {result['remote']}  ({result['url']})"]
    detail = [l for l in (result["detail"] or "").strip().splitlines() if l.strip()]
    lines.extend(f"  {line}" for line in (detail if full else detail[-1:]))
    lines.extend(f"  {line}" for line in result["advice"])
    return lines


def _select(project_dir: str, only: Optional[str]) -> List[dict]:
    remotes = git_remote_list(project_dir)
    if only:
        remotes = [r for r in remotes if r["name"] == only]
    return remotes


def push_all(project_dir: str, only: Optional[str] = None,
             branch: Optional[str] = None,
             interactive: Optional[bool] = None,
             timeout: int = PUSH_TIMEOUT) -> List[dict]:
    """Push the branch to every remote (or just `only`), one after another.

    Each remote gets its own result, so a local server that is switched off
    doesn't stop the push to the online one. Returns a list of
    {remote, url, ok, detail, kind, advice}; empty if there are no remotes.
    """
    if interactive is None:
        interactive = is_interactive()
    branch = branch or git_current_branch(project_dir)
    results = []
    for r in _select(project_dir, only):
        ok, output = _git(["push", r["name"], branch], project_dir, interactive, timeout)
        results.append(_result(r["name"], r["url"], ok, output, interactive))
    return results


def check_all(project_dir: str, only: Optional[str] = None,
              timeout: int = CHECK_TIMEOUT) -> List[dict]:
    """Ask each remote whether it answers and accepts the sign-in. Changes nothing."""
    results = []
    for r in _select(project_dir, only):
        ok, output = _git(["ls-remote", "--heads", r["name"]], project_dir, False, timeout)
        results.append(_result(r["name"], r["url"], ok, "" if ok else output, False))
    return results


def pull(project_dir: str, remote: Optional[str] = None,
         branch: Optional[str] = None, interactive: Optional[bool] = None,
         timeout: int = PULL_TIMEOUT) -> Optional[dict]:
    """Pull the branch from one remote, never waiting on a prompt nobody can answer.

    `remote` defaults to the one `default_pull_remote` picks. Returns the same
    {remote, url, ok, detail, kind, advice} as a push, or None when there is
    no remote to pull from (none added, several and the branch follows none,
    or no remote of that name). `detail` is what came in when it worked, and
    everything git said when it didn't.
    """
    if interactive is None:
        interactive = is_interactive()
    remote = remote or default_pull_remote(project_dir)
    url = next((r["url"] for r in git_remote_list(project_dir) if r["name"] == remote), None)
    if not remote or url is None:
        return None
    # Name the branch: a plain "git pull <remote>" refuses unless that remote
    # is the one the branch tracks, which a second remote never is.
    branch = branch or git_current_branch(project_dir)
    # --no-edit: a merge commit takes git's own message instead of opening an editor
    ok, out, err = _git_both(["pull", "--no-edit", remote, branch],
                             project_dir, interactive, timeout)
    if ok:
        output = out or err          # the summary of what changed
    else:
        # Fetch chatter first, so the reason (a conflict, an error) ends the text
        parts = (err, out) if "CONFLICT" in out else (out, err)
        output = "\n".join(part for part in parts if part)
    return _result(remote, url, ok, output, interactive, action="pull")


def _no_remote_text(project_dir: str, action: str) -> str:
    return ("No remote configured.\n\nFrom a terminal, run:\n"
            f"  cd {project_dir}\n"
            "  vit remote add origin <your-repo-url>\n"
            f"  vit {action}")


def push_summary(project_dir: str, branch: Optional[str] = None) -> Tuple[bool, str]:
    """`vit push` for a place with no terminal: a Resolve menu script or panel.

    Pushes to every remote without ever prompting and returns (all pushed,
    text): one line per remote, with the reason and what to do under each
    one that failed. The text is ready for a dialog or a log.
    """
    results = push_all(project_dir, branch=branch, interactive=False)
    if not results:
        return False, _no_remote_text(project_dir, "push")
    lines = [line for r in results for line in result_lines(r, "Pushed to")]
    return all(r["ok"] for r in results), "\n".join(lines)


def pull_summary(project_dir: str, branch: Optional[str] = None) -> Tuple[bool, str]:
    """`vit pull` for a place with no terminal. Returns (pulled, text)."""
    result = pull(project_dir, branch=branch, interactive=False)
    if result is None:
        names = [r["name"] for r in git_remote_list(project_dir)]
        if not names:
            return False, _no_remote_text(project_dir, "pull")
        return False, ("This branch doesn't follow a remote, and there are several "
                       f"({', '.join(names)}).\n\nFrom a terminal, run:\n"
                       f"  cd {project_dir}\n"
                       "  vit pull --remote <name>")
    return result["ok"], "\n".join(result_lines(result, "Pulled from", full=True))


def default_pull_remote(project_dir: str) -> Optional[str]:
    """The remote to pull from when none is named.

    The one the current branch tracks, else origin, else the only remote.
    """
    names = [r["name"] for r in git_remote_list(project_dir)]
    if not names:
        return None
    try:
        branch = git_current_branch(project_dir)
        ok, tracked = _git(["config", "--get", f"branch.{branch}.remote"],
                           project_dir, False, 10)
        if ok and tracked in names:
            return tracked
    except Exception:
        pass
    if "origin" in names:
        return "origin"
    return names[0] if len(names) == 1 else None
