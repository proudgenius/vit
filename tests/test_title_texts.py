"""Every text field of a Fusion title is recorded, compared and reported."""

import os

import pytest

from tests.mock_resolve import (
    MockFusionComp,
    MockFusionTool,
    MockMediaPoolItem,
    MockProject,
    MockTimeline,
    MockTimelineItem,
)
from vit.core import git_init
from vit.differ import diff_cuts, quote_text
from vit.json_writer import read_json
from vit.models import VideoItem
from vit.scope import list_changes
from vit.serializer import serialize_timeline
from vit.snapshot import snapshot, summarize_timeline, timeline_root

S = 108000   # 01:00:00:00 at 29.97


@pytest.fixture
def project_dir(tmp_path):
    d = str(tmp_path / "proj")
    git_init(d)
    return d


def _text(name, text, font="Open Sans", style="Bold", size=0.08, reg_id="TextPlus"):
    return MockFusionTool(reg_id, name, {"StyledText": text, "Font": font,
                                         "Style": style, "Size": size})


def _lower_third():
    """A title template: a name line, a role line and things that aren't text."""
    return MockFusionComp([
        MockFusionTool("Background", "Bar"),
        _text("Role", "DESIGN CONSULTANT", style="Regular", size=0.045),
        MockFusionTool("Merge", "Merge1"),
        _text("Name", "JANE DOE"),
        MockFusionTool("MediaOut", "MediaOut1"),
    ])


def _edit(comp=None):
    """Interview on V1, a shot with a Fusion effect on V2, a lower third on V3."""
    interview = MockMediaPoolItem(filepath="/Volumes/Media/INTERVIEW.MP4", frames=6000)
    broll = MockMediaPoolItem(filepath="/Volumes/Media/C0001.MP4", frames=6000)
    comp = comp or _lower_third()
    v1 = [MockTimelineItem(name="INTERVIEW.MP4", start=S, end=S + 600, left_offset=2640,
                           media_pool_item=interview)]
    v2 = [MockTimelineItem(name="C0001.MP4", start=S + 100, end=S + 220, left_offset=120,
                           media_pool_item=broll,
                           fusion_comps=[MockFusionComp([MockFusionTool("Blur", "Blur1")])])]
    v3 = [MockTimelineItem(name="Lower Third", start=S + 30, end=S + 180,
                           media_pool_item=None, fusion_comps=[comp])]
    timeline = MockTimeline(
        name="Service_Living_V02_16x9", video_tracks={1: v1, 2: v2, 3: v3},
        settings={"timelineFrameRate": "29.97", "timelineResolutionWidth": "1920",
                  "timelineResolutionHeight": "1080"},
    )
    return MockProject(name="Client", timeline=timeline), timeline, comp


def _tool(comp, name):
    return next(t for t in comp._tools if t._name == name)


def _cuts(project_dir, key):
    return read_json(os.path.join(timeline_root(project_dir, key), "timeline", "cuts.json"))


def _items(cuts):
    return {i["name"]: i for t in cuts["video_tracks"] for i in t["items"]}


# --- recording -----------------------------------------------------------

def test_snapshot_records_every_text_field(project_dir):
    project, timeline, _ = _edit()
    key = snapshot(project_dir, timeline, project, "first")["key"]
    cuts = _cuts(project_dir, key)
    items = _items(cuts)
    assert cuts["title_texts"] is True
    assert items["Lower Third"]["texts"] == [
        {"tool": "Name", "text": "JANE DOE", "font": "Open Sans", "style": "Bold", "size": 0.08},
        {"tool": "Role", "text": "DESIGN CONSULTANT", "font": "Open Sans",
         "style": "Regular", "size": 0.045},
    ]
    # A composition with no text in it is recorded as empty; a plain clip has no entry
    assert items["C0001.MP4"]["texts"] == []
    assert "texts" not in items["INTERVIEW.MP4"]


def test_text_fields_are_left_out_of_the_branch_workflow(tmp_path):
    project, timeline, _ = _edit()
    serialize_timeline(timeline, project, str(tmp_path))
    cuts = read_json(os.path.join(str(tmp_path), "timeline", "cuts.json"))
    assert "title_texts" not in cuts
    assert all("texts" not in i for i in _items(cuts).values())


def test_text3d_and_a_second_composition_are_read(project_dir):
    second = MockFusionComp([_text("Headline", "MAKE ROOM", reg_id="Text3D")])
    project, timeline, _ = _edit()
    timeline.GetItemListInTrack("video", 3)[0]._fusion_comps.append(second)
    key = snapshot(project_dir, timeline, project, "first")["key"]
    texts = _items(_cuts(project_dir, key))["Lower Third"]["texts"]
    assert [(t["comp"], t["tool"], t["text"]) for t in texts] == [
        (1, "Name", "JANE DOE"), (1, "Role", "DESIGN CONSULTANT"), (2, "Headline", "MAKE ROOM")]


def test_a_text_field_that_cannot_be_read_is_recorded_empty(project_dir):
    comp = MockFusionComp([MockFusionTool("TextPlus", "Name", {})])
    project, timeline, _ = _edit(comp)
    key = snapshot(project_dir, timeline, project, "first")["key"]
    assert _items(_cuts(project_dir, key))["Lower Third"]["texts"] == [{"tool": "Name", "text": ""}]


def test_item_round_trips_with_and_without_texts():
    base = {"id": "i1", "name": "Lower Third", "media_ref": "generator:i1",
            "record_start_frame": 0, "record_end_frame": 90, "source_start_frame": 0,
            "source_end_frame": 90, "track_index": 3}
    assert "texts" not in VideoItem.from_dict(base).to_dict()
    assert VideoItem.from_dict(dict(base, texts=[])).to_dict()["texts"] == []
    texts = [{"tool": "Name", "text": "JANE DOE"}]
    assert VideoItem.from_dict(dict(base, texts=texts)).to_dict()["texts"] == texts


def test_a_basic_title_has_no_source_offset_and_no_text_to_read(project_dir):
    # Resolve's own Text, Scroll and lower-third titles are not Fusion titles:
    # they report no composition and None for their source offset
    project, timeline, _ = _edit()
    timeline.GetItemListInTrack("video", 3).append(
        MockTimelineItem(name="Text", start=S + 200, end=S + 350, left_offset=None,
                         media_pool_item=None))
    key = snapshot(project_dir, timeline, project, "first")["key"]
    basic = _items(_cuts(project_dir, key))["Text"]
    assert (basic["source_start_frame"], basic["source_end_frame"]) == (0, 150)
    assert basic["item_type"] == "title" and "texts" not in basic
    lines = summarize_timeline(project_dir, key).splitlines()
    assert any(l.endswith("Text  [title]") for l in lines)


# --- diff ----------------------------------------------------------------

def test_diff_names_the_field_that_changed(project_dir):
    # The second line changes; the first field (all that was recorded before) does not
    project, timeline, comp = _edit()
    snapshot(project_dir, timeline, project, "first")
    _tool(comp, "Role").SetInput("StyledText", "SENIOR DESIGN CONSULTANT")
    result = snapshot(project_dir, timeline, project, "fix her title")
    assert ("~ Text of 'Lower Third' on V3 at 01:00:01:00: "
            'Role "DESIGN CONSULTANT" → "SENIOR DESIGN CONSULTANT"') in result["diff"]
    assert "Name" not in result["diff"]
    assert result["domains_changed"] == ["cuts"]


def test_diff_reports_font_size_and_added_or_removed_fields(project_dir):
    project, timeline, comp = _edit()
    snapshot(project_dir, timeline, project, "first")
    name = _tool(comp, "Name")
    name.SetInput("Font", "Lato")
    name.SetInput("Size", 0.1)
    comp.RemoveTool("Role")
    comp.AddTool(_text("Company", "CALIFORNIA CLOSETS", style="Regular", size=0.045))
    diff = snapshot(project_dir, timeline, project, "restyle")["diff"]
    where = "~ Text of 'Lower Third' on V3 at 01:00:01:00: "
    assert where + "Name font Open Sans Bold → Lato Bold" in diff
    assert where + "Name size 0.08 → 0.1" in diff
    assert where + 'added text field Company "CALIFORNIA CLOSETS"' in diff
    assert where + 'removed text field Role "DESIGN CONSULTANT"' in diff


def test_text_added_to_a_plain_clip_is_a_change(project_dir):
    project, timeline, _ = _edit()
    snapshot(project_dir, timeline, project, "first")
    shot = timeline.GetItemListInTrack("video", 1)[0]
    shot._fusion_comps.append(MockFusionComp([_text("Caption", "Before")]))
    result = snapshot(project_dir, timeline, project, "caption on the interview")
    assert 'added text field Caption "Before"' in result["diff"]
    assert [(c["name"], c["what"]) for c in result["changes"]] == [("INTERVIEW.MP4", ["text"])]


def test_line_breaks_and_long_text_stay_on_one_line():
    assert quote_text("JANE DOE\nDesign Consultant\n") == '"JANE DOE / Design Consultant"'
    assert len(quote_text("x" * 200)) == 82 and quote_text("x" * 200).endswith('…"')


def test_diff_still_reports_the_single_text_of_the_branch_workflow():
    item = {"id": "i1", "name": "Text+", "record_start_frame": 0, "record_end_frame": 72,
            "track_index": 2, "item_type": "title", "text_properties": {"styled_text": "lucas"}}
    old = {"video_tracks": [{"index": 2, "items": [item]}]}
    new = {"video_tracks": [{"index": 2, "items": [
        dict(item, text_properties={"styled_text": "Lucas Jin"})]}]}
    assert diff_cuts(old, new) == [
        "  ~ Text of 'Text+' on V2 at 00:00:00:00: \"lucas\" → \"Lucas Jin\""]
    assert diff_cuts(old, old) == []


# --- scope and upgrades --------------------------------------------------

def test_a_text_change_counts_against_the_expected_scope(project_dir):
    project, timeline, comp = _edit()
    snapshot(project_dir, timeline, project, "first")
    _tool(comp, "Name").SetInput("StyledText", "JANE DOW")
    result = snapshot(project_dir, timeline, project, "swap B-roll",
                      expect={"tracks": ["V2"]})
    assert [(c["name"], c["tracks"], c["what"]) for c in result["changes"]] == [
        ("Lower Third", ["V3"], ["text"])]
    assert result["scope"]["ok"] is False

    _tool(comp, "Name").SetInput("StyledText", "JANE DOE")
    result = snapshot(project_dir, timeline, project, "fix the name",
                      expect={"tracks": ["V3"], "range": [30, 180], "max_changes": 1})
    assert result["scope"]["ok"] is True


def test_texts_gained_by_an_upgrade_are_not_changes():
    meta = {"frame_rate": 29.97, "start_timecode": "01:00:00:00"}
    item = {"id": "i1", "name": "Lower Third", "media_ref": "generator:i1",
            "record_start_frame": S + 30, "record_end_frame": S + 180,
            "source_start_frame": 0, "source_end_frame": 150, "track_index": 3,
            "item_type": "title", "text_properties": {"styled_text": "JANE DOE"}}
    texts = [{"tool": "Name", "text": "JANE DOE"}, {"tool": "Role", "text": "DESIGNER"}]
    old = {"metadata": meta, "cuts": {"video_tracks": [{"index": 3, "items": [item]}]}}
    new = {"metadata": meta, "cuts": {"title_texts": True, "video_tracks": [
        {"index": 3, "items": [dict(item, texts=texts)]}]}}
    assert list_changes(old, new) == []
    assert diff_cuts(old["cuts"], new["cuts"]) == []

    edited = [{"tool": "Name", "text": "JANE DOE"}, {"tool": "Role", "text": "OWNER"}]
    later = {"metadata": meta, "cuts": {"title_texts": True, "video_tracks": [
        {"index": 3, "items": [dict(item, texts=edited)]}]}}
    assert [c["what"] for c in list_changes(new, later)] == [["text"]]


# --- summary -------------------------------------------------------------

def test_summary_shows_every_line_of_a_title(project_dir):
    project, timeline, comp = _edit()
    timeline.GetItemListInTrack("video", 1)[0]._fusion_comps.append(
        MockFusionComp([_text("Caption", "Before")]))
    key = snapshot(project_dir, timeline, project, "first")["key"]
    lines = summarize_timeline(project_dir, key).splitlines()
    assert any(l.endswith('Lower Third  [title: "JANE DOE" | "DESIGN CONSULTANT"]') for l in lines)
    assert any(l.endswith('INTERVIEW.MP4  src 2640–3240  [text: "Before"]') for l in lines)
    assert any(l.endswith("C0001.MP4  src 120–240") for l in lines)
