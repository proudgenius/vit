"""What changed between two snapshots, as data, and whether it stayed in scope.

`vit diff` is for people. An orchestrating script (or a small model that
can't be trusted to read a diff) needs the same information as a list, and
needs one question answered mechanically: did the change stay inside what
was asked for?

    changes = list_changes(old_files, new_files)
    result = check_expect(changes, {"tracks": ["V2"], "range": [670, 783]},
                          new_files["metadata"], old_files)
    result["ok"]            # False: stop and report
    result["violations"]    # why, one line each

Frames in a change are absolute timeline frames, like the clip frames in
cuts.json. Frames in an expectation count from the start of the timeline
(0 = first frame), or are timecode strings.
"""

from typing import Dict, List, Optional

from .differ import _frames_to_timecode, _timecode_base, item_texts, text_changes

# Fields of a video item, grouped by what an editor would call the change
_CUT_FIELDS = (
    ("position", ("record_start_frame", "record_end_frame")),
    ("source", ("source_start_frame", "source_end_frame", "media_ref")),
    ("track", ("track_index",)),
    ("transform", ("transform", "composite_mode", "dynamic_zoom_ease")),
    ("speed", ("speed",)),
    ("enabled", ("clip_enabled",)),
    ("color", ("clip_color",)),
    ("name", ("name",)),
    ("text", ("text_properties", "fusion_comp_file", "generator_name", "item_type")),
)
_AUDIO_FIELDS = (
    ("position", ("start_frame", "end_frame")),
    ("source", ("media_ref",)),
    ("level", ("volume", "pan")),
    ("speed", ("speed",)),
    ("color", ("clip_color",)),
)

EXPECT_KEYS = {"domains", "tracks", "untouched_tracks", "range", "max_changes",
               "allow_locked"}


class ScopeError(ValueError):
    """Raised when an expectation can't be understood."""
    pass


def _what_changed(old: dict, new: dict, groups) -> List[str]:
    return [label for label, keys in groups
            if any(old.get(k) != new.get(k) for k in keys)]


def _video_items(cuts: dict) -> Dict[str, dict]:
    return {i["id"]: i for t in cuts.get("video_tracks", []) for i in t.get("items", [])}


def _audio_items(audio: dict) -> Dict[str, dict]:
    items = {}
    for track in audio.get("audio_tracks", []):
        for i in track.get("items", []):
            items[i["id"]] = dict(i, _track=track.get("index"),
                                  _label=i.get("name") or f"audio clip {i['id']}")
    return items


def _start_offset(meta: dict) -> int:
    """Absolute frame number of the timeline's first frame."""
    fps = float(meta.get("frame_rate") or 24.0)
    try:
        hh, mm, ss, ff = (int(p) for p in
                          str(meta.get("start_timecode", "")).replace(";", ":").split(":"))
    except ValueError:
        return 0
    return (hh * 3600 + mm * 60 + ss) * _timecode_base(fps) + ff


def _track_changes(old_tracks: list, new_tracks: list, prefix: str, domain: str) -> List[dict]:
    out = []
    before = {t.get("index"): t for t in old_tracks}
    for track in new_tracks:
        old = before.get(track.get("index"))
        if old is None:
            continue
        what = []
        if bool(old.get("locked")) != bool(track.get("locked")):
            what.append("lock")
        if old.get("name") and track.get("name") and old["name"] != track["name"]:
            what.append("track_name")
        if what:
            out.append({"domain": domain, "kind": "changed",
                        "tracks": [f"{prefix}{track.get('index')}"],
                        "start": None, "end": None, "id": None,
                        "name": f"{prefix}{track.get('index')}", "what": what})
    return out


def list_changes(old_files: Dict[str, dict], new_files: Dict[str, dict]) -> List[dict]:
    """Every change between two sets of domain files, one dict each.

    Keys: domain, kind (added / removed / changed), tracks (["V2"]; both when
    a clip moved track; [] for markers and metadata), start and end (absolute
    timeline frames covering where the item was and is; None if it has no
    place), id, name, what (which aspects changed: position, source, track,
    transform, speed, enabled, color, name, text, level, lock, grade, ...).
    """
    changes: List[dict] = []
    old_cuts, new_cuts = old_files.get("cuts", {}), new_files.get("cuts", {})
    old_v, new_v = _video_items(old_cuts), _video_items(new_cuts)

    changes += _track_changes(old_cuts.get("video_tracks", []),
                              new_cuts.get("video_tracks", []), "V", "cuts")
    for item_id, item in new_v.items():
        old = old_v.get(item_id)
        if old is None:
            changes.append({"domain": "cuts", "kind": "added",
                            "tracks": [f"V{item['track_index']}"],
                            "start": item["record_start_frame"], "end": item["record_end_frame"],
                            "id": item_id, "name": item.get("name", ""), "what": ["clip"]})
            continue
        what = _what_changed(old, item, _CUT_FIELDS)
        if "text" not in what and text_changes(item_texts(old_cuts, old),
                                               item_texts(new_cuts, item)):
            what.append("text")
        if what:
            tracks = [f"V{old['track_index']}"]
            if item["track_index"] != old["track_index"]:
                tracks.append(f"V{item['track_index']}")
            changes.append({"domain": "cuts", "kind": "changed", "tracks": tracks,
                            "start": min(old["record_start_frame"], item["record_start_frame"]),
                            "end": max(old["record_end_frame"], item["record_end_frame"]),
                            "id": item_id, "name": item.get("name", ""), "what": what})
    for item_id, old in old_v.items():
        if item_id not in new_v:
            changes.append({"domain": "cuts", "kind": "removed",
                            "tracks": [f"V{old['track_index']}"],
                            "start": old["record_start_frame"], "end": old["record_end_frame"],
                            "id": item_id, "name": old.get("name", ""), "what": ["clip"]})

    old_audio, new_audio = old_files.get("audio", {}), new_files.get("audio", {})
    old_a, new_a = _audio_items(old_audio), _audio_items(new_audio)
    changes += _track_changes(old_audio.get("audio_tracks", []),
                              new_audio.get("audio_tracks", []), "A", "audio")
    for item_id, item in new_a.items():
        old = old_a.get(item_id)
        if old is None:
            changes.append({"domain": "audio", "kind": "added", "tracks": [f"A{item['_track']}"],
                            "start": item["start_frame"], "end": item["end_frame"],
                            "id": item_id, "name": item["_label"], "what": ["clip"]})
            continue
        what = _what_changed(old, item, _AUDIO_FIELDS)
        # A clip with no recorded name was snapshotted before names were kept
        if old.get("name") and old.get("name") != item.get("name"):
            what.append("name")
        tracks = [f"A{old['_track']}"]
        if item["_track"] != old["_track"]:
            tracks.append(f"A{item['_track']}")
            what.append("track")
        if what:
            changes.append({"domain": "audio", "kind": "changed", "tracks": tracks,
                            "start": min(old["start_frame"], item["start_frame"]),
                            "end": max(old["end_frame"], item["end_frame"]),
                            "id": item_id, "name": item["_label"], "what": what})
    for item_id, old in old_a.items():
        if item_id not in new_a:
            changes.append({"domain": "audio", "kind": "removed", "tracks": [f"A{old['_track']}"],
                            "start": old["start_frame"], "end": old["end_frame"],
                            "id": item_id, "name": old["_label"], "what": ["clip"]})

    old_g = old_files.get("color", {}).get("grades", {})
    new_g = new_files.get("color", {}).get("grades", {})
    for item_id in sorted(set(old_g) | set(new_g)):
        if old_g.get(item_id) == new_g.get(item_id):
            continue
        clip = new_v.get(item_id) or old_v.get(item_id) or {}
        kind = "added" if item_id not in old_g else "removed" if item_id not in new_g else "changed"
        # A grade record that comes or goes with its clip is the same change
        # as the clip, already listed under cuts; it is not a colour change
        if (kind == "added" and item_id not in old_v) or \
                (kind == "removed" and item_id not in new_v):
            continue
        changes.append({"domain": "color", "kind": kind,
                        "tracks": [f"V{clip['track_index']}"] if clip else [],
                        "start": clip.get("record_start_frame"), "end": clip.get("record_end_frame"),
                        "id": item_id, "name": clip.get("name", item_id), "what": ["grade"]})

    # Marker frames count from the timeline's start; make them absolute
    offset = _start_offset(new_files.get("metadata", {}) or old_files.get("metadata", {}))
    old_m = {m["frame"]: m for m in old_files.get("markers", {}).get("markers", [])}
    new_m = {m["frame"]: m for m in new_files.get("markers", {}).get("markers", [])}
    for frame in sorted(set(old_m) | set(new_m)):
        if old_m.get(frame) == new_m.get(frame):
            continue
        marker = new_m.get(frame) or old_m[frame]
        kind = "added" if frame not in old_m else "removed" if frame not in new_m else "changed"
        changes.append({"domain": "markers", "kind": kind, "tracks": [],
                        "start": offset + frame,
                        "end": offset + frame + int(marker.get("duration") or 1),
                        "id": None, "name": marker.get("name", ""), "what": ["marker"]})

    old_meta, new_meta = old_files.get("metadata", {}), new_files.get("metadata", {})
    keys = [k for k in sorted(set(old_meta) | set(new_meta)) if old_meta.get(k) != new_meta.get(k)]
    if keys and old_meta:
        changes.append({"domain": "metadata", "kind": "changed", "tracks": [],
                        "start": None, "end": None, "id": None, "name": "metadata", "what": keys})
    return changes


def locked_tracks(files: Dict[str, dict]) -> List[str]:
    """Tracks recorded as locked in a set of domain files: ["A2", "V4"]."""
    locked = [f"V{t.get('index')}" for t in files.get("cuts", {}).get("video_tracks", [])
              if t.get("locked")]
    locked += [f"A{t.get('index')}" for t in files.get("audio", {}).get("audio_tracks", [])
               if t.get("locked")]
    return locked


def locked_track_changes(changes: List[dict], old_files: Dict[str, dict]) -> List[dict]:
    """Changes that touched a track which was locked in the previous snapshot.

    A lock is the editor saying "leave this alone". Unlocking is not counted;
    changing anything on the track while it was recorded as locked is.
    """
    locked = set(locked_tracks(old_files))
    return [c for c in changes
            if locked.intersection(c["tracks"]) and c["what"] != ["lock"]]


def _to_abs(value, offset: int, fps: float) -> int:
    if isinstance(value, bool) or value is None:
        raise ScopeError(f"Not a frame or a timecode: {value!r}")
    if isinstance(value, (int, float)):
        return offset + int(value)
    try:
        hh, mm, ss, ff = (int(p) for p in str(value).replace(";", ":").split(":"))
    except ValueError:
        raise ScopeError(f"Not a frame or a timecode: {value!r}")
    return (hh * 3600 + mm * 60 + ss) * _timecode_base(fps) + ff


def _describe(change: dict, fps: float) -> str:
    where = ",".join(change["tracks"]) or change["domain"]
    text = f"{change['kind']} {change['name'] or change['domain']!s} on {where}"
    if change["start"] is not None:
        text += f" at {_frames_to_timecode(change['start'], fps)}"
    if change["kind"] == "changed":
        text += f" ({', '.join(change['what'])})"
    return text


def check_expect(changes: List[dict], expect: Optional[dict], meta: dict,
                 old_files: Optional[Dict[str, dict]] = None) -> dict:
    """Compare what changed with what was meant to change.

    `expect` keys, all optional:
      domains           only these domains may change: ["cuts", "markers"]
      tracks            only these tracks may change: ["V2"]
      untouched_tracks  these tracks must not change: ["V1", "A1", "A2"]
      range             [start, end]: every change must lie inside it. Numbers
                        are frames from the start of the timeline; strings are
                        timecodes.
      max_changes       at most this many changes
      allow_locked      true to permit changes on tracks that were locked in
                        the previous snapshot (refused by default)

    Markers and metadata have no track, so `tracks` doesn't restrict them;
    use `domains` for that.

    Returns {"ok": bool, "violations": [str], "changes": int, "outside": int}:
    one violation line per change that went out of bounds, saying every way
    it did, and `outside` counting those changes. With no previous snapshot
    to compare against, ok is None.
    """
    expect = expect or {}
    if not isinstance(expect, dict):
        raise ScopeError("An expectation is an object, e.g. {\"tracks\": [\"V2\"]}.")
    unknown = sorted(set(expect) - EXPECT_KEYS)
    if unknown:
        raise ScopeError(f"Unknown expectation key(s): {', '.join(unknown)}. "
                         f"Known: {', '.join(sorted(EXPECT_KEYS))}.")
    fps = float(meta.get("frame_rate") or 24.0)

    if old_files is not None and not old_files.get("metadata"):
        return {"ok": None, "violations": [], "changes": len(changes), "outside": 0,
                "note": "First snapshot of this timeline: nothing to compare with."}

    # Why each change is out of bounds, keyed by its position in `changes`,
    # so one stray change is reported once however many expectations it breaks
    reasons: Dict[int, List[str]] = {}

    def flag(index: int, why: str) -> None:
        reasons.setdefault(index, [])
        if why not in reasons[index]:
            reasons[index].append(why)

    def upper(values, key):
        if not isinstance(values, list):
            raise ScopeError(f"'{key}' is a list, e.g. [\"V2\"].")
        return {str(v).upper() for v in values}

    if "domains" in expect:
        if not isinstance(expect["domains"], list):
            raise ScopeError("'domains' is a list, e.g. [\"cuts\"].")
        allowed = {str(d).lower() for d in expect["domains"]}
        for n, c in enumerate(changes):
            if c["domain"] not in allowed:
                flag(n, f"{c['domain']} was not meant to change")

    if "tracks" in expect:
        allowed_t = upper(expect["tracks"], "tracks")
        for n, c in enumerate(changes):
            if any(t not in allowed_t for t in c["tracks"]):
                flag(n, f"not on {', '.join(sorted(allowed_t)) or 'any track'}")

    if "untouched_tracks" in expect:
        frozen = upper(expect["untouched_tracks"], "untouched_tracks")
        for n, c in enumerate(changes):
            if frozen.intersection(c["tracks"]):
                flag(n, "that track was to be left alone")

    if "range" in expect:
        rng = expect["range"]
        if not isinstance(rng, list) or len(rng) != 2:
            raise ScopeError("'range' is [start, end].")
        offset = _start_offset(meta)
        lo, hi = _to_abs(rng[0], offset, fps), _to_abs(rng[1], offset, fps)
        if hi < lo:
            raise ScopeError("'range' ends before it starts.")
        for n, c in enumerate(changes):
            if c["start"] is not None and (c["start"] < lo or c["end"] > hi):
                flag(n, f"outside {_frames_to_timecode(lo, fps)}–{_frames_to_timecode(hi, fps)}")

    if old_files is not None and not expect.get("allow_locked"):
        for c in locked_track_changes(changes, old_files):
            flag(changes.index(c), "that track is locked")

    violations = [f"{_describe(changes[n], fps)}: {'; '.join(reasons[n])}"
                  for n in sorted(reasons)]

    if "max_changes" in expect:
        try:
            limit = int(expect["max_changes"])
        except (TypeError, ValueError):
            raise ScopeError("'max_changes' is a number.")
        if len(changes) > limit:
            violations.append(f"{len(changes)} changes; expected at most {limit}")

    return {"ok": not violations, "violations": violations,
            "changes": len(changes), "outside": len(reasons)}
