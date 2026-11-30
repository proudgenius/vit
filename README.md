# Vit

Version control for DaVinci Resolve timelines. Vit records the decisions in an edit (which clip, where, how long, at what level, in what colour) as small JSON files in a Git repository, so every change to a cut has a readable history. It never stores or touches media.

This is a fork of [Lucas Jin's Vit](https://github.com/LucasHJin/Vit). The original lets a team branch and merge a timeline from a panel inside Resolve. This fork keeps that and adds a second, read-only mode built for AI-assisted editing: **audit snapshots**, which record what an assistant or script changed, check the result against your rules, and confirm the change stayed where it was meant to.

## Two ways to use it

|  | Audit snapshots | Branch and merge |
|---|---|---|
| For | Keeping a record while an assistant, a script or you change a timeline | A team working on one timeline in parallel |
| Runs from | Anywhere: terminal, MCP, a hook | The Vit panel inside Resolve |
| Tracks | Every timeline in the project, each with its own history | One timeline per repository |
| Changes Resolve | Never. It only reads | Yes: switching branches rebuilds the timeline |
| Starts with | `vit snapshot` | `vit init`, then the panel |

The two modes keep their files apart and can share a repository.

## Install

You need Python 3.8 or later and Git. Anything that talks to Resolve from outside it (snapshots, the MCP server) also needs **DaVinci Resolve Studio** with Preferences > System > General > "External scripting using" set to **Local**.

macOS and Linux:

```bash
curl -fsSL https://raw.githubusercontent.com/proudgenius/vit/main/install.sh | bash
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/proudgenius/vit/main/install.ps1 | iex
```

The installer:

1. Puts Vit in `~/.vit` with its own Python environment.
2. Installs the panel scripts into Resolve.
3. Creates a record folder at `~/.vit/record`.
4. Checks whether Resolve is reachable, and says what is wrong if not.
5. Prints the MCP configuration for your assistant.

Vit has no Python dependencies of its own.

To install by hand:

```bash
git clone https://github.com/proudgenius/vit.git
cd vit
pip install .
vit setup ~/vit-record     # record folder, Resolve check, MCP config
vit install-resolve        # panel scripts, for branch and merge
```

Optional extras: `pip install ".[qt]"` for the Qt panel, `".[ai]"` for the Gemini merge helper, `".[all]"` for both.

## Audit snapshots

A snapshot reads a timeline from the running Resolve and commits its state. Take one before a change and one after, and the second tells you exactly what the change did.

```bash
vit snapshot -m "before: swap the orange shot"

# ... make the change in Resolve, by hand or by script ...

vit snapshot -m "swap the orange shot on V2" \
    --expect '{"tracks": ["V2"], "range": [670, 783]}'
```

The second command prints what changed, lists anything that breaks your rules, and exits with code 3 if the change touched anything outside V2 or outside that range.

### Reading the record back

```bash
vit summary "Promo - rough cut v1"         # the cut now, one line per clip
vit summary "Promo - rough cut v1" a1b2c3d # the cut as it was at a commit
vit log --timeline "Promo - rough cut v1"  # one line per change
vit diff a1b2c3d --timeline "Promo - rough cut v1"
vit timelines                              # which timelines have a record
```

A summary looks like this:

```
Promo - rough cut v1 — 24 fps, 3 video clips, 01:00:00:00–01:00:30:00, 3 audio clips, 1 markers
V1
  01:00:00:00–01:00:12:00  SERVICE 3 INTERVIEW.MP4  src 2400–2688  ← scene 1 line 2
  01:00:12:00–01:00:30:00  SERVICE 3 INTERVIEW.MP4  src 3100–3532  ← scene 1 line 5
V2
  01:00:12:12–01:00:15:00  B014_closet_measure.mov  src 24–84  speed 50%  [Orange]
A1  3 clips
A2  (locked)
MARKERS
  01:00:12:00  Blue  "Covers the jump cut": check the boat isn't too early
```

It is far smaller than the JSON behind it, which makes it the right thing for an assistant to read at the start of a session.

### What a snapshot gives you

- **A history per timeline.** Each timeline is filed under its unique ID in Resolve, so "rough cut v1", "v2" and "v3" don't overwrite each other, and renaming a timeline keeps its history.
- **Diffs that mean something.** Clips are identified by Resolve's own ID, so inserting one clip reads as "one added, the rest moved". Moves, trims, slips, renames, level changes and colour changes are each reported as what they are.
- **Your marks.** Clip colours, track names and track locks are recorded. A change on a track that was locked comes back as an issue.
- **Title text.** Every text field of a Fusion title is recorded (a lower third's name and role, an end card's headline and phone number), so a change to any line shows in the diff.
- **Your rules.** An optional `rules.json` is checked on every snapshot.
- **A scope check.** `--expect` says what a change was meant to touch, and the snapshot says whether it stayed inside.
- **A journal.** `--journal` stores the tool call or script that made the change next to the result.
- **Links.** `--links` ties clips to outside references, such as a script's scene and line or a search tool's clip ID.

### Rules

`vit rules --init` writes a starter `rules.json` in the record folder. Each rule is optional:

| Rule | Flags |
|---|---|
| `min_clip` | A clip shorter than a given length on the listed tracks |
| `no_repeats` | The same source used twice on the listed tracks |
| `no_video_only` | Picture with no sound under it |
| `no_gaps` | A stretch with no picture |
| `ends_together` | Music ending before or after the picture |
| `duration` | The timeline running under or over a length |
| `unresolved_colors` | Clips still carrying a review colour |
| `banned` | A named clip, or part of one, that must not be used |

Rules can differ per timeline by name pattern, so a 9:16 cutdown can relax what the main cut enforces. `vit rules "<timeline>"` runs the checks without taking a snapshot.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Recorded |
| 1 | Could not run: Resolve not reachable, no such timeline, bad input |
| 3 | `--expect` was given and the change went outside it |
| 4 | `--strict` was given and a rule or the validator reported an error |

The snapshot is committed in every case except code 1, because it is the record of what happened.

### What a snapshot does not see

Effects and transitions, audio fades and EQ, keyframes, speed ramps, clip markers (timeline markers are recorded), whether a track is enabled or muted, Media Pool changes, project settings and renders. For those, the journal holds what was asked for; a snapshot cannot confirm the result.

A snapshot is a record, not a rollback. To be able to go back, duplicate the timeline in Resolve or export a `.drp` before a change.

Full reference: [docs/SNAPSHOTS.md](docs/SNAPSHOTS.md).

## Use with an AI assistant

`vit mcp -C <record folder>` is an MCP server (stdin and stdout, standard library only) that gives an assistant the same record:

| Tool | Does |
|---|---|
| `snapshot` | Records a timeline and returns what changed, the scope verdict and any issues |
| `summary` | One line per clip from the last snapshot, or from an older commit |
| `history` | One line per change, newest first |
| `diff` | Changes between a commit and the last snapshot |
| `timelines` | Which timelines have a record |

Only `snapshot` talks to Resolve, and it only reads. Results are short plain text; an unchanged snapshot is three lines.

`vit setup` prints a ready `.mcp.json` with this machine's paths filled in. It covers the four servers this fork is built to work alongside: Resolve's own MCP server, RavenSeek, RavenWriter and Vit. To merge it into a config you already have:

```bash
vit setup ~/.vit/record --mcp-json /path/to/project/.mcp.json
```

The file is backed up first, and entries already in it are left alone. Templates with placeholders are in [`templates/`](templates/). Use `--only-vit` for the Vit entry alone.

The pattern an assistant should follow:

1. `snapshot` at the start of a session. If you edited by hand since last time, the result says exactly what.
2. `history` and `summary` to learn the state of the cut, instead of scripting Resolve to list it.
3. `snapshot` before and after every change, with `journal` set to the call it made and `expect` set to what the change was meant to touch.
4. Stop and report if the scope check fails or an issue comes back.

## Branch and merge

This is the original Vit workflow: collaborators each work on a branch and merge, as developers do with code. The timeline is split across files by discipline, so an editor, a colourist and a sound designer usually change different files and Git merges them cleanly.

| File | Holds | Usually changed by |
|---|---|---|
| `cuts.json` | Clip placements, in and out points, transforms, speed | Editor |
| `color.json` | Grade per clip | Colourist |
| `audio.json` | Levels, pan | Sound designer |
| `effects.json` | Effects, transitions | Editor, VFX |
| `markers.json` | Markers and notes | Anyone |
| `metadata.json` | Frame rate, resolution, track counts | Rarely changed |

One-time setup, in a terminal:

```bash
vit init my-project
cd my-project
vit collab setup          # paste the URL of an empty Git remote
```

After that, work from the panel in Resolve (Workspace > Scripts > Vit Panel): **Pull**, **Switch Branch**, edit, **Save Version**, **Push**. A lead merges branches with **Merge**. Collaborators join with `vit clone <url>` and relink footage in Resolve; footage is shared however you already share it.

Step-by-step setup for a team is in [docs/COLLABORATION.md](docs/COLLABORATION.md). The original project's [demo video](https://www.youtube.com/watch?v=phS28hhJSP8) shows the panel in use.

Things to know before relying on it:

- **Switching branches rebuilds the timeline.** Keyframes, speed ramps and the structure of a colour node graph do not survive. Grades come back from a saved DRX still on Studio, or as an estimate otherwise.
- **Each switch leaves the previous timeline behind**, renamed `.vit-old`, for you to delete.
- **It suits early stages best**: assembly and rough cut, before finishing work exists to lose.

Details are in [docs/RESOLVE_API_LIMITATIONS.md](docs/RESOLVE_API_LIMITATIONS.md).

### Optional AI merge help

With `GEMINI_API_KEY` set and the `ai` extra installed, Vit uses Google's Gemini API to resolve merges that cross files (a clip deleted on one branch and graded on another), to suggest commit messages and to compare branches in the panel. This sends timeline metadata, including clip names and marker text, to Google. Everything works without a key; `vit merge --no-ai` skips it explicitly. Audit snapshots never use it.

## Remotes: GitHub, Gitea, or your own server

Vit reaches a remote only through `git`, so any Git server works. A project or a record folder can have several, for example a Gitea on your own network and a copy online:

```bash
vit remote add local  http://localhost:3000/you/edits.git
vit remote add online https://gitea.example.com/you/edits.git
vit remote check     # does each one answer and accept the sign-in?
vit push             # sends to every remote
```

- `vit push` reports each remote separately. One being switched off does not stop the others.
- When a push fails, Vit says why in terms of that host: a refused sign-in, an untrusted certificate, a server that isn't answering, a missing repository.
- Run without a terminal, from an assistant or a hook, Vit never waits on a sign-in prompt. It fails at once and says to sign in from a terminal.

What gets pushed is the record of the edit. Footage, renders and the Resolve project stay where they are. Sign-in and certificate setup are in [docs/COLLABORATION.md](docs/COLLABORATION.md).

## Commands

Audit snapshots:

| Command | Does |
|---|---|
| `vit setup [folder]` | Create the record folder, check Resolve, print or merge the MCP config |
| `vit snapshot -m "..."` | Record a timeline. Options: `--timeline`, `--expect`, `--journal`, `--links`, `--color`, `--strict`, `--no-rules`, `--json`, `--full` |
| `vit summary <timeline> [commit]` | One line per clip |
| `vit log --timeline <timeline>` | One line per change |
| `vit diff [commit] --timeline <timeline>` | What changed |
| `vit timelines` | Timelines that have a record |
| `vit rules [timeline]` | Check the last snapshot against `rules.json`; `--init` writes a starter |
| `vit mcp -C <folder>` | Run the MCP server |

Branch and merge:

| Command | Does |
|---|---|
| `vit init` | Start a project |
| `vit commit -m "..."` | Save a version |
| `vit branch <name>` | Create or list branches |
| `vit checkout <name>` | Switch branch and rebuild the timeline in Resolve |
| `vit merge <branch>` | Merge a branch |
| `vit diff`, `vit log`, `vit status` | See changes, history, state |
| `vit revert` | Undo the last version |
| `vit push`, `vit pull`, `vit clone`, `vit collab` | Share through Git remotes; `vit push` sends to all of them |
| `vit remote add`, `list`, `check`, `remove` | Manage remotes and test that they answer |
| `vit validate` | Check a timeline for overlaps and orphaned references |
| `vit install-resolve`, `vit uninstall-resolve` | Add or remove the panel scripts |

`-C <folder>` or `$VIT_PROJECT_DIR` points a snapshot command at the record folder when you run it from somewhere else.

## Where things are kept

A record folder used for audit snapshots:

```
timelines/
  index.json              # which timeline each folder belongs to
  <timeline id>/
    timeline/             # cuts.json, color.json, audio.json, markers.json, ...
    assets/manifest.json  # each source file's path
    links.json            # outside references per clip
journal/                  # what was asked for, one file per change
rules.json                # your rules (optional)
```

One record folder can hold every Resolve project. A branch-and-merge project keeps a single timeline in `timeline/` and `assets/` at the top level.

## Compatibility

Audit snapshots have been run against DaVinci Resolve Studio 21.1.1. That run turned up several differences from older builds, which Vit now handles: speed is read with `GetSpeed()`, audio level and pan are `AudioVolume` and `AudioPan`, and track locks can only be read for the timeline that is open. A snapshot of another timeline keeps the last recorded locks and says so. The notes are in [docs/RESOLVE_API_LIMITATIONS.md](docs/RESOLVE_API_LIMITATIONS.md).

The free edition of Resolve 21.1 does not allow scripting from outside the app, so snapshots and the MCP server need Studio.

## Development

```bash
python -m pytest tests/
```

The tests run against a mock of Resolve's scripting API in `tests/mock_resolve.py`, so they need neither Resolve nor footage.

```
vit/
  cli.py              # the vit command
  snapshot.py         # audit snapshots, summary, log, links
  rules.py            # rules.json checks
  scope.py            # --expect checks
  mcp_server.py       # MCP server
  mcp_config.py       # .mcp.json builder
  resolve_connect.py  # connecting to Resolve from outside it
  serializer.py       # Resolve timeline to JSON
  deserializer.py     # JSON to Resolve timeline (branch and merge only)
  differ.py           # readable diffs
  validator.py        # overlap and reference checks
  ai_merge.py         # Gemini merge helper (optional)
  core.py             # Git wrapper
  remotes.py          # several remotes, host-aware failure help
resolve_plugin/       # the panel and Scripts-menu entries
templates/            # .mcp.json templates per platform
docs/                 # reference
tests/
```

Reference docs:

- [docs/SNAPSHOTS.md](docs/SNAPSHOTS.md): audit snapshots, rules, scope, links, MCP
- [docs/JSON_SCHEMAS.md](docs/JSON_SCHEMAS.md): every field in the JSON files
- [docs/RESOLVE_API_LIMITATIONS.md](docs/RESOLVE_API_LIMITATIONS.md): what Resolve's API can and cannot do
- [docs/COLLABORATION.md](docs/COLLABORATION.md): team setup for branch and merge
- [docs/AI_MERGE_DETAILS.md](docs/AI_MERGE_DETAILS.md): how the Gemini merge helper works

## Credits and licence

Vit was created by Lucas Jin; this fork builds on that work. MIT licensed, see [LICENSE](LICENSE).
