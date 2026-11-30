"""Tests for vit/remotes.py: any Git host, several remotes, clear failures."""

import os
import subprocess
import sys

import pytest

from vit import remotes
from vit.core import git_remote_add
from vit.snapshot import ensure_project


def _git(cwd, *args):
    return subprocess.run(["git"] + list(args), cwd=cwd, capture_output=True, text=True)


def _vit(cwd, *args):
    env = dict(os.environ, PYTHONPATH=os.path.join(os.path.dirname(__file__), ".."))
    return subprocess.run([sys.executable, "-m", "vit"] + list(args), cwd=cwd,
                          capture_output=True, text=True, env=env,
                          stdin=subprocess.DEVNULL)


@pytest.fixture
def project(tmp_path):
    d = str(tmp_path / "record")
    ensure_project(d)
    return d


def _bare(tmp_path, name):
    path = str(tmp_path / f"{name}.git")
    subprocess.run(["git", "init", "--bare", "-q", path], check=True)
    return path


def _heads(bare):
    return _git(bare, "for-each-ref", "--format=%(refname:short)", "refs/heads").stdout.split()


# --- URLs ---------------------------------------------------------------

@pytest.mark.parametrize("url,expected", [
    ("https://gitea.example.com/me/film.git", ("https", "gitea.example.com")),
    ("http://localhost:3000/me/film.git", ("http", "localhost")),
    ("http://192.168.1.20:3000/me/film.git", ("http", "192.168.1.20")),
    ("git@github.com:me/film.git", ("ssh", "github.com")),
    ("ssh://git@nas.local:2222/me/film.git", ("ssh", "nas.local")),
    ("/srv/git/film.git", ("file", "")),
    ("C:\\repos\\film.git", ("file", "")),
])
def test_parse_url(url, expected):
    assert remotes.parse_url(url) == expected


def test_display_url_hides_a_token():
    shown = remotes.display_url("https://me:s3cr3t-token@gitea.example.com:8443/me/film.git")
    assert "s3cr3t" not in shown
    assert shown == "https://***@gitea.example.com:8443/me/film.git"
    assert remotes.display_url("https://gitea.example.com/me/film.git") == \
        "https://gitea.example.com/me/film.git"


@pytest.mark.parametrize("url", [
    "https://ghp_S3CR3T@github.com/me/film.git",                 # token as the user name
    "https://ghp_S3CR3T:x-oauth-basic@github.com/me/film.git",   # token, then a filler password
    "http://oauth2:S3CR3T@192.168.1.20:3000/me/film.git",
    "https://me:S3CR3T@with@sign@gitea.example.com/me/film.git",
])
def test_display_url_hides_a_token_wherever_it_sits(url):
    shown = remotes.display_url(url)
    assert "S3CR3T" not in shown and "sign" not in shown
    assert "://***@" in shown and shown.endswith("/me/film.git")


def test_addresses_without_a_secret_are_left_alone():
    for url in ("git@github.com:me/film.git", "ssh://git@nas.local:2222/me/film.git",
                "/srv/git/film.git", r"C:\repos\film.git", "http://localhost:3000/me/film.git"):
        assert remotes.display_url(url) == url


def test_scrub_cleans_addresses_inside_a_message():
    message = ("git remote add origin https://me:S3CR3T@gitea.example.com/me/film.git failed: "
               "error: remote origin already exists. See 'https://tok@host/x.git' and me@example.com")
    cleaned = remotes.scrub(message)
    assert "S3CR3T" not in cleaned and "tok@" not in cleaned
    assert "https://***@gitea.example.com/me/film.git failed" in cleaned
    assert cleaned.endswith("and me@example.com")
    assert remotes.scrub("") == "" and remotes.scrub(None) == ""


@pytest.mark.parametrize("host,local", [
    ("localhost", True), ("127.0.0.1", True), ("192.168.1.20", True),
    ("10.0.0.5", True), ("nas.local", True), ("studio-nas", True), ("", True),
    ("gitea.example.com", False), ("github.com", False), ("8.8.8.8", False),
])
def test_is_local_host(host, local):
    assert remotes.is_local_host(host) is local


def test_suggested_names():
    assert remotes.suggest_name("http://localhost:3000/me/film.git", []) == "origin"
    assert remotes.suggest_name("https://gitea.example.com/me/film.git", ["origin"]) == "online"
    assert remotes.suggest_name("http://192.168.1.20:3000/me/film.git", ["origin"]) == "local"
    assert remotes.suggest_name("https://b.example.com/x.git", ["origin", "online"]) == "online2"


# --- reading failures ---------------------------------------------------

@pytest.mark.parametrize("message,kind", [
    ("fatal: Authentication failed for 'https://gitea.example.com/me/film.git/'", "auth"),
    ("fatal: could not read Username for 'https://x': terminal prompts disabled", "auth"),
    ("git@nas.local: Permission denied (publickey).", "auth"),
    ("The requested URL returned error: 403", "auth"),
    ("SSL certificate problem: self-signed certificate", "tls"),
    ("fatal: unable to access 'http://localhost:3000/': Failed to connect to localhost port 3000", "unreachable"),
    ("fatal: unable to access: Could not resolve host: gitea.example.com", "unreachable"),
    ("timed out after 120 seconds", "unreachable"),
    ("remote: Repository not found.", "not_found"),
    ("fatal: '/nowhere.git' does not appear to be a git repository", "not_found"),
    (" ! [rejected]        main -> main (fetch first)", "rejected"),
    ("something else entirely", "other"),
])
def test_classify_error(message, kind):
    assert remotes.classify_error(message) == kind


def test_advice_fits_the_host():
    gitea = "\n".join(remotes.advice("https://gitea.example.com/me/film.git", "online", "auth"))
    assert "access token" in gitea and "Gitea" in gitea
    assert "github.com" not in gitea

    github = "\n".join(remotes.advice("https://github.com/me/film.git", "origin", "auth"))
    assert "github.com/settings/ssh" in github

    ssh = "\n".join(remotes.advice("ssh://git@nas.local:2222/me/film.git", "local", "auth"))
    assert "SSH" in ssh and "2222" in ssh

    tls = "\n".join(remotes.advice("https://nas.local/me/film.git", "local", "tls"))
    assert "http.https://nas.local/.sslCAInfo" in tls
    assert "sslVerify" not in tls

    down = "\n".join(remotes.advice("http://localhost:3000/me/film.git", "local", "unreachable"))
    assert "Is the server running" in down


def test_advice_says_when_nobody_could_be_asked():
    lines = remotes.advice("https://gitea.example.com/x.git", "online", "auth", interactive=False)
    assert any("without a terminal" in l and "vit push --remote online" in l for l in lines)


def test_no_terminal_means_git_never_prompts():
    env = remotes._env(interactive=False)
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert "BatchMode=yes" in env["GIT_SSH_COMMAND"]
    assert remotes._env(interactive=True) is None


# --- pushing to several remotes -----------------------------------------

def test_push_goes_to_every_remote(project, tmp_path):
    local, online = _bare(tmp_path, "local"), _bare(tmp_path, "online")
    git_remote_add(project, "local", local)
    git_remote_add(project, "online", online)

    results = remotes.push_all(project, interactive=False)
    assert [(r["remote"], r["ok"]) for r in results] == [("local", True), ("online", True)]
    assert _heads(local) == _heads(online) != []


def test_one_remote_down_does_not_stop_the_other(project, tmp_path):
    online = _bare(tmp_path, "online")
    git_remote_add(project, "local", str(tmp_path / "switched-off.git"))
    git_remote_add(project, "online", online)

    results = {r["remote"]: r for r in remotes.push_all(project, interactive=False)}
    assert results["local"]["ok"] is False
    assert results["local"]["kind"] == "not_found"
    assert results["local"]["advice"]
    assert results["online"]["ok"] is True
    assert _heads(online)


def test_push_to_one_named_remote(project, tmp_path):
    local, online = _bare(tmp_path, "local"), _bare(tmp_path, "online")
    git_remote_add(project, "local", local)
    git_remote_add(project, "online", online)

    results = remotes.push_all(project, only="online", interactive=False)
    assert [r["remote"] for r in results] == ["online"]
    assert _heads(online) and not _heads(local)


def test_check_reports_each_remote_and_changes_nothing(project, tmp_path):
    good = _bare(tmp_path, "good")
    git_remote_add(project, "good", good)
    git_remote_add(project, "bad", str(tmp_path / "missing.git"))

    results = {r["remote"]: r for r in remotes.check_all(project)}
    assert results["good"]["ok"] is True
    assert results["bad"]["ok"] is False
    assert _heads(good) == []


def test_default_pull_remote(project, tmp_path):
    assert remotes.default_pull_remote(project) is None
    git_remote_add(project, "local", _bare(tmp_path, "local"))
    assert remotes.default_pull_remote(project) == "local"
    git_remote_add(project, "online", _bare(tmp_path, "online"))
    assert remotes.default_pull_remote(project) is None
    git_remote_add(project, "origin", _bare(tmp_path, "origin"))
    assert remotes.default_pull_remote(project) == "origin"

    branch = _git(project, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    _git(project, "push", "-u", "online", branch)
    assert remotes.default_pull_remote(project) == "online"


# --- the commands -------------------------------------------------------

def test_cli_push_reports_each_remote_and_fails_if_any_did(project, tmp_path):
    online = _bare(tmp_path, "online")
    assert _vit(project, "remote", "add", "online", online).returncode == 0
    ok = _vit(project, "push")
    assert ok.returncode == 0 and "Pushed to online" in ok.stdout

    _vit(project, "remote", "add", "local", str(tmp_path / "off.git"), "--no-check")
    mixed = _vit(project, "push")
    assert mixed.returncode == 1
    assert "Pushed to online" in mixed.stdout
    assert "Failed: local" in mixed.stdout


def test_cli_push_with_no_remotes(project):
    result = _vit(project, "push")
    assert result.returncode == 1
    assert "vit remote add" in result.stdout


def test_cli_remote_add_checks_and_list_hides_tokens(project, tmp_path):
    added = _vit(project, "remote", "add", "local", _bare(tmp_path, "local"))
    assert "Reachable: local" in added.stdout

    _vit(project, "remote", "add", "online",
         "https://me:tok3n@gitea.invalid/me/film.git", "--no-check")
    listed = _vit(project, "remote", "list").stdout
    assert "tok3n" not in listed and "https://***@gitea.invalid" in listed


def test_cli_remote_check_exit_code(project, tmp_path):
    _vit(project, "remote", "add", "local", _bare(tmp_path, "local"), "--no-check")
    assert _vit(project, "remote", "check").returncode == 0
    _vit(project, "remote", "add", "gone", str(tmp_path / "gone.git"), "--no-check")
    bad = _vit(project, "remote", "check")
    assert bad.returncode == 1 and "Failed: gone" in bad.stdout


def test_cli_pull_from_a_second_clone(project, tmp_path):
    shared = _bare(tmp_path, "shared")
    _vit(project, "remote", "add", "origin", shared, "--no-check")
    assert _vit(project, "push").returncode == 0

    other = str(tmp_path / "other")
    assert _vit(str(tmp_path), "clone", shared, other).returncode == 0
    with open(os.path.join(other, "note.txt"), "w") as f:
        f.write("x")
    _git(other, "add", "note.txt")
    _git(other, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "note")
    branch = _git(other, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    _git(other, "push", "origin", branch)

    pulled = _vit(project, "pull")
    assert pulled.returncode == 0, pulled.stdout + pulled.stderr
    assert os.path.exists(os.path.join(project, "note.txt"))


def test_cli_never_prints_a_password_from_an_address(project, tmp_path):
    secret = "http://me:S3CR3T@127.0.0.1:9/me/film.git"
    _vit(project, "remote", "add", "online", secret, "--no-check")
    again = _vit(project, "remote", "add", "online", secret, "--no-check")
    assert again.returncode == 1 and "already exists" in again.stdout
    pushed = _vit(project, "push")
    cloned = _vit(str(tmp_path), "clone", secret, str(tmp_path / "copy"))
    assert cloned.returncode == 1
    for run in (again, pushed, cloned):
        assert "S3CR3T" not in run.stdout + run.stderr
    assert "http://***@127.0.0.1:9/me/film.git" in again.stdout


# --- no terminal: the Resolve menu scripts and panel ---------------------

def _other_clone_pushes(tmp_path, bare, name="note.txt"):
    other = str(tmp_path / f"other-{name}")
    _git(str(tmp_path), "clone", "-q", bare, other)
    with open(os.path.join(other, name), "w") as f:
        f.write("x")
    _git(other, "add", name)
    _git(other, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", name)
    branch = _git(other, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    assert _git(other, "push", "origin", branch).returncode == 0


def test_push_summary_reaches_every_remote_and_explains_the_one_that_failed(project, tmp_path):
    ok, text = remotes.push_summary(project)
    assert not ok and "No remote configured" in text and "vit remote add origin" in text

    local, online = _bare(tmp_path, "local"), _bare(tmp_path, "online")
    git_remote_add(project, "origin", local)
    git_remote_add(project, "online", online)
    ok, text = remotes.push_summary(project)
    assert ok and _heads(local) and _heads(online)
    assert sorted(l.split("  ")[0] for l in text.splitlines()) == ["Pushed to online", "Pushed to origin"]

    git_remote_add(project, "off", "http://me:S3CR3T@127.0.0.1:9/me/film.git")
    ok, text = remotes.push_summary(project)
    assert not ok and "S3CR3T" not in text
    assert "Pushed to origin" in text and "Pushed to online" in text
    assert "Failed: off" in text and "Couldn't reach 127.0.0.1" in text


def test_pull_summary_follows_the_branch_and_says_when_it_cannot_choose(project, tmp_path):
    ok, text = remotes.pull_summary(project)
    assert not ok and "No remote configured" in text and "vit pull" in text

    local, online = _bare(tmp_path, "local"), _bare(tmp_path, "online")
    git_remote_add(project, "local", local)
    git_remote_add(project, "online", online)
    assert remotes.push_summary(project)[0]
    ok, text = remotes.pull_summary(project)
    assert not ok and "local, online" in text and "vit pull --remote <name>" in text

    # Once the branch follows one of them, that is where a pull comes from
    branch = _git(project, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    _git(project, "push", "-u", "online", branch)
    _other_clone_pushes(tmp_path, online)
    ok, text = remotes.pull_summary(project)
    assert ok and text.startswith("Pulled from online"), text
    assert os.path.exists(os.path.join(project, "note.txt"))


def test_pull_from_a_named_remote_and_a_failure_is_explained(project, tmp_path):
    assert remotes.pull(project) is None
    assert remotes.pull(project, remote="nowhere") is None
    local = _bare(tmp_path, "local")
    git_remote_add(project, "local", local)
    git_remote_add(project, "off", "http://127.0.0.1:9/me/film.git")
    assert remotes.push_all(project, only="local")[0]["ok"]
    _other_clone_pushes(tmp_path, local, "second.txt")
    result = remotes.pull(project, remote="local", interactive=False)
    assert result["ok"] and os.path.exists(os.path.join(project, "second.txt"))
    failed = remotes.pull(project, remote="off", interactive=False)
    assert failed["ok"] is False and failed["kind"] == "unreachable"


def test_cli_pull_reports_what_came_in_and_a_missing_remote(project, tmp_path):
    shared = _bare(tmp_path, "shared")
    _vit(project, "remote", "add", "origin", shared, "--no-check")
    assert _vit(project, "push").returncode == 0
    _other_clone_pushes(tmp_path, shared)
    pulled = _vit(project, "pull")
    assert pulled.returncode == 0, pulled.stdout + pulled.stderr
    assert "Pulled from origin" in pulled.stdout and "note.txt" in pulled.stdout
    again = _vit(project, "pull")
    assert again.returncode == 0 and "Already up to date" in again.stdout

    missing = _vit(project, "pull", "--remote", "nowhere")
    assert missing.returncode == 1 and "no remote called 'nowhere'" in missing.stdout


def test_a_pull_that_conflicts_says_so(project, tmp_path):
    shared = _bare(tmp_path, "shared")
    git_remote_add(project, "origin", shared)
    assert remotes.push_summary(project)[0]
    _other_clone_pushes(tmp_path, shared, "note.txt")
    with open(os.path.join(project, "note.txt"), "w") as f:
        f.write("a different note")
    _git(project, "add", "note.txt")
    _git(project, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "mine")

    result = remotes.pull(project, interactive=False)
    assert result["ok"] is False
    text = "\n".join(remotes.result_lines(result, "Pulled from", full=True))
    assert "Failed: origin" in text
    # Either git refuses to merge two histories without being told how, or it
    # merges and hits the conflict; both reasons must reach the reader
    assert "CONFLICT" in text or "divergent" in text or "reconcile" in text, text
    pulled = _vit(project, "pull")
    assert pulled.returncode == 1 and "Failed: origin" in pulled.stdout


def test_sign_in_advice_names_the_command_that_was_run():
    lines = remotes.advice("https://gitea.example.com/x.git", "online", "auth",
                           interactive=False, action="pull")
    assert "vit pull --remote online" in lines[-1]


def test_plugin_scripts_no_longer_assume_origin():
    here = os.path.join(os.path.dirname(__file__), "..", "resolve_plugin")
    for name in ("vit_push.py", "vit_pull.py", "vit_panel_launcher.py", "vit_panel_tkinter.py"):
        source = open(os.path.join(here, name), encoding="utf-8").read()
        assert '"origin"' not in source and "git_push(" not in source and "git_pull(" not in source, name
        assert "_summary(project_dir" in source, name


# --- real git over HTTP, against a server that refuses the sign-in ------

import http.server
import socket
import threading


class _Refuse(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Gitea"')
        self.end_headers()

    do_POST = do_GET

    def log_message(self, *args):
        pass


@pytest.fixture
def refusing_server():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Refuse)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/me/film.git"
    server.shutdown()


def test_refused_sign_in_fails_fast_with_token_advice(project, refusing_server):
    git_remote_add(project, "local", refusing_server)
    result = remotes.push_all(project, interactive=False, timeout=30)[0]
    assert result["ok"] is False
    assert result["kind"] == "auth"
    text = "\n".join(result["advice"])
    assert "access token" in text and "without a terminal" in text


def test_cli_pull_never_waits_for_a_sign_in(project, refusing_server):
    git_remote_add(project, "origin", refusing_server)
    pulled = _vit(project, "pull")          # no terminal: stdin is closed, output is piped
    assert pulled.returncode == 1
    assert "Failed: origin" in pulled.stdout
    assert "access token" in pulled.stdout
    assert "'vit pull --remote origin' once in a terminal" in pulled.stdout


def test_server_that_is_off_reads_as_unreachable(project):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    git_remote_add(project, "local", f"http://127.0.0.1:{port}/me/film.git")
    result = remotes.check_all(project)[0]
    assert result["ok"] is False and result["kind"] == "unreachable"
    assert any("Is the server running" in l for l in result["advice"])
