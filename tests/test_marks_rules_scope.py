"""Tests for what an orchestrating script needs from a snapshot: the editor's
marks (clip colour, track locks), the project's rules, and a scope check."""

import json
import os

import pytest

from tests.mock_resolve import (
    MockMediaPoolItem,
    MockProject,
    MockTimeline,
    MockTimelineItem,
    create_test_timeline,
)
from vit.core import git_init
from vit.differ import _frames_to_timecode, diff_audio, diff_cuts
from vit.json_writer import read_json
from vit.rules import RulesError, check_rules, load_rules, write_starter
from vit.scope import ScopeError, check_expect, list_changes
from vit.serializer import serialize_timeline
from vit.snapshot import SnapshotError, snapshot, summarize_timeline, timeline_root


@pytest.fixture
def project_dir(tmp_path):
    d = str(tmp_path / "proj")
    git_init(d)
    return d


def _media(name, frames=6000):
    return MockMediaPoolItem(filepath=f"/Volumes/Media/{name}", frames=frames)


def _clip(name, start, end, src=0, media=None, color=""):
    return MockTimelineItem(name=name, start=start, end=end, left_offset=src,
                            media_pool_item=media or _media(name), clip_color=color)


def _edit():
    """A small real-shaped edit at 29.97: A-roll on V1/A1, B-roll on V2, music on A2.

    Frames are absolute, starting at 01:00:00:00 (108000), as Resolve reports them.
    """
    s = 108000
    aroll = _media("INTERVIEW.MP4")
    music = _media("song.wav")
    v1 = [_clip("INTERVIEW.MP4", s, s + 300, 2640, aroll),
          _clip("INTERVIEW.MP4", s + 300, s + 600, 3008, aroll)]
    a1 = [_clip("INTERVIEW.MP4", s, s + 300, 2640, aroll),
          _clip("INTERVIEW.MP4", s + 300, s + 600, 3008, aroll)]
    v2 = [_clip("C0001.MP4", s + 100, s + 200, 120),
          _clip("C0002.MP4", s + 200, s + 320, 480)]
    a2 = [_clip("song.wav", s, s + 600, 0, music)]
    timeline = MockTimeline(
        name="Service_Living_V02_16x9",
        video_tracks={1: v1, 2: v2}, audio_tracks={1: a1, 2: a2},
        settings={"timelineFrameRate": "29.97", "timelineResolutionWidth": "1920",
                  "timelineResolutionHeight": "1080"},
    )
    timeline.SetTrackName("video", 2, "B-roll")
    timeline.SetTrackName("audio", 2, "Music")
    return MockProject(name="Client", timeline=timeline), timeline


def _write_rules(project_dir, rules):
    with open(os.path.join(project_dir, "rules.json"), "w") as f:
        json.dump(rules, f)


# --- timecode ------------------------------------------------------------

def test_timecode_counts_in_the_rounded_rate():
    # 29.97 and 23.976 count 30 and 24 frames to the second, as Resolve's
    # non-drop-frame timecode does
    assert _frames_to_timecode(108000, 29.97) == "01:00:00:00"
    assert _frames_to_timecode(108000 + 45, 29.97) == "01:00:01:15"
    assert _frames_to_timecode(86400, 23.976) == "01:00:00:00"
    assert _frames_to_timecode(720, 24.0) == "00:00:30:00"


# --- marks: clip colour, track name, track lock --------------------------

def test_marks_are_left_out_of_the_branch_workflow(tmp_path):
    project, timeline = _edit()
    timeline.GetItemListInTrack("video", 2)[0].SetClipColor("Orange")
    timeline.SetTrackLock("audio", 2, True)
    serialize_timeline(timeline, project, str(tmp_path))
    text = json.dumps(read_json(str(tmp_path / "timeline" / "cuts.json")))
    text += json.dumps(read_json(str(tmp_path / "timeline" / "audio.json")))
    assert "clip_color" not in text and "locked" not in text and "B-roll" not in text


def test_snapshot_records_clip_colour_and_track_lock(project_dir):
    project, timeline = _edit()
    timeline.GetItemListInTrack("video", 2)[1].SetClipColor("Orange")
    timeline.SetTrackLock("audio", 2, True)
    key = snapshot(project_dir, timeline, project, "first")["key"]
    root = timeline_root(project_dir, key)
    cuts = read_json(os.path.join(root, "timeline", "cuts.json"))
    audio = read_json(os.path.join(root, "timeline", "audio.json"))
    v2 = cuts["video_tracks"][1]
    assert v2["name"] == "B-roll" and "locked" not in v2
    assert [i.get("clip_color") for i in v2["items"]] == [None, "Orange"]
    assert audio["audio_tracks"][1]["locked"] is True
    assert audio["audio_tracks"][1]["name"] == "Music"


def test_diff_says_what_the_editor_marked(project_dir):
    project, timeline = _edit()
    snapshot(project_dir, timeline, project, "first")
    broll = timeline.GetItemListInTrack("video", 2)
    broll[0].SetClipColor("Orange")
    timeline.SetTrackLock("audio", 2, True)
    result = snapshot(project_dir, timeline, project, "editor review")
    assert "~ Marked 'C0001.MP4' on V2 at 01:00:03:10 Orange" in result["diff"]
    assert "~ A2 locked" in result["diff"]
    assert result["domains_changed"] == ["cuts", "audio"]

    broll[0].SetClipColor("Tan")
    result = snapshot(project_dir, timeline, project, "swapped")
    assert "Tan (was Orange)" in result["diff"]
    broll[0].ClearClipColor()
    result = snapshot(project_dir, timeline, project, "cleared")
    assert "~ Cleared colour of 'C0001.MP4' on V2 at 01:00:03:10 (was Tan)" in result["diff"]


def test_diff_ignores_tracks_recorded_before_names_were_kept():
    old = {"video_tracks": [{"index": 1, "items": []}]}
    new = {"video_tracks": [{"index": 1, "items": [], "name": "A-roll"}]}
    assert diff_cuts(old, new) == []
    renamed = {"video_tracks": [{"index": 1, "items": [], "name": "Interview"}]}
    assert diff_cuts(new, renamed) == ["  ~ V1 renamed 'A-roll' → 'Interview'"]
    assert diff_audio({"audio_tracks": [{"index": 2, "items": [], "locked": True}]},
                      {"audio_tracks": [{"index": 2, "items": []}]}) == ["  ~ A2 unlocked"]


def test_summary_shows_marks(project_dir):
    project, timeline = _edit()
    timeline.GetItemListInTrack("video", 2)[1].SetClipColor("Orange")
    timeline.GetItemListInTrack("audio", 1)[0].SetClipColor("Orange")
    timeline.SetTrackLock("audio", 2, True)
    key = snapshot(project_dir, timeline, project, "first")["key"]
    lines = summarize_timeline(project_dir, key).splitlines()
    assert "V1" in lines and "V2 B-roll" in lines
    assert any(l.endswith("C0002.MP4  [Orange]  src 480–600") for l in lines)
    assert "A1  2 clips, 1 marked" in lines
    assert "A2 Music (locked)  1 clips" in lines


# --- rules ---------------------------------------------------------------

def _issues(project_dir, timeline, project, rules):
    key = snapshot(project_dir, timeline, project, "state", rules=False)["key"]
    return [str(i) for i in check_rules(timeline_root(project_dir, key), rules)]


def test_no_rules_file_means_no_rule_issues(project_dir):
    project, timeline = _edit()
    result = snapshot(project_dir, timeline, project, "first")
    assert result["rules"] == {"file": None, "issues": 0}
    assert load_rules(project_dir, "anything") is None


def test_min_clip_in_seconds_and_frames(project_dir):
    project, timeline = _edit()
    # 100 frames at 29.97 is 3.34 s, 120 is 4.0 s: both pass 3 s
    assert _issues(project_dir, timeline, project,
                   {"min_clip": {"tracks": ["V2"], "seconds": 3.0}}) == []
    out = _issues(project_dir, timeline, project,
                  {"min_clip": {"tracks": ["V2"], "frames": 110}})
    assert out == ["[ERROR] rule:min_clip: 'C0001.MP4' on V2 at 01:00:03:10 is 100 frames "
                   "(3.34 s); minimum is 110 frames"]
    # 90 frames at 29.97 is 3.003 s: exactly on a 3-second rule, it passes
    timeline.GetItemListInTrack("video", 2)[0]._end = 108000 + 190
    assert _issues(project_dir, timeline, project,
                   {"min_clip": {"tracks": ["V2"], "seconds": 3.0}}) == []


def test_no_repeats_by_clip_and_by_range(project_dir):
    project, timeline = _edit()
    b = timeline.GetItemListInTrack("video", 2)
    b.append(_clip("C0001.MP4", 108000 + 400, 108000 + 500, 2000, b[0].GetMediaPoolItem()))
    out = _issues(project_dir, timeline, project, {"no_repeats": {"tracks": ["V2"]}})
    assert out == ["[ERROR] rule:no_repeats: 'C0001.MP4' is used 2 times: "
                   "V2 01:00:03:10, V2 01:00:13:10"]
    # a different part of the clip is not a repeat when judged by range
    assert _issues(project_dir, timeline, project,
                   {"no_repeats": {"tracks": ["V2"], "by": "range"}}) == []
    # the two halves of the interview on V1 are not B-roll: tracks limits the rule
    assert len(_issues(project_dir, timeline, project, {"no_repeats": {}})) == 2


def test_picture_without_sound_is_flagged(project_dir):
    project, timeline = _edit()
    v1 = timeline.GetItemListInTrack("video", 1)
    v1.insert(0, _clip("INTERVIEW.MP4", 108000 - 27, 108000, 2613, v1[0].GetMediaPoolItem()))
    out = _issues(project_dir, timeline, project,
                  {"no_video_only": {"video": "V1", "audio": "A1"}})
    assert out == ["[ERROR] rule:no_video_only: 'INTERVIEW.MP4' on V1 at 00:59:59:03 "
                   "(27 frames) has no matching clip on A1"]


def test_gaps_in_the_picture(project_dir):
    project, timeline = _edit()
    timeline.GetItemListInTrack("video", 1)[1]._start = 108000 + 330
    # V2 covers 100-320, so the hole is 320-330
    out = _issues(project_dir, timeline, project, {"no_gaps": {"tracks": ["V1", "V2"]}})
    assert out == ["[ERROR] rule:no_gaps: no picture from 01:00:10:20 to 01:00:11:00 (10 frames)"]


def test_music_must_end_with_the_picture(project_dir):
    project, timeline = _edit()
    rule = {"ends_together": {"track": "A2", "tolerance_frames": 2}}
    assert _issues(project_dir, timeline, project, rule) == []
    timeline.GetItemListInTrack("audio", 2)[0]._end = 108000 + 691
    out = _issues(project_dir, timeline, project, rule)
    assert out == ["[ERROR] rule:ends_together: A2 runs past the picture end by 91 frames "
                   "(A2 ends 01:00:23:01, picture ends 01:00:20:00)"]


def test_duration_unresolved_colours_and_banned(project_dir):
    project, timeline = _edit()
    timeline.GetItemListInTrack("video", 2)[0].SetClipColor("Orange")
    out = _issues(project_dir, timeline, project, {
        "duration": {"min_seconds": 30, "severity": "warning"},
        "unresolved_colors": ["Orange", "Lime"],
        "banned": [{"name": "c0002*", "reason": "third-party logo"},
                   {"name": "C0001.MP4", "source": [5000, 5100]}],
    })
    assert out == [
        "[WARN] rule:duration: runs 20.0 s; minimum is 30 s",
        "[WARN] rule:unresolved_colors: 'C0001.MP4' on V2 at 01:00:03:10 is still marked Orange",
        "[ERROR] rule:banned: 'C0002.MP4' on V2 at 01:00:06:20 is banned: third-party logo",
    ]


def test_rules_file_defaults_and_per_timeline_overrides(project_dir):
    _write_rules(project_dir, {
        "default": {"min_clip": {"tracks": ["V2"], "seconds": 3.0},
                    "no_repeats": {"tracks": ["V2"]}},
        "timelines": {"*_9x16": {"min_clip": None},
                      "*Living*": {"duration": {"max_seconds": 10}}},
    })
    assert sorted(load_rules(project_dir, "Short_Affordability_V01_9x16")) == ["no_repeats"]
    assert sorted(load_rules(project_dir, "Service_Living_V02_16x9")) == [
        "duration", "min_clip", "no_repeats"]

    project, timeline = _edit()
    result = snapshot(project_dir, timeline, project, "first")
    assert result["rules"] == {"file": "rules.json", "issues": 1}
    assert "[ERROR] rule:duration: runs 20.0 s; maximum is 10 s" in result["issues"]
    # the rules file is part of the record
    assert os.path.exists(os.path.join(project_dir, "rules.json"))


def test_bad_rules_are_reported_not_swallowed(project_dir):
    _write_rules(project_dir, {"default": {"min_shot": {"seconds": 3}}})
    with pytest.raises(RulesError, match="Unknown rule"):
        load_rules(project_dir, "x")
    project, timeline = _edit()
    result = snapshot(project_dir, timeline, project, "first")
    assert any(i.startswith("[ERROR] rules: Unknown rule(s)") for i in result["issues"])
    assert result["commit"]          # the snapshot is still taken


def test_starter_rules_load_and_are_never_overwritten(project_dir):
    path, written = write_starter(project_dir)
    assert written and load_rules(project_dir, "x") is not None
    assert write_starter(project_dir) == (path, False)


# --- scope ---------------------------------------------------------------

def _swap(timeline, index=0, name="C0099.MP4"):
    """Replace one B-roll clip in place, the way a swap script does."""
    b = timeline.GetItemListInTrack("video", 2)
    old = b[index]
    b[index] = _clip(name, old.GetStart(), old.GetEnd(), 900, color="Tan")


def test_changes_are_listed_as_data(project_dir):
    project, timeline = _edit()
    snapshot(project_dir, timeline, project, "first")
    _swap(timeline)
    result = snapshot(project_dir, timeline, project, "swap first B-roll")
    kinds = sorted((c["kind"], c["name"], c["tracks"], c["start"] - 108000, c["end"] - 108000)
                   for c in result["changes"])
    assert kinds == [("added", "C0099.MP4", ["V2"], 100, 200),
                     ("removed", "C0001.MP4", ["V2"], 100, 200)]


def test_scope_ok_when_the_change_stays_where_it_was_meant_to(project_dir):
    project, timeline = _edit()
    snapshot(project_dir, timeline, project, "first")
    _swap(timeline)
    result = snapshot(project_dir, timeline, project, "swap",
                      expect={"domains": ["cuts"], "tracks": ["V2"],
                              "range": [100, 200], "max_changes": 2})
    assert result["scope"] == {"ok": True, "violations": [], "changes": 2, "outside": 0}


def test_scope_fails_on_wrong_track_range_and_count(project_dir):
    project, timeline = _edit()
    snapshot(project_dir, timeline, project, "first")
    _swap(timeline)
    timeline.GetItemListInTrack("video", 1)[1]._end = 108000 + 590      # A-roll trimmed too
    timeline.GetItemListInTrack("audio", 1)[1].SetProperty("Volume", -6.0)
    result = snapshot(project_dir, timeline, project, "swap",
                      expect={"domains": ["cuts"], "tracks": ["V2"],
                              "range": ["01:00:03:10", "01:00:06:20"], "max_changes": 2})
    scope = result["scope"]
    assert scope["ok"] is False and (scope["changes"], scope["outside"]) == (4, 2)
    # one line per stray change, saying every way it went out of bounds
    assert scope["violations"] == [
        "changed INTERVIEW.MP4 on V1 at 01:00:10:00 (position, source): "
        "not on V2; outside 01:00:03:10–01:00:06:20",
        "changed INTERVIEW.MP4 on A1 at 01:00:10:00 (level): "
        "audio was not meant to change; not on V2; outside 01:00:03:10–01:00:06:20",
        "4 changes; expected at most 2",
    ]
    assert result["commit"]          # recorded anyway: it is what happened


def test_a_locked_track_is_off_limits(project_dir):
    project, timeline = _edit()
    timeline.SetTrackLock("audio", 2, True)
    snapshot(project_dir, timeline, project, "editor locked the music")
    timeline.GetItemListInTrack("audio", 2)[0]._end = 108000 + 500
    result = snapshot(project_dir, timeline, project, "re-land music", expect={})
    assert result["scope"]["ok"] is False
    assert result["scope"]["violations"] == [
        "changed song.wav on A2 at 01:00:00:00 (position): that track is locked"]
    assert any(i.startswith("[WARN] locked_track: changed ") and "A2 was locked" in i
               for i in result["issues"])

    # with the editor's say-so it passes, and unlocking is never a violation
    timeline.GetItemListInTrack("audio", 2)[0]._end = 108000 + 600
    ok = snapshot(project_dir, timeline, project, "asked to", expect={"allow_locked": True})
    assert ok["scope"]["ok"] is True
    timeline.SetTrackLock("audio", 2, False)
    unlocked = snapshot(project_dir, timeline, project, "unlock", expect={})
    assert unlocked["scope"]["ok"] is True and "~ A2 unlocked" in unlocked["diff"]


def test_locks_are_kept_when_the_timeline_is_not_the_open_one(project_dir):
    # Resolve says every track of a timeline that isn't open is unlocked
    project, timeline = _edit()
    timeline.SetTrackLock("audio", 2, True)
    first = snapshot(project_dir, timeline, project, "editor locked the music")
    assert first["locks_read"] is True

    other = MockTimeline(name="Something else")
    project.GetMediaPool()._timelines.append(other)
    project.SetCurrentTimeline(other)
    timeline.SetTrackLock("audio", 2, False)        # what the API now reports
    timeline.GetItemListInTrack("video", 2)[0].SetClipColor("Orange")
    result = snapshot(project_dir, timeline, project, "from another timeline", expect={})
    assert result["locks_read"] is False
    assert "unlocked" not in result["diff"] and "Marked 'C0001.MP4'" in result["diff"]
    audio = read_json(os.path.join(timeline_root(project_dir, result["key"]),
                                   "timeline", "audio.json"))
    assert audio["audio_tracks"][1]["locked"] is True
    # and the lock still protects the track
    timeline.GetItemListInTrack("audio", 2)[0]._end = 108000 + 500
    again = snapshot(project_dir, timeline, project, "touch the music", expect={})
    assert again["scope"]["ok"] is False


def test_untouched_tracks_and_marks_count_as_changes(project_dir):
    project, timeline = _edit()
    snapshot(project_dir, timeline, project, "first")
    timeline.GetItemListInTrack("video", 1)[0].SetClipColor("Orange")
    result = snapshot(project_dir, timeline, project, "mark",
                      expect={"untouched_tracks": ["V1", "A1"]})
    assert result["scope"]["violations"] == [
        "changed INTERVIEW.MP4 on V1 at 01:00:00:00 (color): that track was to be left alone"]


def test_fields_added_by_an_upgrade_are_not_changes():
    # Records made before audio clip names and track names were kept gain
    # them on the next snapshot; that is not an edit
    meta = {"frame_rate": 24.0, "start_timecode": "01:00:00:00"}
    item = {"id": "a1", "media_ref": "m", "start_frame": 86400, "end_frame": 86500,
            "volume": 0.0, "pan": 0.0}
    old = {"metadata": meta, "audio": {"audio_tracks": [{"index": 1, "items": [item]}]}}
    new = {"metadata": meta, "audio": {"audio_tracks": [
        {"index": 1, "name": "Dialogue", "items": [dict(item, name="INTERVIEW.MP4")]}]}}
    assert list_changes(old, new) == []
    renamed = {"metadata": meta, "audio": {"audio_tracks": [
        {"index": 1, "name": "Dialogue", "items": [dict(item, name="OTHER.MP4")]}]}}
    assert [c["what"] for c in list_changes(new, renamed)] == [["name"]]


def test_first_snapshot_has_nothing_to_check(project_dir):
    project, timeline = _edit()
    result = snapshot(project_dir, timeline, project, "first", expect={"tracks": ["V2"]})
    assert result["scope"]["ok"] is None and "First snapshot" in result["scope"]["note"]


def test_expectation_is_journalled_with_its_verdict(project_dir):
    project, timeline = _edit()
    snapshot(project_dir, timeline, project, "first")
    _swap(timeline)
    result = snapshot(project_dir, timeline, project, "swap",
                      journal={"tool": "swap", "slot": 670}, expect={"tracks": ["V2"]})
    entry = read_json(os.path.join(project_dir, result["journal"]))
    assert entry["entry"] == {"tool": "swap", "slot": 670}
    assert entry["expect"] == {"tracks": ["V2"]} and entry["scope"]["ok"] is True
    # an expectation alone is still worth a journal entry
    again = snapshot(project_dir, timeline, project, "nothing done", expect={"tracks": ["V2"]})
    assert again["journal"] and again["scope"]["changes"] == 0


def test_malformed_expectations_fail_loudly(project_dir):
    project, timeline = _edit()
    with pytest.raises(SnapshotError, match="Unknown expectation key"):
        snapshot(project_dir, timeline, project, "x", expect={"track": ["V2"]})
    with pytest.raises(ScopeError, match=r"'range' is \[start, end\]"):
        check_expect([], {"range": [10]}, {"frame_rate": 24.0})
    with pytest.raises(ScopeError, match="Not a frame or a timecode"):
        check_expect([], {"range": ["soon", 10]}, {"frame_rate": 24.0})


def test_markers_and_colour_grades_show_up_in_changes():
    meta = {"frame_rate": 24.0, "start_timecode": "01:00:00:00"}
    cut = {"video_tracks": [{"index": 1, "items": [{
        "id": "a", "name": "X", "media_ref": "m", "record_start_frame": 86400,
        "record_end_frame": 86500, "source_start_frame": 0, "source_end_frame": 100,
        "track_index": 1, "transform": {}}]}]}
    old = {"metadata": meta, "cuts": cut, "markers": {"markers": []},
           "color": {"grades": {"a": {"num_nodes": 1}}}}
    new = {"metadata": meta, "cuts": cut,
           "markers": {"markers": [{"frame": 48, "name": "Fix", "duration": 1}]},
           "color": {"grades": {"a": {"num_nodes": 2}}}}
    changes = list_changes(old, new)
    assert [(c["domain"], c["kind"], c["tracks"], c["start"]) for c in changes] == [
        ("color", "changed", ["V1"], 86400), ("markers", "added", [], 86448)]
    assert check_expect(changes, {"domains": ["markers"]}, meta, old)["violations"] == [
        "changed X on V1 at 01:00:00:00 (grade): color was not meant to change"]


# --- audio levels: Resolve's real property names -------------------------

def test_audio_level_is_read_under_resolves_own_name(project_dir):
    # Resolve 21 answers False to GetProperty("Volume") on an audio clip; the
    # level is AudioVolume and the pan AudioPan
    project, timeline = _edit()
    music = timeline.GetItemListInTrack("audio", 2)[0]
    music._properties = {"Volume": False, "Pan": False, "AudioVolume": -12.5, "AudioPan": 0.25}
    key = snapshot(project_dir, timeline, project, "first")["key"]
    audio = read_json(os.path.join(timeline_root(project_dir, key), "timeline", "audio.json"))
    item = audio["audio_tracks"][1]["items"][0]
    assert (item["volume"], item["pan"]) == (-12.5, 0.25)

    music._properties["AudioVolume"] = -6.0
    result = snapshot(project_dir, timeline, project, "duck the music")
    assert "volume -12.5 → -6.0" in result["diff"]
    assert [c["what"] for c in result["changes"]] == [["level"]]


# --- clip speed: Resolve's real API --------------------------------------

def test_speed_is_read_from_getspeed_and_false_is_not_zero(project_dir):
    # Resolve 21 answers False to GetProperty("Speed"); the speed is GetSpeed()
    project, timeline = _edit()
    normal, slow = timeline.GetItemListInTrack("video", 2)
    for clip, pct in ((normal, 100.0), (slow, 50.0)):
        clip._properties["Speed"] = False
        clip.GetSpeed = lambda pct=pct: {"Percentage": pct}
    key = snapshot(project_dir, timeline, project, "first")["key"]
    cuts = read_json(os.path.join(timeline_root(project_dir, key), "timeline", "cuts.json"))
    a, b = cuts["video_tracks"][1]["items"]
    assert "speed" not in a and b["speed"]["speed_percent"] == 50.0

    # a build with neither answer leaves the clip at normal speed, not 0%
    del slow.GetSpeed
    result = snapshot(project_dir, timeline, project, "again")
    assert "'C0002.MP4': Speed " in result["diff"]
    cuts = read_json(os.path.join(timeline_root(project_dir, key), "timeline", "cuts.json"))
    assert "speed" not in cuts["video_tracks"][1]["items"][1]


# --- the MCP reply -------------------------------------------------------

def test_mcp_reply_carries_the_scope_verdict_and_rule_issues(project_dir):
    from vit.mcp_server import call_tool

    project, timeline = _edit()
    timeline.SetTrackLock("audio", 2, True)
    connect = lambda: (None, project)
    _write_rules(project_dir, {"min_clip": {"tracks": ["V2"], "frames": 110}})
    call_tool(project_dir, "snapshot", {"message": "session start"}, connect)

    _swap(timeline)
    ok = call_tool(project_dir, "snapshot",
                   {"message": "swap", "expect": {"tracks": ["V2"]}}, connect)
    assert "scope: ok (2 changes, all as expected)" in ok
    assert "issue: [ERROR] rule:min_clip: 'C0099.MP4' on V2" in ok

    timeline.GetItemListInTrack("audio", 2)[0].SetProperty("Volume", -6.0)
    bad = call_tool(project_dir, "snapshot",
                    {"message": "duck music", "expect": {"tracks": ["V2"]}}, connect)
    assert "scope: FAILED (1 of 1 changes outside what was expected). Stop and report." in bad
    assert "  x changed song.wav on A2 at 01:00:00:00 (level): not on V2; that track is locked" in bad

    summary = call_tool(project_dir, "summary", {}, connect)
    assert "A2 Music (locked)  1 clips" in summary and "[Tan]" in summary
