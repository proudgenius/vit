"""Project rules: an editor's standing rules, checked on every snapshot.

The validator (validator.py) catches a timeline that is broken: orphaned
references, overlapping clips. Rules catch a timeline that is fine by
Resolve's lights but wrong by the editor's: a two-second cutaway, the same
shot twice, picture with no sound under it, music that runs past the end.

Rules live in `rules.json` at the top of the vit project, next to
`timelines/`. Nothing is checked until that file exists (`vit rules --init`
writes a starter). Shape:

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

`default` applies to every timeline. Each `timelines` entry whose pattern
matches the timeline's name (shell wildcards) or key is laid over it, in
file order; `null` switches a rule off. A file with neither `default` nor
`timelines` is read as one rule set for everything.

Every rule may carry `"severity": "warning"`; the default is "error".
`unresolved_colors` defaults to "warning".
"""

import fnmatch
import os
from typing import Dict, List, Optional, Tuple

from .differ import _frames_to_timecode
from .json_writer import read_json
from .validator import ValidationIssue

RULES_FILE = "rules.json"

KNOWN_RULES = ("min_clip", "no_repeats", "no_video_only", "no_gaps",
               "ends_together", "duration", "unresolved_colors", "banned")

STARTER = {
    "default": {
        "min_clip": {"tracks": ["V2"], "seconds": 3.0},
        "no_repeats": {"tracks": ["V2"]},
        "no_video_only": {"video": "V1", "audio": "A1"},
        "no_gaps": {"tracks": ["V1", "V2"]},
        "ends_together": {"track": "A2", "tolerance_frames": 2},
        "unresolved_colors": ["Orange", "Lime"],
        "banned": [],
    },
    "timelines": {},
}


class RulesError(ValueError):
    """Raised when rules.json can't be understood."""
    pass


def rules_path(project_dir: str) -> str:
    return os.path.join(project_dir, RULES_FILE)


def load_rules(project_dir: str, timeline_name: str = "", key: str = "") -> Optional[dict]:
    """The rule set for one timeline, or None when the project has no rules.json."""
    path = rules_path(project_dir)
    if not os.path.isfile(path):
        return None
    data = read_json(path)
    if not isinstance(data, dict):
        raise RulesError(f"{RULES_FILE} must hold an object.")
    if "default" not in data and "timelines" not in data:
        rules = dict(data)
    else:
        rules = dict(data.get("default") or {})
        overrides = data.get("timelines") or {}
        if not isinstance(overrides, dict):
            raise RulesError(f"'timelines' in {RULES_FILE} must be an object.")
        for pattern, extra in overrides.items():
            if pattern == key or fnmatch.fnmatchcase(timeline_name, pattern):
                if not isinstance(extra, dict):
                    raise RulesError(f"Rules for '{pattern}' must be an object.")
                rules.update(extra)
    unknown = sorted(k for k in rules if k not in KNOWN_RULES)
    if unknown:
        raise RulesError(f"Unknown rule(s) in {RULES_FILE}: {', '.join(unknown)}. "
                         f"Known: {', '.join(KNOWN_RULES)}.")
    # null (or false) switches a rule off
    return {k: v for k, v in rules.items() if v not in (None, False)}


# --- helpers -------------------------------------------------------------

def _track_number(label, kind: str) -> int:
    """'V2' or 2 -> 2. `kind` is 'V' or 'A'."""
    text = str(label).strip().upper()
    if text.startswith(kind):
        text = text[1:]
    try:
        return int(text)
    except ValueError:
        raise RulesError(f"Not a track: {label!r} (expected e.g. '{kind}2').")


def _video(cuts: dict, tracks=None) -> List[dict]:
    wanted = None if tracks is None else {_track_number(t, "V") for t in tracks}
    return [i for t in cuts.get("video_tracks", [])
            if wanted is None or t.get("index") in wanted
            for i in t.get("items", [])]


def _audio(audio: dict, track) -> List[dict]:
    n = _track_number(track, "A")
    return [i for t in audio.get("audio_tracks", []) if t.get("index") == n
            for i in t.get("items", [])]


def _is_media(item: dict) -> bool:
    return item.get("item_type", "media") == "media"


def _issue(rule_id: str, rule, default_severity: str, message: str, **details) -> ValidationIssue:
    severity = default_severity
    if isinstance(rule, dict) and rule.get("severity") in ("error", "warning"):
        severity = rule["severity"]
    return ValidationIssue(severity=severity, category=f"rule:{rule_id}",
                           message=message, details=details)


def _need(rule, rule_id: str, *keys) -> None:
    if not isinstance(rule, dict):
        raise RulesError(f"Rule '{rule_id}' must be an object.")
    for k in keys:
        if k not in rule:
            raise RulesError(f"Rule '{rule_id}' needs '{k}'.")


# --- the rules -----------------------------------------------------------

def _min_clip(rule, cuts, audio, fps, tc) -> List[ValidationIssue]:
    _need(rule, "min_clip")
    if "frames" not in rule and "seconds" not in rule:
        raise RulesError("Rule 'min_clip' needs 'frames' or 'seconds'.")
    out = []
    for item in _video(cuts, rule.get("tracks")):
        length = item["record_end_frame"] - item["record_start_frame"]
        if "frames" in rule:
            short = length < int(rule["frames"])
            limit = f"{int(rule['frames'])} frames"
        else:
            short = length / fps + 1e-6 < float(rule["seconds"])
            limit = f"{float(rule['seconds']):g} s"
        if short:
            out.append(_issue("min_clip", rule, "error",
                              f"'{item.get('name', '')}' on V{item['track_index']} at "
                              f"{tc(item['record_start_frame'])} is {length} frames "
                              f"({length / fps:.2f} s); minimum is {limit}",
                              item_id=item.get("id"), frames=length))
    return out


def _no_repeats(rule, cuts, audio, fps, tc) -> List[ValidationIssue]:
    _need(rule, "no_repeats")
    by = rule.get("by", "clip")
    if by not in ("clip", "range"):
        raise RulesError("Rule 'no_repeats': 'by' is \"clip\" or \"range\".")
    groups: Dict[str, List[dict]] = {}
    for item in _video(cuts, rule.get("tracks")):
        if _is_media(item) and not str(item.get("media_ref", "")).startswith("sha256:unknown"):
            groups.setdefault(item["media_ref"], []).append(item)
    out = []
    for uses in groups.values():
        uses.sort(key=lambda i: i["record_start_frame"])
        if by == "range":
            clash = [b for n, a in enumerate(uses) for b in uses[n + 1:]
                     if min(a["source_end_frame"], b["source_end_frame"])
                     > max(a["source_start_frame"], b["source_start_frame"])]
            if not clash:
                continue
        elif len(uses) < 2:
            continue
        places = ", ".join(f"V{i['track_index']} {tc(i['record_start_frame'])}" for i in uses)
        what = "the same part of " if by == "range" else ""
        out.append(_issue("no_repeats", rule, "error",
                          f"{what}'{uses[0].get('name', '')}' is used {len(uses)} times: {places}",
                          item_ids=[i.get("id") for i in uses]))
    return out


def _no_video_only(rule, cuts, audio, fps, tc) -> List[ValidationIssue]:
    _need(rule, "no_video_only", "video", "audio")
    sound = {(i["start_frame"], i["end_frame"]) for i in _audio(audio, rule["audio"])}
    out = []
    for item in _video(cuts, [rule["video"]]):
        if not _is_media(item):
            continue
        if (item["record_start_frame"], item["record_end_frame"]) not in sound:
            length = item["record_end_frame"] - item["record_start_frame"]
            out.append(_issue("no_video_only", rule, "error",
                              f"'{item.get('name', '')}' on V{item['track_index']} at "
                              f"{tc(item['record_start_frame'])} ({length} frames) has no "
                              f"matching clip on {str(rule['audio']).upper()}",
                              item_id=item.get("id")))
    return out


def _no_gaps(rule, cuts, audio, fps, tc) -> List[ValidationIssue]:
    _need(rule, "no_gaps")
    spans = sorted((i["record_start_frame"], i["record_end_frame"])
                   for i in _video(cuts, rule.get("tracks"))
                   if i.get("clip_enabled", True))
    out = []
    if not spans:
        return out
    cursor = spans[0][0]
    for start, end in spans:
        if start > cursor:
            out.append(_issue("no_gaps", rule, "error",
                              f"no picture from {tc(cursor)} to {tc(start)} "
                              f"({start - cursor} frames)",
                              start=cursor, end=start))
        cursor = max(cursor, end)
    return out


def _ends_together(rule, cuts, audio, fps, tc) -> List[ValidationIssue]:
    _need(rule, "ends_together", "track")
    picture = [i["record_end_frame"] for i in _video(cuts, rule.get("picture_tracks"))]
    sound = [i["end_frame"] for i in _audio(audio, rule["track"])]
    if not picture or not sound:
        return []
    tolerance = int(rule.get("tolerance_frames", 0))
    delta = max(sound) - max(picture)
    if abs(delta) <= tolerance:
        return []
    label = str(rule["track"]).upper()
    how = "runs past" if delta > 0 else "stops before"
    return [_issue("ends_together", rule, "error",
                   f"{label} {how} the picture end by {abs(delta)} frames "
                   f"({label} ends {tc(max(sound))}, picture ends {tc(max(picture))})",
                   delta_frames=delta)]


def _duration(rule, cuts, audio, fps, tc) -> List[ValidationIssue]:
    _need(rule, "duration")
    items = _video(cuts)
    if not items:
        return []
    frames = max(i["record_end_frame"] for i in items) - min(i["record_start_frame"] for i in items)
    seconds = frames / fps
    out = []
    if "min_seconds" in rule and seconds + 1e-6 < float(rule["min_seconds"]):
        out.append(_issue("duration", rule, "error",
                          f"runs {seconds:.1f} s; minimum is {float(rule['min_seconds']):g} s",
                          seconds=round(seconds, 2)))
    if "max_seconds" in rule and seconds - 1e-6 > float(rule["max_seconds"]):
        out.append(_issue("duration", rule, "error",
                          f"runs {seconds:.1f} s; maximum is {float(rule['max_seconds']):g} s",
                          seconds=round(seconds, 2)))
    return out


def _unresolved_colors(rule, cuts, audio, fps, tc) -> List[ValidationIssue]:
    colors = rule.get("colors") if isinstance(rule, dict) else rule
    if not isinstance(colors, list):
        raise RulesError("Rule 'unresolved_colors' is a list of colour names.")
    wanted = {str(c).lower() for c in colors}
    out = []
    for item in _video(cuts):
        if str(item.get("clip_color", "")).lower() in wanted:
            out.append(_issue("unresolved_colors", rule, "warning",
                              f"'{item.get('name', '')}' on V{item['track_index']} at "
                              f"{tc(item['record_start_frame'])} is still marked "
                              f"{item['clip_color']}",
                              item_id=item.get("id"), color=item["clip_color"]))
    for track in audio.get("audio_tracks", []):
        for item in track.get("items", []):
            if str(item.get("clip_color", "")).lower() in wanted:
                out.append(_issue("unresolved_colors", rule, "warning",
                                  f"audio clip on A{track.get('index')} at "
                                  f"{tc(item['start_frame'])} is still marked {item['clip_color']}",
                                  item_id=item.get("id"), color=item["clip_color"]))
    return out


def _banned(rule, cuts, audio, fps, tc, manifest=None) -> List[ValidationIssue]:
    entries = rule.get("clips") if isinstance(rule, dict) else rule
    if not isinstance(entries, list):
        raise RulesError("Rule 'banned' is a list of {\"name\": ...} entries.")
    manifest = manifest or {}
    out = []
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("name"):
            raise RulesError("Each 'banned' entry needs a 'name' (wildcards allowed).")
        pattern = str(entry["name"]).lower()
        source = entry.get("source")
        if source is not None and (not isinstance(source, list) or len(source) != 2):
            raise RulesError("'source' in a 'banned' entry is [in, out] in source frames.")
        for item in _video(cuts, entry.get("tracks")):
            names = {str(item.get("name", "")).lower(),
                     str(manifest.get(item.get("media_ref"), {}).get("filename", "")).lower()}
            if not any(n and fnmatch.fnmatchcase(n, pattern) for n in names):
                continue
            if source and not (min(item["source_end_frame"], source[1])
                               > max(item["source_start_frame"], source[0])):
                continue
            why = f": {entry['reason']}" if entry.get("reason") else ""
            part = f" (source {source[0]}–{source[1]})" if source else ""
            out.append(_issue("banned", rule, "error",
                              f"'{item.get('name', '')}'{part} on V{item['track_index']} at "
                              f"{tc(item['record_start_frame'])} is banned{why}",
                              item_id=item.get("id")))
    return out


_CHECKS = {
    "min_clip": _min_clip,
    "no_repeats": _no_repeats,
    "no_video_only": _no_video_only,
    "no_gaps": _no_gaps,
    "ends_together": _ends_together,
    "duration": _duration,
    "unresolved_colors": _unresolved_colors,
}


def check_rules(timeline_root: str, rules: Optional[dict]) -> List[ValidationIssue]:
    """Run a rule set over the snapshot on disk in `timeline_root`.

    `timeline_root` is a folder holding `timeline/` and `assets/`: a vit
    project, or one timeline's folder under `timelines/`.
    """
    if not rules:
        return []
    cuts = read_json(os.path.join(timeline_root, "timeline", "cuts.json"))
    audio = read_json(os.path.join(timeline_root, "timeline", "audio.json"))
    meta = read_json(os.path.join(timeline_root, "timeline", "metadata.json"))
    manifest = read_json(os.path.join(timeline_root, "assets", "manifest.json")).get("assets", {})
    fps = float(meta.get("frame_rate") or 24.0)

    def tc(frame):
        return _frames_to_timecode(frame, fps)

    issues: List[ValidationIssue] = []
    for rule_id in KNOWN_RULES:
        if rule_id not in rules:
            continue
        rule = rules[rule_id]
        if rule_id == "banned":
            issues += _banned(rule, cuts, audio, fps, tc, manifest)
        else:
            issues += _CHECKS[rule_id](rule, cuts, audio, fps, tc)
    return issues


def write_starter(project_dir: str) -> Tuple[str, bool]:
    """Write a starter rules.json. Returns (path, written); never overwrites."""
    from .json_writer import _write_json

    path = rules_path(project_dir)
    if os.path.exists(path):
        return path, False
    _write_json(path, STARTER)
    return path, True
