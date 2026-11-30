# Known Resolve API Limitations

Reference: https://deric.github.io/DaVinciResolve-API-Docs/

## Extended Timeline Item Properties (v20.3+)

Beyond Pan/Tilt/Zoom/Opacity, the API exposes additional properties via `GetProperty`/`SetProperty`:

| Property | Type | Range | Notes |
|----------|------|-------|-------|
| `RotationAngle` | float | -360.0 to 360.0 | Clip rotation |
| `AnchorPointX/Y` | float | -4x to 4x dimensions | Transform anchor |
| `Pitch` / `Yaw` | float | -1.5 to 1.5 | 3D perspective |
| `FlipX` / `FlipY` | bool | — | Horizontal/vertical flip |
| `CropLeft/Right/Top/Bottom` | float | 0 to dimension | Framing crop |
| `CropSoftness` | float | -100.0 to 100.0 | Crop edge softness |
| `CropRetain` | bool | — | Retain image position |
| `CompositeMode` | int | 0-31 | Blending mode (0=normal) |
| `DynamicZoomEase` | int | 0-3 | Zoom animation easing |
| `Distortion` | float | -1.0 to 1.0 | Lens distortion |
| `GetClipEnabled()` / `SetClipEnabled(bool)` | bool | — | Enable/disable clip (v20+) |

All return **static values only** — no keyframe data. Serialized in `cuts.json` (transform block for spatial, top-level for composite/zoom/enabled).

## Speed/Retime — Constant Speed Only

| Method | Exists? | Notes |
|--------|---------|-------|
| `GetSpeed()` | **Yes (21.x)** | Returns `{"Percentage": 50.0}`. The reliable way to read speed |
| `SetSpeed({"Percentage": 50.0, "RippleTimeline": False})` | **Yes (21.x)** | Sets constant speed; without ripple the clip keeps its place and length |
| `GetProperty("Speed")` | **Older builds only** | On 21.1.1 it answers `False` for every clip. Never read `False` as 0% |
| `SetProperty("Speed", value)` | **Older builds only** | Fallback when `SetSpeed` is missing |
| `GetProperty("RetimeProcess")` | **Yes** | 0=project, 1=nearest, 2=frame_blend, 3=optical_flow |
| `SetProperty("RetimeProcess", value)` | **Yes** | Set retime interpolation |
| `GetProperty("MotionEstimation")` | **Yes** | 0=project, 1..5 |
| `SetProperty("MotionEstimation", value)` | **Yes** | Set motion estimation quality |
| Speed ramp / variable speed | **NO** | No API for speed curves/keyframes |
| Freeze frame | **NO** | Use `SetProperty("Speed", 0)` but behavior undefined |

**Current approach:** Serialize Speed, RetimeProcess, MotionEstimation per clip. Speed in `cuts.json` and `audio.json`, read with `GetSpeed()` and, failing that, the `Speed` property (ignoring a boolean answer). On restore, apply via `SetSpeed()` and, failing that, `SetProperty("Speed", value)` after clips placed.

## Color — Write-Only API

| Method | Exists? | Notes |
|--------|---------|-------|
| `ExportLUT(exportType, path)` | **Yes** | Exports clip grade as a baked .cube LUT — works on Free |
| `SetCDL(dict)` | **Yes** | Applies CDL values to a corrector node |
| `GetCDL()` | **NO** | Cannot read CDL |
| `SetLUT(nodeIndex, path)` | **Yes (LUT nodes only)** | Only works for LUT-type nodes, not standard corrector nodes |
| `GetLUT(nodeIndex)` | **NO** | Cannot read LUT paths |
| `GetNumNodes()` | Undocumented | Works in practice |
| Color wheels (Lift/Gamma/Gain) | **NO** | No read API |

**Current approach:**
- **Capture:** `clip.ExportLUT(1, path)` exports a 33-point `.cube` LUT per clip into `timeline/grades/`. Works on Resolve Free. The `.cube` file bakes all nodes into a single LUT.
- **Restore:** Parse the `.cube` file to sample black/white/midpoint, estimate CDL slope/offset/power, then apply via `clip.SetCDL()`. `SetLUT()` is not used for restore — it only works on LUT-type nodes, not the standard corrector nodes users grade with.
- **Studio bonus:** `ExportStills` / `.drx` files are attempted if available (Studio-only). DRX is a higher-fidelity, node-editable backup but not required for round-tripping.

## Timeline — No Deletion API

- `Timeline.DeleteClips()` — does NOT exist
- No `Project.DeleteTimeline()` method

**Current approach:** On restore, create fresh timeline via `MediaPool.CreateEmptyTimeline()`, populate it, rename old to `.vit-old`. Old timelines accumulate; user must delete manually.

## Timeline Restore — Clip Duplication Bug

**Symptom:** First switch to a branch duplicates clips. Does NOT happen on subsequent switches.

**Root cause (confirmed):** `SetName()` on the old timeline causes Resolve to re-focus on it. Even after `SetCurrentTimeline(new)` was confirmed, calling `old_timeline.SetName(...)` before `AppendToTimeline` switched Resolve's internal "current" back to the old timeline. `AppendToTimeline` then targeted the old (non-empty) timeline → duplication.

**Current approach (v4):** Three-phase flow in `deserialize_timeline`:
1. **Create** — `_create_fresh_timeline` creates new timeline with temp name, sets it current, waits for confirmation. Does NOT rename anything.
2. **Populate** — `AppendToTimeline` runs while no `SetName` calls can interfere.
3. **Rename** — Only AFTER all clips populated, rename old to `.vit-old` and new to original name.

## Audio Level and Pan — Named AudioVolume / AudioPan

Checked on Resolve 21.1.1: an audio clip answers `False` to
`GetProperty("Volume")` and `GetProperty("Pan")`. The level (dB) is
`AudioVolume` and the pan is `AudioPan`, for reading and for setting. (`Pan`
on a *video* clip is the picture's horizontal position and works as before.)

**Current approach:** read and write `AudioVolume` / `AudioPan`, with the
short names as a fallback. Before this, every audio clip was recorded at
0 dB, so level changes never showed up in a diff.

## Track State — Only Readable for the Open Timeline

Checked on Resolve 21.1.1: `GetIsTrackLocked()` and `GetIsTrackEnabled()`
answer `False` for every track of a timeline that isn't the current one.
`GetTrackName()` and each clip's `GetClipColor()` are correct either way.

**Current approach:** an audit snapshot of a timeline that isn't open keeps
the track locks from that timeline's last snapshot and says so
(`locks_read: false`). Track enabled/muted state is not recorded at all.

## Timecode Display — Fractional Frame Rates

Resolve counts non-drop-frame timecode in the rounded rate: at 29.97 fps,
frame 108000 is 01:00:00:00. Formatting with `int(fps)` (29) gives timecodes
that drift by two minutes an hour.

**Current approach:** `differ._timecode_base()` rounds the rate (30 for
29.97, 24 for 23.976) wherever frames are shown as timecode.
