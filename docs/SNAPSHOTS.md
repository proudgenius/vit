# Audit Snapshots

`vit snapshot` records what a timeline looks like right now and commits it, from
outside Resolve. It exists so that an assistant (or a script, or a hook) that
changes a timeline leaves a readable record: what changed, in which domain, and
what was asked for.

It is a second way to use vit, next to the branch/merge workflow, and the two
don't share files.

|  | Branch/merge (`vit commit`, panel) | Audit (`vit snapshot`) |
|---|---|---|
| Runs from | The panel inside Resolve | Anywhere: CLI, agent, hook |
| Stores | One timeline in `timeline/` | Every timeline in `timelines/<key>/` |
| Clip IDs | Positional (`item_001_003`) | Resolve's unique item ID |
| Media refs | SHA-256 of file contents | Hash of the file path (reads nothing) |
| Colour | LUT + DRX per clip, every time | Metadata only; `--color` for the rest |
| Clip colours, track locks | Not recorded | Recorded (see Marks) |
| Rules and scope check | No | Yes (see Rules, Scope) |
| Restores timelines | Yes (`checkout`, `merge`) | Never. Read-only |

## Requirements

- Resolve Studio running with a project open.
- Preferences > System > General > "External scripting using" set to **Local**.
- A vit project (`vit init`) to hold the history.
- A Python that Resolve's scripting library accepts. If the module isn't found
  in Blackmagic's default location, set `RESOLVE_SCRIPT_API` and
  `RESOLVE_SCRIPT_LIB`.

## Commands

```bash
# Snapshot the timeline that is open in Resolve
vit snapshot -m "RavenSeek built rough cut v1 from paper edit"

# A named timeline, without switching to it
vit snapshot -m "before trims" --timeline "Promo – rough cut v1"

# Attach what was asked for (a tool call, a script) and get JSON back
vit snapshot -m "tighten trims on V1" --journal call.json --json
echo '{"tool": "run_script", "script": "..."}' | vit snapshot -m "..." --journal -

# Say what the change was meant to touch; exit code 3 if it went outside
vit snapshot -m "swap the orange shot" --expect '{"tracks": ["V2"], "range": [670, 783]}'

# Full colour capture (switches to the Color page while it runs)
vit snapshot -m "after grade" --color

vit rules --init                    # write a starter rules.json
vit rules "Promo – rough cut v1"    # check the last snapshot against it

vit timelines                       # which timelines have snapshots
vit diff --timeline "Promo – rough cut v1"        # disk vs last snapshot
vit diff HEAD~3 --timeline "Promo – rough cut v1" # disk vs an older commit
```

Reading the record back, cheaply:

```bash
vit summary "Promo – rough cut v1"            # one line per clip
vit summary "Promo – rough cut v1" a1b2c3d    # as it was at that commit
vit log --timeline "Promo – rough cut v1"     # one line per change, with domains
```

`-C <dir>` or `$VIT_PROJECT_DIR` selects the vit project when the working
directory is somewhere else.

## Result

With `--json`:

```json
{
  "timeline": "Promo – rough cut v1",
  "key": "5f0c…",
  "commit": "a1b2c3d",
  "changed": true,
  "domains_changed": ["cuts", "markers"],
  "diff": "  CUTS:\n  ~ Trimmed 'Interview_A' end: …",
  "issues": [],
  "journal": "journal/20261118T172501Z-tighten-trims-on-v1.json"
}
```

- `domains_changed` is the scope check. A task that was only meant to change
  audio levels should come back as `["audio"]`.
- `commit` is `null` when nothing was committed. A journal entry is committed
  even if the timeline itself didn't change (`changed: false`), so a script
  that ran and did nothing is still on record.
- `issues` comes from the validator (overlapping clips, orphaned references),
  from the project's rules (see Rules), and from the lock check (see Marks).
- `changes` is the diff as data: one object per change, with `domain`, `kind`
  (added / removed / changed), `tracks`, `start` and `end` (absolute timeline
  frames), `name`, and `what` (position, source, transform, speed, color,
  level, lock, grade, …). It is capped like the diff; `changes_total` is the
  full count.
- `scope` is there when `--expect` was given (see Scope).
- `locks_read` is `false` when the timeline isn't the one open in Resolve
  (see Marks).

By default only the first 20 lines of the diff are returned, with per-domain
counts in `counts` (`{"cuts": {"added": 2, "removed": 0, "changed": 1}}`),
the full length in `diff_lines`, and `diff_truncated`. `--max-lines N` changes
the cap; `--full` removes it.

A snapshot commits only its own files. Anything else staged in the repo is
left staged.

## The pattern for an assistant

1. `vit snapshot -m "before: <task>"`
2. Make the change (RavenSeek `make_timeline`, a Resolve `run_script`, …).
3. `vit snapshot -m "<what and why>" --journal <the call> --expect <what it was meant to touch> --json`
4. If `scope.ok` is false (exit code 3), stop and report `scope.violations`.
   Report anything in `issues` too.

An orchestrating script can run this without reading a diff at all, which is
the point when the thing making the change is a small model.

## Marks: clip colours and track locks

Editors mark things with clip colours ("orange means replace this") and
protect things with track locks. Audit snapshots record both, so the record
shows what was marked, when it was resolved, and what must not be touched.

- Every clip's colour is in `cuts.json` / `audio.json` as `clip_color`, every
  track's name as `name` and its lock as `locked`. Audio clips also get their
  `name`, so a report can say which clip.
- `vit diff` says `~ Marked 'C6360.MP4' on V2 at 01:00:22:10 Orange`,
  `~ Cleared colour of …`, `~ A2 locked`.
- `vit summary` shows `[Orange]` after a clip and `(locked)` after a track.
- A change on a track that was locked in the previous snapshot is reported:
  as a `[WARN] locked_track` issue always, and as a scope failure when
  `--expect` is used (unless the expectation says `"allow_locked": true`,
  for when the editor asked for exactly that).

Resolve only reports track locks for the timeline that is open. Asked about
any other timeline it says every track is unlocked. A snapshot of a timeline
that isn't open (`--timeline NAME`) therefore keeps the locks from that
timeline's last snapshot and returns `locks_read: false`. Clip colours and
track names are read correctly either way.

The branch/merge workflow doesn't record marks: its restore doesn't put them
back.

## Title text

A Fusion title is rarely one line: a lower third has a name and a role, an end
card a headline, a button and a phone number. Audit snapshots record every
text field of every clip that has a Fusion composition, so a change to any
line shows up, not only to the first.

- Each such clip gets `texts` in `cuts.json`: one entry per Text+ (or Text3D)
  tool, with the tool's name, its `text`, and its `font`, `style` and `size`,
  sorted by tool name. Tools inside a title template's group are included. A
  clip with more than one composition gets `comp` on each entry.
- `vit diff` names the field:
  `~ Text of 'Lower Third' on V3 at 01:00:01:00: Role "DESIGN CONSULTANT" → "SENIOR DESIGN CONSULTANT"`,
  and likewise `Name font …`, `Name size …`, `added text field …`,
  `removed text field …`. A line break in the text is shown as ` / `.
- `vit summary` shows every line: `[title: "JANE DOE" | "DESIGN CONSULTANT"]`.
- In a change list (`--expect`, the MCP reply) a title whose words, font or
  size changed is one change with `what: ["text"]` on the title's track, so
  a typo introduced on V3 fails a scope of `{"tracks": ["V2"]}`.

Only Fusion titles can be read: Text+ and the templates under Titles >
Fusion Titles. Resolve's own Text, Scroll and basic lower-third titles have
no Fusion composition and the scripting API doesn't expose their text; they
are recorded as a title with a place and a length, and `vit summary` shows
`[title]` with nothing after it. Some templates hold the same line twice (a
text tool and a linked copy used as a mask); both are listed, and both show
in the diff when the line changes.

Fields are matched by tool name, so renaming a tool in Fusion reads as one
field removed and one added. A value driven by keyframes or an expression is
recorded as it stands at the composition's current time. The first snapshot
after upgrading adds `texts` to titles recorded before; that is not reported
as a change.

The branch/merge workflow keeps `text_properties` (the first text field) and
the title's `.comp` file, which is what its restore uses.

## Rules

`rules.json` at the top of the record folder holds the editor's standing
rules. Every snapshot checks the timeline against them and returns what it
finds in `issues`; nothing is checked until the file exists. `vit rules
--init` writes a starter, and the file is committed with the snapshots, so
the rules have a history too.

```json
{
  "default": {
    "min_clip": {"tracks": ["V2"], "seconds": 3.0},
    "no_repeats": {"tracks": ["V2"]},
    "no_video_only": {"video": "V1", "audio": "A1"},
    "no_gaps": {"tracks": ["V1", "V2"]},
    "ends_together": {"track": "A2", "tolerance_frames": 2},
    "duration": {"min_seconds": 120, "max_seconds": 180},
    "unresolved_colors": ["Orange", "Lime"],
    "banned": [{"name": "C9912.MP4", "reason": "third-party logo"}]
  },
  "timelines": {
    "*Promo*": {"duration": {"max_seconds": 30}},
    "*_9x16": {"min_clip": null}
  }
}
```

| Rule | Flags |
|---|---|
| `min_clip` | A clip on the listed tracks shorter than `seconds` (or `frames`) |
| `no_repeats` | The same source clip used twice on the listed tracks. `"by": "range"` only flags overlapping parts of it |
| `no_video_only` | A clip on `video` with no clip at the same place on `audio`: picture with no sound |
| `no_gaps` | A stretch with no picture on any of the listed tracks |
| `ends_together` | The audio `track` (the music) ending before or after the picture, beyond `tolerance_frames` |
| `duration` | The timeline running under `min_seconds` or over `max_seconds` |
| `unresolved_colors` | Clips still carrying a review colour (a warning) |
| `banned` | A clip by `name` (wildcards allowed), optionally only a `source` range `[in, out]` of it, with a `reason` |

`default` applies to every timeline. Each `timelines` entry whose pattern
matches the timeline's name or key is laid over it, in file order, and `null`
switches a rule off. Any rule can carry `"severity": "warning"`. An unknown
rule name is an error, reported in `issues`, so a typo can't silently disable
a rule.

`vit rules [timeline]` runs the same checks on the last snapshot without
taking a new one. `--strict` (on `rules` and on `snapshot`) exits with code 4
when a rule or the validator reports an error.

## Scope

`--expect` states what a change was meant to touch. The snapshot is taken and
committed either way, because it is the record of what happened; the verdict
comes back as `scope`, and the CLI exits with code 3 when it fails.

```json
{"domains": ["cuts"], "tracks": ["V2"], "range": [670, 783], "max_changes": 2}
```

| Key | Meaning |
|---|---|
| `domains` | Only these domains may change |
| `tracks` | Only these tracks may change |
| `untouched_tracks` | These tracks must not change |
| `range` | `[start, end]`: every change must lie inside it. Numbers are frames from the timeline's start; strings are timecodes |
| `max_changes` | At most this many changes |
| `allow_locked` | `true` permits changes on locked tracks |

All keys are optional and an unknown key is an error. Markers and metadata
have no track, so `tracks` doesn't restrict them; `domains` does.

```json
"scope": {
  "ok": false,
  "changes": 3,
  "outside": 1,
  "violations": [
    "changed song.wav on A2 at 01:00:00:00 (level): audio was not meant to change; not on V2; that track is locked"
  ]
}
```

Each change that went out of bounds gets one line saying every way it did.
Replacing a clip counts as two changes (one removed, one added); the grade
record that comes and goes with a clip is not counted separately. The first
snapshot of a timeline has nothing to compare with, and returns `"ok": null`.
The expectation and its verdict are stored in the journal entry.

## MCP server

`vit mcp -C <record folder>` serves the same thing to an assistant over MCP
(stdin/stdout, standard library only). It creates the record folder if it
doesn't exist yet.

| Tool | Does |
|---|---|
| `snapshot` | Record a timeline from Resolve; returns the commit, domains changed with counts, the first diff lines, `scope: ok` or `scope: FAILED` when `expect` was given, and one `issue:` line per rule or validator finding, as plain text. Takes `message`, and optionally `timeline`, `journal`, `links`, `expect`, `color`, `max_lines` |
| `summary` | One line per clip from the last snapshot; `ref` for an older one |
| `history` | One line per change, newest first |
| `diff` | Changes between a commit (`ref`) and the last snapshot |
| `timelines` | Which timelines have snapshots |

`timeline` can be left out of `summary`, `history` and `diff` when only one
timeline has snapshots. Only `snapshot` talks to Resolve, and it only reads.

`vit setup [folder]` creates the record folder, checks the connection to
Resolve, and prints the `.mcp.json` entry with this machine's paths filled in:

```json
"vit": {
  "type": "stdio",
  "command": "/Users/you/.vit/venv/bin/python",
  "args": ["-m", "vit", "mcp", "-C", "/Users/you/.vit/record"]
}
```

`--mcp-json <file>` merges it into an existing config together with entries
for DaVinci Resolve, RavenSeek and RavenWriter. The file is backed up as
`<file>.before-vit`, and entries that are already there are left alone.
RavenWriter's path isn't known to vit: copy it from RavenWriter > Settings >
AI > Claude > Copy settings. `templates/mcp.<platform>.json` holds the same
config with placeholders.

One record folder can hold every Resolve project: timelines are filed by
their unique ID. Two timelines with the same name in different projects have
to be told apart by key (see `timelines`).

## Using it as memory

The JSON files are for git and for tools. An assistant should not read them:
on a 100-clip test timeline they come to about 120 KB, against about 6.5 KB
for `vit summary`. A session can pick up where the last one stopped with:

1. `vit snapshot -m "session start"`: if the editor changed anything by hand
   since the last snapshot, the diff says exactly what.
2. `vit log --timeline <name>`: what was done, in order.
3. `vit summary <name>`: what the cut is now.

```
Promo – rough cut v1 — 24 fps, 4 video clips, 01:00:00:00–01:00:52:00, 4 audio clips, 1 markers
V1
  01:00:00:00–01:00:12:00  SERVICE 3 INTERVIEW.MP4  src 2400–2688  ← scene 1 line 2
  01:00:12:00–01:00:30:00  SERVICE 3 INTERVIEW.MP4  src 3100–3532  ← scene 1 line 5
V2
  01:00:12:12–01:00:15:00  B014_closet_measure.mov  src 24–84  speed 50%
A1  4 clips
MARKERS
  01:00:12:00  Blue  "Covers the jump cut": check the boat isn't too early
```

## Links

`--links` ties clips on the timeline to things other tools know them by: a
script scene and line, a search tool's clip id, a note. It takes a JSON list.
Each entry says which footage it is about and carries whatever is worth
keeping:

```json
[
  {"path": "/Volumes/Media/SERVICE 3 INTERVIEW.MP4",
   "frames": {"in": 2400, "out": 2688},
   "clip_id": "a_7c1e", "ref": "scene 1 line 2", "speaker": "Dana"}
]
```

- Locating keys: `path` (or `file`, the bare file name), and `frames`
  `{in, out}` or `start_seconds`/`end_seconds` (with `fps` if the clip's rate
  differs from the timeline's). These are used for matching and not stored.
- Everything else is stored as given. `ref` is the one key vit itself uses:
  `vit summary` prints it after the clip.
- An entry is matched to the clip from the same file whose source range
  overlaps it most, so handles and later trims don't break it.
- The result reports `links: {given, matched, unmatched}`; `unmatched` holds
  the positions of entries that found no clip.

Links are kept in `timelines/<key>/links.json`, keyed by clip ID. They carry
over from one snapshot to the next without being passed again, and a clip that
leaves the timeline takes its link with it (git still has it).

## Layout

```
timelines/
  index.json              # key -> {name, project}
  <key>/
    timeline/             # cuts.json, color.json, audio.json, effects.json,
                          # markers.json, metadata.json, grades/
    assets/manifest.json  # media ref -> original_path, codec, …
    links.json            # clip id -> outside references (see Links)
journal/
  <UTC time>-<slug>.json  # {time, message, timeline, timeline_key, entry}
                          # plus {expect, scope} when --expect was given
rules.json                # the editor's rules (see Rules); optional
```

`<key>` is the timeline's unique ID in Resolve, so renaming a timeline keeps
its history. `manifest.json` keeps each source's `original_path`, which is the
join to any other tool that knows footage by path.

## What a snapshot does not see

The record is only as wide as the serializer. Not captured: effects and
transitions (`effects.json` is always empty), audio fades and EQ, keyframes,
speed ramps, clip markers (timeline markers are), whether a track is enabled
or muted, the inside of a Fusion title other than its text fields (colours,
layout, animation), the text of Resolve's basic (non-Fusion) titles, Media
Pool changes, project settings, and renders. The journal covers intent for those; a snapshot can't
confirm the result.

This is a record, not a rollback. To be able to go back, duplicate the
timeline in Resolve (or export a `.drp`) before changing it.
