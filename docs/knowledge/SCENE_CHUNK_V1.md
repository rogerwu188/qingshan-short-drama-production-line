# SCENE_CHUNK_V1 — whole-scene MiniMax-H3 generation (K180)

Owner 2026-11-30 「改吧」, after the 0899 《焚骨宴》 E20 S03–S04 lab (v3 / v4,
`NALU短剧工作文件/评审与测试/分镜连贯性改版/说明.md`).

## Switch

`h3_unit_model` = `SCENE_CHUNK` | `LINE_UNIT`.

Resolution (first hit): env `QINGSHAN_H3_UNIT_MODEL` → generation contract → production brief →
runtime `qingshan.json` `project.h3_unit_model` → `SCENE_CHUNK` for the BILI_V1 craft profile, `LINE_UNIT` otherwise.
MiniMax-H3 lines only.

The first S2 of an episode pins the value in `<preprod>/H3_UNIT_MODEL.json`; later compiles read the pin, so flipping
the switch never regroups an episode in flight. An episode whose grouping plan existed before this engine stays
`LINE_UNIT`. A SCENE_CHUNK compile that fails in the grouping / plan / anchor stages (or crashes) before any video
of the episode was submitted re-pins the episode to `LINE_UNIT` and recompiles (`s2_scene_chunk_fallback`).

Rollback per device: `project.h3_unit_model: "LINE_UNIT"` in `qingshan.json` (applies from the next episode).

## Model

* **Chain**: consecutive scenes in one location; a later scene joins when it opens with a `@过场` bridge (a time cut
  in the same room). Chains are independent and generate in parallel.
* **Chunk**: a contiguous run of a chain's shots, 10–15 s (H3 range 4–15), ≤ 3 people on screen, ≤ 3 speakers;
  optimal partition (`h3_scene_chunk.plan_chain`). Each shot plays its natural time (line + 0.5 s, + 1.5 s lead-in
  reaction, + 2.5 s entrance, 2 s point-of-view insert, 2.5 s silent beat; S2 writes these as the editorial shot
  durations). The request is the ceiling of the content.
* **Start frames**: chunk 1 = its own ledger keyframe (STATE_LEDGER); chunk k > 1 = chunk k-1's real last frame
  (texture-normalised, #344) → `scene_chunk_qa.tail_check`: IMPOSSIBLE_FRAME physics pass + a ledger check against
  the planned START state. An impossible frame → the chunk opens on its own keyframe; small ledger differences become
  `start_frame_notes_en` that the prompt describes instead of the plan.
* **Room presence**: every person the CONTINUITY_V1 ledger has in the room during a shot (`continuity.present`: the
  scene's `@站位` people + every entrance so far) joins the shot's cast as a silent `room_presence` row
  (`SOFT_PROFILE`; S2 `4.0p_scene_chunk_room_presence`): named in the chunk prompt with position and gaze, given a
  face reference, counted for the ≤ 3 people per chunk (4 present people → the chunk is split). A point-of-view
  insert is left alone. Exits are not tracked by the ledger (someone who leaves stays present until the scene ends).
* **Pictures** ≤ 5: start frame, the face of everyone present, then location plates (an angle plate is dropped before the master, the master before a face) (the empty master + angle
  plates of the directions the chunk's shots look). S5 makes 2 angle plates per location (`SIDE`, `CLOSE`;
  `NALU_PLATE_ANGLES`), gpt-image-2 edits of the master, each checked by a VLM against the master; an inconsistent
  plate is `REJECTED` and never used.
* **Prompt** (`h3_scene_chunk.render_unit`, via `render_h3_prompt`): the six official sections; `[Shot 1]` opens on
  `<Picture 1>`, later shots `[Shot N] At MM:SS.mmm`; every shot "the same room as <Picture n>", who stands where,
  each person's gaze target (never the lens unless scripted), the action, `<Subject k> (Sx) … says,
  <d>[Chinese] …</d>` with the speaker's `<Audio N>`, the listener's reaction, the visible props, the scripted changes.
  Doors / postures / single props that hold for the chunk are stated once; a time cut keeps light and colour.
  No inner-state prose (#373), dialogue only inside `<d>`, no negative list.
* **S6**: burn check per chunk (release rules unchanged); per-line ASR precision / recall (words split by the planned
  line windows, zh T→S), each line's F0 against its own speaker's anchor, cut count vs plan (advisory), lens-gaze
  advisory. One paid redo per chunk in total (`NALU_SCENE_CHUNK_REDO_MAX`, default 1; Q2 auto redo counts it).
* **S7 subtitles, option A** (owner 2026-12-01, 0899 E22): when H3 burned ANY of a chunk's dialogue as captions with
  the correct text (strict burned-line check ACCEPT_CORRECT or ACCEPT_PARTIAL), none of our subtitles is drawn for
  that chunk (`scene_chunk_captions_off` in `<EP>_BURNIN_SUBTITLES.json`). Final fix: accepted cosmetic
  `SCENE_CHUNK_CAPTIONS_OFF`, P2 (not a trigger), never a release hold; the final reviewers are told those windows carry
  the model's captions. Wrong / garbled / mid-frame non-dialogue text keeps the existing rules.
  LINE_UNIT units (owner 2026-12-02, 0899 E23): a line whose burn is a verbatim part of that same line
  (ACCEPT_PARTIAL) loses our cue too, unless a line of the unit was rejected. The release accepts a unit whose every
  OCR'd burn run (anywhere, whatever a reviewer decided) is a verbatim part of its own lines.
* **S7**: a chunk is kept whole (head kept, tail to at least the planned content); `h3_internal_cut_trim` never trims
  a planned cut (only an unplanned cut can leave a fragment); captions per line from the ASR timings as before.

## Not changed

Vertical 9:16, no new BLOCK gate, ≤ 3 reaction close-ups and one slow push per scene (director pass), the storyboard
review (#374), the burn release policy (#352/#377), the official format (#359), extra-speech precision with zh T→S
(#373/#376). LINE_UNIT episodes compile byte-identically.

## Fallback guard (0899 E23, 2026-12-02)

E23 of the BILI_V1 series 《焚骨宴》 ran LINE_UNIT (31 units) right after E22 ran SCENE_CHUNK, and nothing on the
fleet said why. The S2 safety net used to re-pin the episode to LINE_UNIT for good on any failed grouping-side stage
(4.0 / 4.1 / 4.2 / 4.2b / 4.3b) or a crash, even when the cause was a broken input that fails on both models. Now:

* the LINE_UNIT recompile is a trial: when it fails the same stages, the pin goes back to SCENE_CHUNK
  (`fallback_attempts` in `H3_UNIT_MODEL.json`), the compile runs again on SCENE_CHUNK and S2 stays BLOCKED on the real
  failure;
* the fallback is kept only when LINE_UNIT passes where SCENE_CHUNK failed (a chunk compile bug to fix);
* both outcomes write a STATUS.md line (`H3_UNIT_MODEL_FALLBACK ...`); fleet status carries `h3_unit_model`
  {model, source, fallback, failed_stages} and prefixes the note with the fallback; `review_upload` serves the pin as
  `unit_model`.

Landscape 16:9 (owner 2026-12-02): a chunk of a 16:9 series is rendered with `horizontal 16:9` in its summary and
look line (`tools/frame_aspect.framing_phrase` from the unit's `aspect_ratio`); the shot grammar inside the chunk
follows `docs/knowledge/LANDSCAPE_16x9_CRAFT_V1.md`.  Portrait chunks are unchanged.
