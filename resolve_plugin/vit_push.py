"""Vit: Push — Resolve Workspace > Scripts menu item.

Pushes the current branch to every remote so collaborators can pull it.
"""
import os
import sys
import traceback

try:
    _real = os.path.realpath(__file__)
except NameError:
    _real = None
if _real:
    _root = os.path.dirname(os.path.dirname(_real))
    if os.path.isdir(os.path.join(_root, "vit")) and _root not in sys.path:
        sys.path.insert(0, _root)
else:
    _pf = os.path.expanduser("~/.vit/package_path")
    if os.path.exists(_pf):
        with open(_pf) as _f:
            _root = _f.read().strip()
        if _root and os.path.isdir(os.path.join(_root, "vit")) and _root not in sys.path:
            sys.path.insert(0, _root)


def main():
    from resolve_plugin.plugin_utils import get_project_dir, show_error, show_message, _log
    from vit.core import git_current_branch
    from vit.remotes import push_summary

    project_dir = get_project_dir()
    if not project_dir:
        show_error("Vit", "No vit project found.\nRun 'vit init <path>' from terminal.")
        return

    branch = git_current_branch(project_dir)
    _log(f"Pushing '{branch}'...")

    # Every remote, like 'vit push'; one being off doesn't stop the others,
    # and git never waits for a sign-in nobody here can type.
    ok, text = push_summary(project_dir, branch)
    _log(text)
    if ok:
        show_message("Vit: Push", f"Pushed '{branch}'.\n\n{text}")
    else:
        show_error("Vit: Push", text)


try:
    main()
except Exception:
    print(f"[vit] SCRIPT ERROR:\n{traceback.format_exc()}")
