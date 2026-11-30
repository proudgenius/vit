"""Vit CLI — all user interaction goes through here."""

import argparse
import json
import os
import shutil
import sys
from typing import Optional

from . import __version__
from .core import (
    GitError,
    find_project_root,
    git_add,
    git_branch,
    git_checkout,
    git_clone,
    git_commit,
    git_config_get,
    git_config_set,
    git_current_branch,
    git_diff,
    git_init,
    git_list_branches,
    git_list_conflicted_files,
    git_log,
    git_merge,
    git_merge_abort,
    git_merge_base,
    git_pull,
    git_push_set_upstream,
    git_remote_add,
    git_remote_list,
    git_remote_remove,
    git_revert,
    git_show_file,
    git_status,
    is_git_repo,
)
from .json_writer import read_all_domain_files, write_timeline
from .validator import format_issues, validate_project


def _require_project(start_dir: Optional[str] = None) -> str:
    """Find the vit project root or exit with error."""
    start_dir = start_dir or os.environ.get("VIT_PROJECT_DIR")
    root = find_project_root(start_dir)
    if root is None:
        print("Error: Not a vit project. Run 'vit init' first.")
        sys.exit(1)
    return root


def cmd_init(args):
    """Initialize a new vit project."""
    project_dir = args.path or os.getcwd()

    if os.path.isdir(os.path.join(project_dir, ".vit")):
        print(f"Error: '{project_dir}' is already a vit project.")
        sys.exit(1)

    git_init(project_dir)

    # Write empty domain files for initial commit
    from .models import Timeline
    write_timeline(project_dir, Timeline())

    git_add(project_dir, [".vit/", "timeline/", "assets/", ".gitignore"])
    git_commit(project_dir, "vit: initial snapshot")
    print(f"  Initialized vit project in {project_dir}")
    print("  Created: .vit/, timeline/, assets/")
    print("  Initial snapshot committed.")


def cmd_add(args):
    """Serialize current timeline state and stage files."""
    project_dir = _require_project()

    # If Resolve is available, serialize. Otherwise just stage existing files.
    # The serializer is called from Resolve plugin scripts, not from CLI directly.
    # CLI 'add' just stages the JSON files that were already written.
    git_add(project_dir, ["timeline/", "assets/"])
    print("  Staged timeline and asset files.")


def _ensure_git_identity(project_dir: str) -> None:
    """Prompt for git user.name/email if not set, so commits are attributed correctly."""
    name = git_config_get(project_dir, "user.name")
    email = git_config_get(project_dir, "user.email")
    if not name or not email:
        print("  Git identity not set. This ensures commits show who made each change.")
        if not name:
            name = input("  Your name: ").strip()
            if name:
                git_config_set(project_dir, "user.name", name)
        if not email:
            email = input("  Your email: ").strip()
            if email:
                git_config_set(project_dir, "user.email", email)


def cmd_commit(args):
    """Stage and commit current state."""
    project_dir = _require_project()

    _ensure_git_identity(project_dir)
    git_add(project_dir, ["timeline/", "assets/", ".vit/", ".gitignore"])

    message = args.message
    if not message:
        # Try AI-suggested commit message
        try:
            from .differ import diff_from_project
            diff_text = diff_from_project(project_dir)
            if diff_text.strip():
                from .ai_merge import suggest_commit_message
                suggestion = suggest_commit_message(diff_text)
                if suggestion:
                    print(f'  AI suggested: "{suggestion}"')
                    response = input("  Use this message? [Y/n/edit]: ").strip().lower()
                    if response in ("", "y", "yes"):
                        message = suggestion
                    elif response in ("n", "no"):
                        message = None  # will fall through to default
                    else:
                        # User typed a custom message
                        message = response
        except Exception:
            pass  # Fall through to default
        if not message:
            message = "vit: save version"

    try:
        commit_hash = git_commit(project_dir, message)
        print(f"  Committed: {message}")
        if commit_hash:
            print(f"  Hash: {commit_hash}")
    except GitError as e:
        if "nothing to commit" in str(e):
            print("  Nothing to commit — timeline unchanged.")
        else:
            raise


def cmd_branch(args):
    """Create and switch to a new branch."""
    project_dir = _require_project()

    if args.list:
        branches = git_list_branches(project_dir)
        current = git_current_branch(project_dir)
        for b in branches:
            prefix = "* " if b == current else "  "
            print(f"{prefix}{b}")
        return

    if not args.name:
        # Show current branch
        current = git_current_branch(project_dir)
        print(f"  Current branch: {current}")
        return

    git_branch(project_dir, args.name)
    print(f"  Created and switched to branch '{args.name}'")


def cmd_checkout(args):
    """Switch to a branch or commit."""
    project_dir = _require_project()
    git_checkout(project_dir, args.ref)
    print(f"  Switched to '{args.ref}'")


def cmd_merge(args):
    """Merge a branch into current branch."""
    from .core import git_is_clean
    project_dir = _require_project()
    branch = args.branch
    current = git_current_branch(project_dir)

    # Auto-commit any outstanding changes before merge
    if not git_is_clean(project_dir):
        print(f"  Auto-saving uncommitted changes before merge...")
        git_add(project_dir, ["timeline/", "assets/", ".vit/", ".gitignore"])
        try:
            git_commit(project_dir, f"vit: auto-save before merging '{branch}'")
        except GitError as e:
            if "nothing to commit" not in str(e):
                raise

    # Pre-merge AI analysis
    if not args.no_ai:
        try:
            from .differ import get_branch_diff_by_category
            from .ai_merge import analyze_branch_comparison
            changes_ours, changes_theirs = get_branch_diff_by_category(
                project_dir, current, branch
            )
            has_changes = any(changes_ours.values()) or any(changes_theirs.values())
            if has_changes:
                print(f"  Analyzing merge of '{branch}' into '{current}'...")
                analysis = analyze_branch_comparison(
                    current, branch, changes_ours, changes_theirs
                )
                rec = analysis.get("recommendation", "manual_review")
                explanation = analysis.get("explanation", "")
                conflicts = analysis.get("conflicts", [])
                if conflicts:
                    print(f"  ⚠ Potential conflicts: {', '.join(conflicts)}")
                if explanation:
                    print(f"  Analysis: {explanation}")
                if rec == "manual_review":
                    response = input("  Proceed with merge? [Y/n]: ").strip().lower()
                    if response in ("n", "no"):
                        print("  Merge cancelled.")
                        return
        except Exception:
            pass  # Skip analysis on any failure

    print(f"  Merging '{branch}' into '{current}'...")

    # Capture pre-merge state for AI merge if needed
    pre_merge_files = read_all_domain_files(project_dir)

    success, output = git_merge(project_dir, branch)

    if success:
        # Git merge succeeded — run post-merge validation
        print("  Git merge succeeded.")
        issues = validate_project(project_dir)

        # Get merge base and branch files for overlap detection
        merge_base_ref = git_merge_base(project_dir, current, branch)
        base_files = _load_files_at_ref(project_dir, merge_base_ref) if merge_base_ref else {}
        theirs_files = _load_files_at_ref(project_dir, branch)

        # Check if both branches modified the same domain files
        overlapping_domains = _detect_overlapping_domains(
            base_files, pre_merge_files, theirs_files
        )

        errors = [i for i in issues if i.severity == "error"]
        needs_ai_review = (
            not args.no_ai and (errors or overlapping_domains)
        )

        if not issues and not overlapping_domains:
            print("  Post-merge validation passed.")
            return

        if issues:
            print(f"\n  Post-merge validation found issues:")
            print(format_issues(issues))

        if overlapping_domains and not issues:
            print(f"\n  Both branches modified: {', '.join(overlapping_domains)}")
            print("  Running AI review to check for semantic conflicts...")

        if needs_ai_review:
            from .ai_merge import merge_with_ai
            resolved = merge_with_ai(
                project_dir, branch,
                base_files, pre_merge_files, theirs_files,
                issues, [],
            )
            if resolved:
                git_add(project_dir, ["timeline/", "assets/"])
                git_commit(project_dir, f"vit: AI-resolved merge of '{branch}'")
                print("  Merge complete with AI resolution.")
            else:
                if errors:
                    print("  Merge completed with unresolved issues. Review manually.")
                else:
                    print("  AI review declined. Merge completed.")
        else:
            if errors:
                print("  Merge completed with issues. Review manually.")
    else:
        # Git merge failed — conflicts
        print("  Git merge has conflicts.")
        conflicted = git_list_conflicted_files(project_dir)

        if conflicted:
            print(f"  Conflicted files: {', '.join(conflicted)}")

        if args.no_ai:
            print("  Resolve conflicts manually, then run 'vit commit'.")
            return

        # Try AI resolution
        print("\n  Attempting AI-assisted conflict resolution...")
        merge_base_ref = git_merge_base(project_dir, current, branch)
        base_files = _load_files_at_ref(project_dir, merge_base_ref) if merge_base_ref else {}
        theirs_files = _load_files_at_ref(project_dir, branch)

        # Abort the failed merge to get clean state for AI
        git_merge_abort(project_dir)

        from .ai_merge import merge_with_ai
        resolved = merge_with_ai(
            project_dir, branch,
            base_files, pre_merge_files, theirs_files,
            [], conflicted,
        )
        if resolved:
            git_add(project_dir, ["timeline/", "assets/"])
            git_commit(project_dir, f"vit: AI-resolved merge of '{branch}'")
            print("  Merge complete with AI resolution.")
        else:
            print("  AI merge failed. Resolve conflicts manually.")
            # Re-attempt the merge so user can resolve
            git_merge(project_dir, branch)


def _load_files_at_ref(project_dir: str, ref: str) -> dict:
    """Load all domain files at a specific git ref."""
    domain_paths = {
        "cuts": "timeline/cuts.json",
        "color": "timeline/color.json",
        "audio": "timeline/audio.json",
        "effects": "timeline/effects.json",
        "markers": "timeline/markers.json",
        "metadata": "timeline/metadata.json",
        "manifest": "assets/manifest.json",
    }
    files = {}
    for domain, path in domain_paths.items():
        content = git_show_file(project_dir, ref, path)
        if content:
            try:
                files[domain] = json.loads(content)
            except json.JSONDecodeError:
                files[domain] = {}
        else:
            files[domain] = {}
    return files


def _detect_overlapping_domains(
    base_files: dict,
    ours_files: dict,
    theirs_files: dict,
) -> list:
    """Detect which domain files were modified by both branches.

    Returns list of domain names that both branches modified relative to the base.
    This indicates potential semantic conflicts that git may not catch.
    """
    overlapping = []

    for domain in base_files.keys():
        base_content = base_files.get(domain, {})
        ours_content = ours_files.get(domain, {})
        theirs_content = theirs_files.get(domain, {})

        # Check if both branches modified this domain
        ours_changed = base_content != ours_content
        theirs_changed = base_content != theirs_content

        if ours_changed and theirs_changed:
            overlapping.append(domain)

    return overlapping


def _read_journal_arg(value: Optional[str]):
    """Load --journal: a JSON file, or '-' for stdin. Non-JSON is kept as text."""
    if not value:
        return None
    if value == "-":
        text = sys.stdin.read()
    else:
        with open(value) as f:
            text = f.read()
    try:
        return json.loads(text)
    except ValueError:
        return text


def cmd_snapshot(args):
    """Record a timeline's state from outside Resolve and commit it."""
    from .resolve_connect import ResolveConnectionError, connect, current_project
    from .snapshot import SnapshotError, find_timeline, snapshot

    project_dir = _require_project(args.project_dir)
    try:
        if [args.journal, args.links, args.expect].count("-") > 1:
            raise OSError("Only one of --journal, --links and --expect can read stdin.")
        journal = _read_journal_arg(args.journal)
        links = _read_journal_arg(args.links)
        expect = _read_expect_arg(args.expect)
        resolve = connect()
        project = current_project(resolve)
        timeline = find_timeline(project, args.timeline)
        result = snapshot(
            project_dir, timeline, project, args.message,
            resolve_app=resolve, color=args.color, journal=journal,
            links=links, expect=expect,
            rules=False if args.no_rules else None,
        )
    except (ResolveConnectionError, SnapshotError, OSError) as e:
        if args.json:
            print(json.dumps({"error": str(e)}))
        else:
            print(f"Error: {e}")
        sys.exit(1)

    from .snapshot import cap_diff, diff_counts

    counts = diff_counts(result["diff"])
    shown, total, cut = cap_diff(result["diff"], 0 if args.full else args.max_lines)
    # Drop the "Timeline:" header; the caller already has the name
    shown = "\n".join(l for l in shown.splitlines() if not l.startswith("  Timeline:"))

    scope = result.get("scope")
    errors = [i for i in result["issues"] if i.startswith("[ERROR]")]
    # 3: the change went outside what was expected. 4: --strict and a rule or
    # validation error. The snapshot is committed either way: it is the record.
    exit_code = 3 if scope and scope["ok"] is False else 4 if args.strict and errors else 0

    if args.json:
        result["counts"] = counts
        result["diff"] = shown if result["changed"] else ""
        result["diff_lines"] = total if result["changed"] else 0
        result["diff_truncated"] = cut
        # The list of changes is capped like the diff; its length is always given
        result["changes_total"] = len(result["changes"])
        if not args.full and args.max_lines > 0:
            result["changes"] = result["changes"][:args.max_lines]
        print(json.dumps(result, indent=2))
        if exit_code:
            sys.exit(exit_code)
        return

    print(f"  Timeline: {result['timeline']}  ({result['key']})")
    if result["commit"]:
        print(f"  Committed: {result['commit']}  {args.message}")
    else:
        print("  Nothing to commit — timeline unchanged.")
    if result["domains_changed"]:
        parts = []
        for domain in result["domains_changed"]:
            c = counts.get(domain, {})
            detail = " ".join(f"{sym}{c[k]}" for sym, k in
                              (("+", "added"), ("-", "removed"), ("~", "changed")) if c.get(k))
            parts.append(f"{domain} ({detail})" if detail else domain)
        print(f"  Changed: {', '.join(parts)}")
        print(shown)
    if result["journal"]:
        print(f"  Journal: {result['journal']}")
    if result["links"]:
        l = result["links"]
        print(f"  Links: {l['matched']} of {l['given']} matched a clip")
        if l["unmatched"]:
            print(f"  ! No clip for link entries: {l['unmatched']}")
    if scope:
        if scope["ok"] is None:
            print(f"  Scope: not checked. {scope.get('note', '')}")
        elif scope["ok"]:
            print(f"  Scope: ok ({scope['changes']} change{'s' if scope['changes'] != 1 else ''}, "
                  "all as expected)")
        else:
            print(f"  Scope: FAILED ({scope['outside']} of {scope['changes']} "
                  "changes outside what was expected)")
            for v in scope["violations"]:
                print(f"    x {v}")
    if result["rules"]["file"]:
        n = result["rules"]["issues"]
        print(f"  Rules: {result['rules']['file']}, {n} issue{'s' if n != 1 else ''}")
    for issue in result["issues"]:
        print(f"  ! {issue}")
    if exit_code:
        sys.exit(exit_code)


def _read_expect_arg(value: Optional[str]):
    """Load --expect: inline JSON, a JSON file, or '-' for stdin."""
    if not value:
        return None
    if value == "-":
        text = sys.stdin.read()
    elif value.lstrip().startswith("{"):
        text = value
    else:
        with open(value) as f:
            text = f.read()
    try:
        return json.loads(text)
    except ValueError as e:
        raise OSError(f"--expect is not valid JSON: {e}")


def cmd_rules(args):
    """Check the last snapshot of a timeline against the project's rules."""
    from .rules import RulesError, check_rules, load_rules, write_starter
    from .snapshot import SnapshotError, read_index, resolve_key, timeline_root
    from .validator import format_issues

    project_dir = _require_project(args.project_dir)
    if args.init:
        path, written = write_starter(project_dir)
        print(f"  {'Wrote' if written else 'Already there:'} {path}")
        if written:
            print("  Edit it to match your tracks, then snapshot: every snapshot checks it.")
        return
    try:
        index = read_index(project_dir)
        if args.timeline:
            key = resolve_key(project_dir, args.timeline)
        elif len(index) == 1:
            key = next(iter(index))
        else:
            raise SnapshotError("Say which timeline: " + ", ".join(
                f"'{v.get('name')}'" for v in index.values()) + "."
                if index else "No snapshots yet. Run 'vit snapshot -m \"...\"'.")
        name = index.get(key, {}).get("name", "")
        rule_set = load_rules(project_dir, name, key)
        if rule_set is None:
            print("  No rules.json in this project. 'vit rules --init' writes a starter.")
            return
        issues = check_rules(timeline_root(project_dir, key), rule_set)
    except (SnapshotError, RulesError) as e:
        print(f"Error: {e}")
        sys.exit(1)
    if args.json:
        print(json.dumps([{"severity": i.severity, "rule": i.category.split(":", 1)[-1],
                           "message": i.message, "details": i.details} for i in issues],
                         indent=2))
    else:
        print(f"  Timeline: {name}  ({len(rule_set)} rule{'s' if len(rule_set) != 1 else ''})")
        print(format_issues(issues))
    if args.strict and any(i.severity == "error" for i in issues):
        sys.exit(4)


def cmd_summary(args):
    """Print one line per clip for a snapshotted timeline."""
    from .snapshot import SnapshotError, resolve_key, summarize_timeline

    project_dir = _require_project(args.project_dir)
    try:
        key = resolve_key(project_dir, args.timeline)
        print(summarize_timeline(project_dir, key, ref=args.ref, audio=args.audio))
    except SnapshotError as e:
        print(f"Error: {e}")
        sys.exit(1)


def cmd_mcp(args):
    """Run the MCP server on stdin/stdout."""
    from .mcp_server import serve

    project_dir = (args.project_dir or os.environ.get("VIT_PROJECT_DIR")
                   or find_project_root())
    if not project_dir:
        print("Error: say where the vit record is kept: vit mcp -C <folder>", file=sys.stderr)
        sys.exit(1)
    serve(os.path.abspath(os.path.expanduser(project_dir)))


def cmd_setup(args):
    """One step: make the record folder, check Resolve, give the MCP config."""
    from . import mcp_config
    from .snapshot import ensure_project

    if args.template:
        print(mcp_config.to_json(mcp_config.build(platform=args.template)), end="")
        return

    project_dir = os.path.abspath(os.path.expanduser(
        args.path or os.environ.get("VIT_PROJECT_DIR") or find_project_root() or os.getcwd()))
    created = ensure_project(project_dir)
    print(f"  Record folder: {project_dir}" + ("  (created)" if created else ""))

    try:
        from .resolve_connect import connect, current_project
        project = current_project(connect())
        timeline = project.GetCurrentTimeline()
        tl_name = f", timeline '{timeline.GetName()}'" if timeline else ", no timeline open"
        print(f"  Resolve: connected (project '{project.GetName()}'{tl_name})")
    except Exception as e:
        print(f"  Resolve: not reachable yet. {e}")

    config = mcp_config.build(python=sys.executable, project_dir=project_dir,
                              only_vit=args.only_vit)
    if args.mcp_json:
        target = os.path.abspath(os.path.expanduser(args.mcp_json))
        try:
            written, kept, backup = mcp_config.merge_into(target, config)
        except (OSError, ValueError) as e:
            print(f"Error: {e}")
            sys.exit(1)
        print(f"  MCP config: {target}")
        print(f"    wrote: {', '.join(written)}")
        if kept:
            print(f"    left as they were: {', '.join(kept)}")
        if backup:
            print(f"    backup: {backup}")
        with open(target) as f:
            final = json.load(f)
        todo = mcp_config.placeholders_left({"mcpServers": {
            k: v for k, v in final["mcpServers"].items() if k in config["mcpServers"]}})
    else:
        print("  MCP config (save as .mcp.json in the folder you run Claude Code from,")
        print("  or re-run with --mcp-json <file> to have it merged in):")
        print()
        print(mcp_config.to_json(config))
        todo = mcp_config.placeholders_left(config)
    if todo:
        print(f"  Still to fill in by hand: {', '.join(todo)}")
    print("  Restart your assistant so it picks up the servers.")


def cmd_timelines(args):
    """List the timelines that have snapshots."""
    from .snapshot import read_index

    project_dir = _require_project(args.project_dir)
    index = read_index(project_dir)
    if args.json:
        print(json.dumps(index, indent=2, sort_keys=True))
        return
    if not index:
        print("  No snapshots yet. Run 'vit snapshot -m \"...\"'.")
        return
    for key, info in sorted(index.items(), key=lambda kv: kv[1].get("name", "")):
        print(f"  {info.get('name', '')}  ({key})")


def cmd_diff(args):
    """Show human-readable diff of timeline changes."""
    project_dir = _require_project(getattr(args, "project_dir", None))

    ref = args.ref or "HEAD"

    if getattr(args, "timeline", None):
        # One snapshotted timeline: its files on disk against the ref
        from .snapshot import SnapshotError, diff_timeline, resolve_key
        try:
            key = resolve_key(project_dir, args.timeline)
            text, changed = diff_timeline(project_dir, key, ref)
        except SnapshotError as e:
            print(f"Error: {e}")
            sys.exit(1)
        if getattr(args, "json", False):
            print(json.dumps({"key": key, "ref": ref,
                              "domains_changed": changed, "diff": text}, indent=2))
        else:
            print(text)
        return

    try:
        from .differ import diff_from_project
        output = diff_from_project(project_dir, ref)
        if output.strip():
            print(output)
        else:
            print("  No changes.")
    except GitError:
        # No commits yet or other git issue — show raw git diff
        raw = git_diff(project_dir)
        if raw:
            print(raw)
        else:
            print("  No changes.")


def cmd_log(args):
    """Show version history."""
    project_dir = _require_project(getattr(args, "project_dir", None))
    count = args.count or 20

    if getattr(args, "timeline", None):
        from .snapshot import SnapshotError, resolve_key, timeline_log
        try:
            key = resolve_key(project_dir, args.timeline)
        except SnapshotError as e:
            print(f"Error: {e}")
            sys.exit(1)
        commits = timeline_log(project_dir, key, count)
        if getattr(args, "json", False):
            print(json.dumps(commits, indent=2))
            return
        if not commits:
            print("  No commits yet.")
        for c in commits:
            print(f"{c['hash']}  {c['date']}  [{','.join(c['domains'])}]  {c['message']}")
        return

    output = git_log(project_dir, max_count=count)
    if output:
        print(output)
        if args.summary:
            try:
                from .ai_merge import summarize_log
                summary = summarize_log(output)
                if summary:
                    print(f"\n  AI Summary: {summary}")
                else:
                    print("\n  AI summary unavailable (check GEMINI_API_KEY).")
            except Exception:
                print("\n  AI summary unavailable.")
    else:
        print("  No commits yet.")


def cmd_status(args):
    """Show current project status."""
    project_dir = _require_project()
    current = git_current_branch(project_dir)
    print(f"  Branch: {current}")

    status = git_status(project_dir)
    if status:
        print(status)
    else:
        print("  Working tree clean.")


def cmd_revert(args):
    """Revert the last commit."""
    project_dir = _require_project()
    try:
        git_revert(project_dir)
        print("  Reverted last commit.")
    except GitError as e:
        print(f"  Error: {e}")


def _print_remote_result(result: dict, done: str) -> None:
    """One remote's outcome, with what to do about it if it failed."""
    if result["ok"]:
        print(f"  {done} {result['remote']}  ({result['url']})")
        return
    print(f"  Failed: {result['remote']}  ({result['url']})")
    detail = (result["detail"] or "").strip().splitlines()
    if detail:
        print(f"    {detail[-1]}")
    for line in result["advice"]:
        print(f"    {line}")


def cmd_push(args):
    """Push to every remote, or to one."""
    from . import remotes

    project_dir = _require_project(getattr(args, "project_dir", None))
    results = remotes.push_all(project_dir, only=args.remote, branch=args.branch)
    if not results:
        if args.remote:
            print(f"  Error: there is no remote called '{args.remote}'. See 'vit remote list'.")
        else:
            print("  No remotes yet. Add one: vit remote add origin <url>")
        sys.exit(1)
    for result in results:
        _print_remote_result(result, "Pushed to")
    if not all(r["ok"] for r in results):
        sys.exit(1)


def cmd_pull(args):
    """Pull from a remote."""
    from . import remotes

    project_dir = _require_project(getattr(args, "project_dir", None))
    remote = args.remote or remotes.default_pull_remote(project_dir)
    if not remote:
        names = [r["name"] for r in git_remote_list(project_dir)]
        if names:
            print(f"  Say which remote to pull from: vit pull --remote <{'|'.join(names)}>")
        else:
            print("  No remotes yet. Add one: vit remote add origin <url>")
        sys.exit(1)
    # Name the branch: a plain "git pull <remote>" refuses unless that remote
    # is the one the branch tracks, which a second remote never is.
    branch = args.branch or git_current_branch(project_dir)
    try:
        output = git_pull(project_dir, remote, branch)
        print(f"  Pulled from {remote}")
        if output.strip():
            print(output)
    except GitError as e:
        err = str(e)
        print(f"  Error: {err}")
        url = next((r["url"] for r in git_remote_list(project_dir)
                    if r["name"] == remote), "")
        for line in remotes.advice(url, remote, remotes.classify_error(err)):
            print(f"    {line}")
        sys.exit(1)


def cmd_validate(args):
    """Run post-merge validation on current state."""
    project_dir = _require_project()
    issues = validate_project(project_dir)
    if issues:
        print(format_issues(issues))
        sys.exit(1)
    else:
        print("  Validation passed — no issues found.")


if sys.platform == "win32":
    # Resolve only scans %PROGRAMDATA% (all users) and %APPDATA%\...\Support
    # (per user) on Windows — the per-user path requires the "Support" segment.
    RESOLVE_SCRIPTS_DIR = os.path.join(
        os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
        "Blackmagic Design",
        "DaVinci Resolve",
        "Fusion",
        "Scripts",
        "Edit",
    )
    RESOLVE_SCRIPTS_DIR_FALLBACK = os.path.join(
        os.environ.get("APPDATA", ""),
        "Blackmagic Design",
        "DaVinci Resolve",
        "Support",
        "Fusion",
        "Scripts",
        "Edit",
    )
elif sys.platform == "darwin":
    RESOLVE_SCRIPTS_DIR = os.path.expanduser(
        "~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Edit"
    )
    RESOLVE_SCRIPTS_DIR_FALLBACK = None
else:
    RESOLVE_SCRIPTS_DIR = os.path.expanduser(
        "~/.local/share/DaVinciResolve/Fusion/Scripts/Edit"
    )
    RESOLVE_SCRIPTS_DIR_FALLBACK = None

RESOLVE_SCRIPT_NAMES = [
    "vit_panel.py",
]


_RESOLVE_MENU_NAMES = {
    "vit_panel.py": "Vit.py",
}


def _resolve_menu_name(script_name: str) -> str:
    return _RESOLVE_MENU_NAMES.get(script_name, script_name)


def _writable_scripts_dir():
    """Create and return the Resolve scripts dir, falling back to the
    per-user location on Windows when ProgramData is not writable."""
    try:
        os.makedirs(RESOLVE_SCRIPTS_DIR, exist_ok=True)
        # makedirs succeeds on an existing dir even without write access
        probe = os.path.join(RESOLVE_SCRIPTS_DIR, ".vit-write-probe")
        with open(probe, "w"):
            pass
        os.remove(probe)
        return RESOLVE_SCRIPTS_DIR
    except OSError:
        if RESOLVE_SCRIPTS_DIR_FALLBACK is None:
            raise
        print("  Note: no write access to ProgramData — using per-user scripts folder.")
        os.makedirs(RESOLVE_SCRIPTS_DIR_FALLBACK, exist_ok=True)
        return RESOLVE_SCRIPTS_DIR_FALLBACK


def cmd_install_resolve(args):
    """Install Resolve plugin scripts via symlink."""
    # Find the resolve_plugin directory — check multiple locations
    package_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    plugin_dir = os.path.join(package_dir, "resolve_plugin")

    if not os.path.isdir(plugin_dir):
        # Fallback: check ~/.vit/vit-src/ (curl installer location)
        # Also update package_dir so package_path gets the correct value
        vit_src = os.path.join(os.path.expanduser("~"), ".vit", "vit-src")
        if os.path.isdir(os.path.join(vit_src, "resolve_plugin")):
            package_dir = vit_src
            plugin_dir = os.path.join(package_dir, "resolve_plugin")

    if not os.path.isdir(plugin_dir):
        print(f"  Error: resolve_plugin/ directory not found.")
        print(f"  Checked: {os.path.join(package_dir, 'resolve_plugin')}")
        print(f"  Checked: {plugin_dir}")
        sys.exit(1)

    scripts_dir = _writable_scripts_dir()

    for script_name in RESOLVE_SCRIPT_NAMES:
        source = os.path.join(plugin_dir, script_name)
        if not os.path.exists(source):
            print(f"  Warning: {script_name} not found, skipping.")
            continue

        menu_name = _resolve_menu_name(script_name)
        dest = os.path.join(scripts_dir, menu_name)

        # Remove existing link/file
        if os.path.islink(dest) or os.path.exists(dest):
            os.remove(dest)

        if sys.platform == "win32":
            shutil.copy2(source, dest)
        else:
            os.symlink(source, dest)
        print(f"  Linked: {menu_name} -> {source}")

    # Save the repo root path so Resolve scripts can find the vit package
    # even if __file__ or symlink resolution fails in Resolve's Python
    vit_user_dir = os.path.expanduser("~/.vit")
    os.makedirs(vit_user_dir, exist_ok=True)
    with open(os.path.join(vit_user_dir, "package_path"), "w") as f:
        f.write(package_dir)
    print(f"  Saved package path: {package_dir}")

    print(f"\n  Installed {len(RESOLVE_SCRIPT_NAMES)} script(s) to Resolve.")
    print("  Restart Resolve, then run Workspace > Scripts > Vit for the unified panel.")


def cmd_clone(args):
    """Clone a remote vit repo to a local directory."""
    url = args.url
    dest = args.directory or os.path.basename(url.rstrip("/").rstrip(".git"))
    if os.path.exists(dest):
        print(f"  Error: '{dest}' already exists.")
        sys.exit(1)
    print(f"  Cloning {url} into '{dest}'...")
    try:
        git_clone(url, dest)
    except GitError as e:
        print(f"  Error: {e}")
        sys.exit(1)
    print(f"  Cloned into '{dest}'")
    print(f"  Note: Media files are not included. Open the project in Resolve and relink any offline clips.")
    print(f"  Run 'vit checkout main' inside '{dest}' to restore the latest timeline.")


def cmd_remote(args):
    """Manage remote repositories."""
    from . import remotes

    project_dir = _require_project(getattr(args, "project_dir", None))

    if args.remote_cmd == "add":
        git_remote_add(project_dir, args.name, args.url)
        print(f"  Added remote '{args.name}' -> {remotes.display_url(args.url)}")
        if not getattr(args, "no_check", False):
            _report_remote_check(remotes.check_all(project_dir, only=args.name))

    elif args.remote_cmd == "list" or args.remote_cmd is None:
        found = git_remote_list(project_dir)
        if found:
            for r in found:
                print(f"  {r['name']}\t{remotes.display_url(r['url'])}")
        else:
            print("  No remotes configured. Run 'vit collab setup' to add one.")

    elif args.remote_cmd == "check":
        results = remotes.check_all(project_dir, only=getattr(args, "name", None))
        if not results:
            print("  No remotes to check. Add one: vit remote add origin <url>")
            sys.exit(1)
        _report_remote_check(results)
        if not all(r["ok"] for r in results):
            sys.exit(1)

    elif args.remote_cmd == "remove":
        git_remote_remove(project_dir, args.name)
        print(f"  Removed remote '{args.name}'")


def _report_remote_check(results) -> None:
    for result in results:
        if result["ok"]:
            print(f"  Reachable: {result['remote']}  ({result['url']})")
        else:
            _print_remote_result(result, "")


def _https_to_ssh_url(url: str) -> str:
    """Convert https://github.com/user/repo.git → git@github.com:user/repo.git

    Only for GitHub, whose SSH address is known. Other servers (a Gitea on
    another port, say) keep the URL they were given.
    """
    import re
    match = re.match(r"https://github\.com/([^/]+)/(.+)", url)
    if match:
        return f"git@github.com:{match.group(1)}/{match.group(2)}"
    return url


def _setup_one_remote(project_dir: str, name: str, url: str) -> bool:
    """Add a remote if needed and push the current branch to it."""
    from . import remotes

    existing = {r["name"] for r in git_remote_list(project_dir)}
    if name not in existing:
        git_remote_add(project_dir, name, url)
        print(f"  Added remote '{name}'")

    current_branch = git_current_branch(project_dir)
    print(f"  Pushing '{current_branch}' to {name}...")
    try:
        output = git_push_set_upstream(project_dir, name, current_branch)
        if output.strip():
            print(output)
        return True
    except GitError as e:
        err = str(e)
        print(f"  Push failed: {err}")
        hints = remotes.advice(url, name, remotes.classify_error(err))
        for line in hints:
            print(f"    {line}")
        if not hints:
            print("  Make sure the remote repository exists and is empty, then try again.")
        print(f"  Then run: vit push --remote {name}")
        return False


def cmd_collab_setup(args):
    """Interactive wizard to set up collaboration with a remote repository."""
    from . import remotes

    project_dir = _require_project()

    print("  Vit Collaboration Setup")
    print("  ─────────────────────────────────────")
    print("  Any Git server works: GitHub, Gitea, GitLab, one on your own network.")
    print("  Create an empty repository there first (no README, no licence).")
    print()

    found = git_remote_list(project_dir)
    if found:
        print("  Existing remotes:")
        for r in found:
            print(f"    {r['name']}  {remotes.display_url(r['url'])}")
        print()

    url = input("  Remote URL (e.g. https://gitea.example.com/you/film.git): ").strip()
    if not url:
        print("  Cancelled.")
        return

    ssh_url = _https_to_ssh_url(url)
    if ssh_url != url:
        print()
        print("  GitHub doesn't take account passwords over HTTPS; SSH avoids the sign-in.")
        print(f"  SSH equivalent: {ssh_url}")
        choice = input("  Switch to SSH URL? [Y/n]: ").strip().lower()
        if choice != "n":
            url = ssh_url
            print(f"  Using SSH URL: {url}")
        print()

    taken = [r["name"] for r in found]
    suggested = remotes.suggest_name(url, taken)
    remote_name = suggested
    if found:
        remote_name = input(f"  Remote name [{suggested}]: ").strip() or suggested

    # Set identity if needed
    _ensure_git_identity(project_dir)

    if not _setup_one_remote(project_dir, remote_name, url):
        return

    # A second remote: typically a server on your network plus one online
    print()
    print("  Add a second remote? For example an online copy next to a local server.")
    second = input("  URL (Enter to skip): ").strip()
    if second:
        taken = [r["name"] for r in git_remote_list(project_dir)]
        suggested = remotes.suggest_name(second, taken)
        second_name = input(f"  Remote name [{suggested}]: ").strip() or suggested
        _setup_one_remote(project_dir, second_name, second)
        print()
        print("  'vit push' now sends to every remote; one being offline doesn't stop the others.")

    print()
    print("  Setup complete!")
    print(f"  Share this command with collaborators:")
    print(f"    vit clone {remotes.display_url(url)}")
    print()
    print("  Each collaborator should:")
    print("    1. Run: vit clone <url>")
    print("    2. Open the project folder in DaVinci Resolve")
    print("    3. Relink any offline media files")
    print("    4. Create their own branch: vit branch <name>")


def cmd_uninstall_resolve(args):
    """Remove Resolve plugin symlinks."""
    # Include legacy script names so old installs get cleaned up
    _ALL_VIT_NAMES = [
        "Vit.py",
        "Vit - Panel.py",
        "Vit - Save Version.py",
        "Vit - New Branch.py",
        "Vit - Merge Branch.py",
        "Vit - Switch Branch.py",
        "Vit - Status.py",
        "Vit - Push.py",
        "Vit - Pull & Restore.py",
    ]
    script_dirs = [RESOLVE_SCRIPTS_DIR]
    if sys.platform == "win32":
        script_dirs.append(RESOLVE_SCRIPTS_DIR_FALLBACK)
        # Legacy location used by older installers (missing "Support" —
        # Resolve never scanned it, but clean up stray copies)
        script_dirs.append(os.path.join(
            os.environ.get("APPDATA", ""),
            "Blackmagic Design",
            "DaVinci Resolve",
            "Fusion",
            "Scripts",
            "Edit",
        ))

    removed = 0
    for menu_name in _ALL_VIT_NAMES:
        for script_dir in script_dirs:
            dest = os.path.join(script_dir, menu_name)
            if os.path.islink(dest) or os.path.exists(dest):
                os.remove(dest)
                print(f"  Removed: {menu_name}")
                removed += 1

    if removed:
        print(f"\n  Uninstalled {removed} scripts from Resolve.")
    else:
        print("  No vit scripts found in Resolve.")


def _utf8_output() -> None:
    """Write UTF-8 whatever the console's code page is.

    Diffs use "→" and "–". On Windows, output piped to a script or a file is
    encoded in the ANSI code page (cp1252), which has no "→": printing a diff
    raised UnicodeEncodeError. A reader of piped output gets UTF-8 instead.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main():
    _utf8_output()
    parser = argparse.ArgumentParser(
        prog="vit",
        description="Git for Video Editing — version control timeline metadata",
    )
    parser.add_argument("--version", action="version", version=f"vit {__version__}")

    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # init
    p_init = subparsers.add_parser("init", help="Initialize a new vit project")
    p_init.add_argument("path", nargs="?", help="Project directory (default: current)")
    p_init.set_defaults(func=cmd_init)

    # add
    p_add = subparsers.add_parser("add", help="Stage timeline files")
    p_add.set_defaults(func=cmd_add)

    # commit
    p_commit = subparsers.add_parser("commit", help="Save a version")
    p_commit.add_argument("-m", "--message", help="Commit message")
    p_commit.set_defaults(func=cmd_commit)

    # branch
    p_branch = subparsers.add_parser("branch", help="Create or list branches")
    p_branch.add_argument("name", nargs="?", help="Branch name to create")
    p_branch.add_argument("-l", "--list", action="store_true", help="List branches")
    p_branch.set_defaults(func=cmd_branch)

    # checkout
    p_checkout = subparsers.add_parser("checkout", help="Switch branch or version")
    p_checkout.add_argument("ref", help="Branch name or commit hash")
    p_checkout.set_defaults(func=cmd_checkout)

    # merge
    p_merge = subparsers.add_parser("merge", help="Merge a branch")
    p_merge.add_argument("branch", help="Branch to merge")
    p_merge.add_argument("--no-ai", action="store_true", help="Skip AI merge resolution")
    p_merge.set_defaults(func=cmd_merge)

    # diff
    p_diff = subparsers.add_parser("diff", help="Show timeline changes")
    p_diff.add_argument("ref", nargs="?", help="Compare against ref (default: HEAD)")
    p_diff.add_argument("--timeline", help="Diff one snapshotted timeline (name or key)")
    p_diff.add_argument("--json", action="store_true", help="With --timeline: print as JSON")
    p_diff.add_argument("-C", "--project-dir", help="Vit project (default: cwd or $VIT_PROJECT_DIR)")
    p_diff.set_defaults(func=cmd_diff)

    # log
    p_log = subparsers.add_parser("log", help="Show version history")
    p_log.add_argument("-n", "--count", type=int, help="Max entries (default: 20)")
    p_log.add_argument("--summary", action="store_true", help="Show AI summary of recent commits")
    p_log.add_argument("--timeline", help="History of one snapshotted timeline (name or key)")
    p_log.add_argument("--json", action="store_true", help="With --timeline: print as JSON")
    p_log.add_argument("-C", "--project-dir", help="Vit project (default: cwd or $VIT_PROJECT_DIR)")
    p_log.set_defaults(func=cmd_log)

    # status
    p_status = subparsers.add_parser("status", help="Show project status")
    p_status.set_defaults(func=cmd_status)

    # revert
    p_revert = subparsers.add_parser("revert", help="Revert last version")
    p_revert.set_defaults(func=cmd_revert)

    # push
    p_push = subparsers.add_parser("push", help="Push to remote")
    p_push.add_argument("--remote", help="Push to this remote only (default: every remote)")
    p_push.add_argument("--branch", help="Branch to push")
    p_push.add_argument("-C", "--project-dir", help="Vit project (default: cwd or $VIT_PROJECT_DIR)")
    p_push.set_defaults(func=cmd_push)

    # pull
    p_pull = subparsers.add_parser("pull", help="Pull from remote")
    p_pull.add_argument("--remote", help="Remote name (default: the one this branch tracks, or origin)")
    p_pull.add_argument("--branch", help="Branch to pull")
    p_pull.add_argument("-C", "--project-dir", help="Vit project (default: cwd or $VIT_PROJECT_DIR)")
    p_pull.set_defaults(func=cmd_pull)

    # snapshot
    p_snap = subparsers.add_parser(
        "snapshot",
        help="Record a timeline from outside Resolve (audit trail; read-only)",
    )
    p_snap.add_argument("-m", "--message", required=True, help="What was done and why")
    p_snap.add_argument("--timeline", help="Timeline name (default: the one open in Resolve)")
    p_snap.add_argument("--color", action="store_true",
                        help="Also export a LUT/DRX per clip (switches to the Color page)")
    p_snap.add_argument("--journal", metavar="FILE",
                        help="JSON record of what was asked for; '-' reads stdin")
    p_snap.add_argument("--links", metavar="FILE",
                        help="JSON list tying clips to outside references "
                             "(script lines, clip ids); '-' reads stdin")
    p_snap.add_argument("--expect", metavar="JSON",
                        help="What the change was meant to touch, e.g. "
                             "'{\"tracks\": [\"V2\"], \"range\": [670, 783]}'; "
                             "a file, or '-' for stdin. Exit code 3 if it went outside")
    p_snap.add_argument("--no-rules", action="store_true",
                        help="Don't check the project's rules.json")
    p_snap.add_argument("--strict", action="store_true",
                        help="Exit code 4 if a rule or the validator reports an error")
    p_snap.add_argument("--json", action="store_true", help="Print the result as JSON")
    p_snap.add_argument("--max-lines", type=int, default=20,
                        help="Diff lines to print (default: 20)")
    p_snap.add_argument("--full", action="store_true", help="Print the whole diff")
    p_snap.add_argument("-C", "--project-dir", help="Vit project (default: cwd or $VIT_PROJECT_DIR)")
    p_snap.set_defaults(func=cmd_snapshot)

    # rules
    p_rules = subparsers.add_parser(
        "rules", help="Check a snapshotted timeline against the project's rules.json")
    p_rules.add_argument("timeline", nargs="?", help="Timeline name or key")
    p_rules.add_argument("--init", action="store_true", help="Write a starter rules.json")
    p_rules.add_argument("--json", action="store_true", help="Print the issues as JSON")
    p_rules.add_argument("--strict", action="store_true",
                         help="Exit code 4 if any rule reports an error")
    p_rules.add_argument("-C", "--project-dir", help="Vit project (default: cwd or $VIT_PROJECT_DIR)")
    p_rules.set_defaults(func=cmd_rules)

    # setup
    p_setup = subparsers.add_parser(
        "setup", help="Make the record folder, check Resolve, and give the MCP config")
    p_setup.add_argument("path", nargs="?", help="Folder for vit's record (default: this project or cwd)")
    p_setup.add_argument("--mcp-json", metavar="FILE",
                         help="Merge the servers into this MCP config file (backs it up first)")
    p_setup.add_argument("--only-vit", action="store_true",
                         help="Only the vit entry, not Resolve, RavenSeek and RavenWriter")
    p_setup.add_argument("--template", choices=["windows", "macos", "linux"],
                         help="Just print the .mcp.json template for a platform")
    p_setup.set_defaults(func=cmd_setup)

    # mcp
    p_mcp = subparsers.add_parser("mcp", help="Run the MCP server (stdin/stdout)")
    p_mcp.add_argument("-C", "--project-dir", help="Folder holding vit's record (or $VIT_PROJECT_DIR)")
    p_mcp.set_defaults(func=cmd_mcp)

    # summary
    p_sum = subparsers.add_parser(
        "summary", help="One line per clip for a snapshotted timeline")
    p_sum.add_argument("timeline", help="Timeline name or key")
    p_sum.add_argument("ref", nargs="?", help="Summarise the snapshot at this commit (default: latest on disk)")
    p_sum.add_argument("--audio", action="store_true", help="List audio clips too")
    p_sum.add_argument("-C", "--project-dir", help="Vit project (default: cwd or $VIT_PROJECT_DIR)")
    p_sum.set_defaults(func=cmd_summary)

    # timelines
    p_tls = subparsers.add_parser("timelines", help="List timelines that have snapshots")
    p_tls.add_argument("--json", action="store_true", help="Print as JSON")
    p_tls.add_argument("-C", "--project-dir", help="Vit project (default: cwd or $VIT_PROJECT_DIR)")
    p_tls.set_defaults(func=cmd_timelines)

    # validate
    p_validate = subparsers.add_parser("validate", help="Validate timeline consistency")
    p_validate.set_defaults(func=cmd_validate)

    # clone
    p_clone = subparsers.add_parser("clone", help="Clone a remote vit project")
    p_clone.add_argument("url", help="Remote URL to clone")
    p_clone.add_argument("directory", nargs="?", help="Target directory (default: repo name)")
    p_clone.set_defaults(func=cmd_clone)

    # remote
    p_remote = subparsers.add_parser("remote", help="Manage remote repositories")
    remote_sub = p_remote.add_subparsers(dest="remote_cmd")
    p_remote.set_defaults(func=cmd_remote, remote_cmd=None)

    p_remote_add = remote_sub.add_parser("add", help="Add a remote")
    p_remote_add.add_argument("name", help="Remote name (e.g. origin)")
    p_remote_add.add_argument("url", help="Remote URL")
    p_remote_add.add_argument("--no-check", action="store_true",
                              help="Don't test whether the remote answers")
    p_remote_add.add_argument("-C", "--project-dir", help="Vit project (default: cwd or $VIT_PROJECT_DIR)")

    p_remote_list = remote_sub.add_parser("list", help="List remotes")

    p_remote_check = remote_sub.add_parser(
        "check", help="Test whether each remote answers and accepts the sign-in")
    p_remote_check.add_argument("name", nargs="?", help="Check this remote only")
    p_remote_check.add_argument("-C", "--project-dir", help="Vit project (default: cwd or $VIT_PROJECT_DIR)")

    p_remote_rm = remote_sub.add_parser("remove", help="Remove a remote")
    p_remote_rm.add_argument("name", help="Remote name to remove")

    # collab
    p_collab = subparsers.add_parser("collab", help="Collaboration setup")
    collab_sub = p_collab.add_subparsers(dest="collab_cmd")
    p_collab_setup = collab_sub.add_parser("setup", help="Guided remote setup wizard")
    p_collab_setup.set_defaults(func=cmd_collab_setup)
    p_collab.set_defaults(func=lambda a: p_collab.print_help())

    # install-resolve
    p_install = subparsers.add_parser("install-resolve", help="Install scripts into DaVinci Resolve")
    p_install.set_defaults(func=cmd_install_resolve)

    # uninstall-resolve
    p_uninstall = subparsers.add_parser("uninstall-resolve", help="Remove scripts from DaVinci Resolve")
    p_uninstall.set_defaults(func=cmd_uninstall_resolve)

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(0)

    try:
        args.func(args)
    except GitError as e:
        print(f"Error: {e}")
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n  Interrupted.")
        sys.exit(130)


if __name__ == "__main__":
    main()
