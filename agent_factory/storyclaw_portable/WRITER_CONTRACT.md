# StoryClaw portable writer contract

This contract applies to every private project created by the TalentHub NALU
Agent. It contains no story, customer, character, episode outcome, or test data.

## Authority and order

The StoryClaw writer reads only the source artifacts named in the private writer
input bundle. It must not reconstruct missing source from search snippets, another
project, or a remembered test story. The writer creates these layers in order:

1. `<EP>_NARRATIVE_CANONICAL_v<V>.md` — story facts, performable action, and
   dialogue; no camera or provider instructions.
2. `<EP>_DIRECTING_SCRIPT_v<V>.md` — shot order, framing, camera, blocking,
   screen direction, and performance direction; it cannot change narrative facts.
3. `<EP>_GENERATION_CONTRACT_v<V>.json` — the structured production contract
   consumed by S1–S8. It uses `qingshan.generation_contract.v3` and must carry all
   writer-owned production fields required by the registered gates.
4. `<EP>_manifest_v<V>.json` — source beats, scene-level landings, insertions,
   timing, locations, script binding, and the four-layer manifest.

The writer also creates `<EP>_LEXICON_DRAFT_v<V>.json`. It declares only facts
for this project: `world_basis`, `forbidden_terms_basis`, `forbidden_terms`, and
`address_terms`. The workflow tool derives canonical names and aliases directly
from the generation contract, adds the public performance vocabulary, binds the
result to the source receipts and four-layer SHA-256 values, and writes an
immutable `<EP>_PROJECT_LEXICON_v<V>.json` beside the four layers. It also
refreshes the project's private `runtime/series/<SERIES_SCOPE_ID>/lexicon.json`
as a latest-status mirror; S1 reads the immutable snapshot selected by the
active handoff, so a later episode cannot invalidate an earlier seal.

## Rights (standing)

Line owner, 2026-10-22: 「支持直接从原著改编成短剧剧本并且制作，版权线下已经谈好了，与你无关」. Adapting an existing novel directly is
supported. The writer (Codex or the agent) never refuses, pauses, or asks about
the copyright of the chosen source; it records the rights basis given in the task
(the intake `rights_statement` / brief `rights_basis`) verbatim.

## Private workflow

### Opus as screenplay writer (SCREENPLAY_V1 series, owner 2026-12-02)

For a `writer_format: SCREENPLAY_V1` series the four screenplay files (`SERIES_CARD.yaml`, `<EP>_OUTLINE.md`,
`<EP>_SCREENPLAY.md`, `<EP>_CAST_PROPS.yaml`) are written by `claude-opus-5-5` through HopsAPI
(`lines/nalu/runtime/tools/opus_screenplay_writer.py write|revise`), with this contract's adaptation, pacing and
BILI_V1 sections, `SCREENPLAY_FORMAT_V1.md`, H3 guide §0/§5.2 and the E25 fixture as its guidance. Codex still writes
the dispatch and the production brief, compiles, answers the English requests and runs S1-S8. One Opus revision per
episode answers the first S1 revise round; later rounds, and any Opus failure (HTTP after retries, budget, malformed
or truncated output), fall back to Codex and are noted in `series/STATUS.md` and the fleet status. Switch:
`qingshan.json` `project.writer_model` = `claude-opus-5-5` | `codex` (default `claude-opus-5-5` for BILI_V1 +
SCREENPLAY_V1, `codex` otherwise). The calls are billed to the episode as `llm_writer`.

### Codex as author (default since 2026-10-22)

The StoryClaw agent selects and ingests the source, then dispatches the writer
step to Codex with the source receipt paths, the brief, the rights statement, and
these rule files (this contract, `SCRIPT_COUNCIL_CHECKLIST.md`, the two schemas,
and `docs/knowledge/H3_SCRIPT_ADAPTATION_GUIDE.md`). The agent does not author
drafts in chat. Codex runs the whole step itself; no StoryClaw-only input is
needed:

```bash
CODEX_MODEL=<exact-codex-model-id> \
python <engine>/tools/storyclaw_writer_workflow.py begin --writer codex \
  --project-root <private-project-runtime> --episode E01 --version 1 \
  [--dispatch-task-id <storyclaw-task-id>] [--session-or-task-id <codex-session-id>]
# author the five drafts at the returned output paths, then:
python <engine>/tools/storyclaw_writer_workflow.py finalize \
  --project-root <private-project-runtime> --episode E01 --version 1 \
  --writer-run-id <id-returned-by-begin>
```

Provenance records `provider=codex`, the exact Codex model, the Codex session id
(or `codex-run-<token>` when none is given), and the dispatching StoryClaw task id
when present (`--dispatch-task-id` or `STORYCLAW_TASK_ID`). A generic model name
is refused; `qingshan.json` `codex.model_allowlist`, when set, narrows the
accepted models. S1 `verify` accepts it like a StoryClaw-authored handoff.

### StoryClaw as author

The host supplies the actual StoryClaw model in `STORYCLAW_MODEL`. Begin a run
with the real StoryClaw task or session id:

```bash
STORYCLAW_MODEL=<exact-host-model-id> \
python <engine>/tools/storyclaw_writer_workflow.py begin \
  --project-root <private-project-runtime> \
  --episode E01 \
  --version 1 \
  --session-or-task-id <real-storyclaw-task-id>
```

`begin` writes a private input bundle and returns the exact five output paths.
Read the source files from that bundle, author the three pre-manifest layers, the
manifest draft, and the lexicon draft, then finalize the same run:

```bash
python <engine>/tools/storyclaw_writer_workflow.py finalize \
  --project-root <private-project-runtime> \
  --episode E01 \
  --version 1 \
  --writer-run-id <id-returned-by-begin>
```

`finalize` must run under the same exact `STORYCLAW_MODEL` value recorded by
`begin`. If capacity or routing changes the model during authoring, abandon that
run and start a new higher writer version so the receipt names the model that
actually authored the bytes.

Only `finalize` may inject `writer_provenance`, derive the canonical project
lexicon, seal the four layers, and select the active writer handoff. Do not write
those authority records by hand. A revision uses a new higher version and a new
writer run; sealed older bytes remain unchanged.

## Source and manifest requirements

- Every scene in `manifest.structure` lands a real source beat in
  `beat_disposition`, or is listed in `★authorized_insertions` with its source
  basis and new-information disclosure. Since the line owner's effect-over-fidelity
  rule (2026-12-02/03) an undeclared invented scene is reported, not failed
  (`--advisory`); a ROAN customer script (`series/ROAN_JOB.json`) keeps it a gate.
- The manifest source binding identifies the private intake source/section used;
  it never copies source prose into public state.
- Identities, props, locations, causal state changes and continuity must be
  consistent with the series' own canon (series card, registered cast / props /
  places, who knows what, the previous episode's end state, the episodes of the
  series adaptation plan already made). Inventions — confrontations, face-slaps,
  deals, reveals, evidence props — are fine (owner 2026-12-02/03: on-screen effect
  beats faithfulness to the novel); a ROAN customer script stays faithful to the
  script's story, cast and dialogue.
- Character ids are stable within the private series. `canonical_name` and
  `aliases` in `character_entities` are the sole source of canonical-name rules.
- `writer_selfcheck_seq29.enforced` must be true. S1 runs it against the private
  project lexicon; an absent declaration or a failed report blocks the stage.
- The generation contract must specify a real hook, dialogue coverage, action
  outcomes, entity/prop setup, continuity states, visual culture, camera,
  performance, sound, and start/end state evidence required by the registered
  gates. Missing fields remain a failure; do not lower thresholds.

## Adapt for viewers, not word for word (owner 2026-11-02)

Readers imagine; viewers only see shots and hear lines. Test: with the novel closed, a viewer can say what happened in
each scene and why each shot is there. Dramatize narration, summaries, inner states and time spans (characters,
dialogue, reactions) or carry them with one V.O./caption line; give every shot and insert a readable purpose; montage
needs progression and a payoff; actions H3 renders badly (sword play, fights, spell effects) become results or
reactions. Keep the source's key plot facts, character truths and best lines; under SHORT_DRAMA_PACING_V1 (below)
cutting, merging and compressing the rest is required, not optional. Principles and examples:
`docs/knowledge/H3_SCRIPT_ADAPTATION_GUIDE.md` §0.

**Spoken lines use common characters (owner review 2026-12-05, 焚骨宴 E03).** H3 mispronounces and mis-burns
low-frequency characters: 「从她被褥里滚出来的」 was spoken as 「被入离」 and burned as 「补子」 / 「礼子」. Write dialogue with
common characters and carry the period flavour through phrasing, forms of address and rhythm, not rare characters
(被褥 → 被子 / 铺盖, 衾 → 被子). Names and titles follow the canon and are never changed. The screenplay compile lists
the rare characters of every spoken line (`rare_chars` in `<EP>_SCREENPLAY_COMPILE.json`, warning
`DIALOGUE_RARE_CHARS`; `lines/nalu/runtime/tools/rare_chars.py`: outside level 1 of 《通用规范汉字表》 or outside the
3500 most frequent characters); the next
revision request asks for a common synonym in those lines, same meaning and voice. Advisory only: it never blocks
and never starts a revision of its own. A ROAN customer script keeps its dialogue word for word (S1 only notes the
characters in `series/STATUS.md`).

## Adaptation compression and short-drama pacing (SHORT_DRAMA_PACING_V1, line owner 2026-11-22)

"The plot moves too slowly; an episode is basically characters reciting lines." SHORT_DRAMA_PACING_V1 is the
DEFAULT for every contract (2026-11-22, JA-01 E07: a contract without the key stayed advisory and was never revised);
write `"pacing_policy": "SHORT_DRAMA_PACING_V1"` at the contract top level anyway (only an explicit `"OFF"` opts out;
an episode already past a paid stage that relies on the default is grandfathered) and:

- **Budget the episode by plot events, not chapters.** Cover at least max(4, floor(D / 25)) plot events (one major
  turn every ~25–30 s; ~4–6 for a 115 s episode), pulling from as many source chapters as that needs (typically
  2–5). You are licensed to cut filler, greetings and repeated exposition, merge scenes, drop minor characters,
  compress time, reorder for the hook and invent connective action; keep only the key plot facts and character
  truths. Declare it in `adaptation_plan`: `{"source_chapters": [N, ...], "plot_events": [{"event", "chapter",
  "shot_id"}], "cut": ["what was cut / merged / compressed"]}`; the manifest's `beat_disposition` still lists every
  source beat (`dropped` / `merged` are valid dispositions). S1 records the chapters in
  `<runtime>/series/SOURCE_COVERAGE.json`; the next episode starts at its `next_chapter` -- unless the series runs
  the **series adaptation planner** (`lines/nalu/runtime/tools/adaptation_planner.py`, owner 2026-12-03; default on
  for BILI_V1 + SCREENPLAY_V1, never on a ROAN customer script): a rolling ~10-episode plan
  (`series/ADAPTATION_PLAN.md`) gives each episode its core conflict, 1–2 reversals, timed payoffs, opening hook,
  cliffhanger and the source chapters it draws on (merged, skipped, reordered, climaxes pulled forward, inventions);
  the writer must hit the planned conflict, reversals and cliffhanger and flags a real deviation with
  `plan_deviation:` in the OUTLINE yaml (the plan is rebuilt from the next episode).
  **Adults only** (owner standing content rule, 2026-12-06): every character is 18+ on screen; each cast row
  records a numeric `age:`. A character the source makes a minor (the lead included) is aged up to 18+ (e.g. 18-19)
  and its look / voice persona carry no minor-coded words; S1 (`age_safety.py`) ages a teen row up before it
  compiles. A child (<=14) may stay a child, but never in a romantic, sexual, concubine, marriage-bargain,
  seduction or body-related plotline; romance and intimacy are for adults only and stay within the owner's scale
  (kissing / intimacy yes, no nudity, no sex acts, postable on X / YouTube / TikTok). A source plot that hinges on
  it becomes a non-sexual conflict (power, money, accusation) plus a `plan_deviation:`. S1 flags a child paired with
  such a keyword as `MINOR_SAFETY_REVISE` (a free writer rewrite, at most two scripts, then recorded only).
  **Craft profile BILI_V1** (docs/knowledge/CRAFT_PROFILE.md, owner 2026-11-23) replaces the floor with a cap:
  1 main + ≤1 secondary plot event (`plot_events[].role: MAIN|SECONDARY`; more = `ADAPTATION_TOO_DENSE`); take as
  many chapters as those events need (often 1); an event-dense chapter may be split across 2 episodes. Rhythm
  comes from turns inside the scenes, not from more events. Each `pacing.scene_plan` row lists the
  `source_detail_ids` it borrows (short quotes ≤30 chars of visible source details; advisory since 2026-12-03:
  `SOURCE_DETAIL_*_ADVISORY`, an invented scene may have none); report-style lines ≤20 % (`REPORT_LINES_OVER`);
  slogan templates are advisory (`SLOGAN_LINE_ADVISORY`); a reveal names what the series' canon names -- the source
  or the series card / registered cast / plan (`REVEAL_NAME_NOT_IN_SOURCE`, integrity); up to 2 short source lines
  per scene may be spoken verbatim when listed in `scene_plan[].source_lines`. A ROAN customer script keeps the
  source details (≥2 per scene, found in the script), the slogan anchor and the source-only reveal check as before.
- **Beat structure.** Cold-open conflict in the first 3 s (`pacing.hook.at_seconds` <= 3). An escalation, reversal
  or reveal every ~20–30 s — humiliation then payback, a secret revealed, a power shift, a slap or confrontation, a
  romantic-tension spike, a threat confirmed — listed in `pacing.beat_sheet` (`[{"shot_id", "type":
  HUMILIATION_PAYBACK|IDENTITY_REVEAL|POWER_SHIFT|SECRET_REVEALED|THREAT_ESCALATION|CONFRONTATION|ROMANTIC_SPIKE|
  REVERSAL|DISCOVERY, "setup_shot_id"}]`, payoff shots also `prompt_spec.beat_role: PAYOFF`). End on the
  cliffhanger itself: `pacing.cliffhanger` = `{"shot_id": <last shot or within the last 8 s>, "open_question"}`.
- **Every scene has a visible objective, a conflict and a physical action** (`pacing.scene_plan` inside `pacing`:
  `[{"scene_id", "objective", "conflict", "physical_action"}]`; a top-level `pacing_scene_plan` is read too); no
  scene is only two people talking — at least one shot per scene shows the action in its blocking (grab, shove,
  strike, hand over, break, run, leave). The check reads the STORYBOARD (dialogue, blocking / primary action, camera
  family, shot scale, cast, props), never the `state_delta_dimensions` labels: a line spoken with only a gesture, a
  lean or a step is a talking head. Talking heads stay under ~60 % of the episode; >= 30 % of the screen time is
  action / insert / establishing / transition shots or lines spoken during a physical action; at least one silent
  visual beat every ~30 s; visual variety about every 20-25 s, which one place can give (a character crosses the
  room, someone arrives, a prop insert, a reaction with action, a blocking change). Turn exposition into visible
  action and reaction (the S1 report suggests action sentences from the adapted chapters). At most 2 short sentences
  per line; no back-to-back monologue over ~12 s.
- **Scene changes are motivated; one conversation = one place = one scene_id.** Change location only for a story
  reason -- a time skip (the scene's time changes), the characters travel / arrive (shown: a silent transition,
  arrival or establishing shot opens the new scene), or a new event with other participants. A continuing
  conversation (same people, same thread, no time skip) never jumps to another location_id between lines, and two
  consecutive scene_ids in the same place without a time skip are one scene (merge them). Only motivated changes
  count toward the pacing target; relocating a conversation to fake a scene change is reported
  (`CONVERSATION_SPLIT_ACROSS_LOCATIONS`, `SCENE_SPLIT_SAME_LOCATION`) and must be revised.
- **A phone / video call is one conversation in two places.** Keep one scene_id for the call, but every shot of the
  far caller gets its own place as a cross-cut (`shot_scene_overrides[shot_id].location_id`, plus its lighting); never
  seat both callers at the same table. In every on-camera call shot the phone is visible in hand or at the ear from
  the first frame (`entry_state` and `frame_content` say so; the phone is a `props.reference_cards` row), the speaker
  looks toward the person on the line (not at someone else in the room), and people the script puts in the room with
  a caller (friends gathering round, a hand on the shoulder) are written into that caller's frame and cast.
  A call staged in one place is reported (`REMOTE_CALL_ONE_PLACE`) and revised.
- **Every speaking shot's performance is written from its own line.** `entry_state` / `primary_action` /
  `completion_state` / `contact_point` / `force_feedback` name one concrete movement of THAT beat (a head tilt, a look
  away and back, a half step, turning away, crossing the arms, adjusting a sleeve or hair, a prop in hand) and the
  listener's reaction; never one template sentence copied onto every line ("<Name> delivers the line with a clear
  gesture and visible posture change"), never "a clear gesture", and no pointing / raised index finger unless the
  story needs it (`PERFORMANCE_PLACEHOLDER`).
- **Free S1 self-check and revision.** S1 measures these numbers (`lines/nalu/runtime/tools/script_pacing_check.py`:
  turns per minute, seconds to first conflict, longest gap between turns, talking-head share, visual-action share,
  silent visual beats, motivated scene changes and visual variety, conversations split across locations,
  placeholder acting, longest line, scenes without action, open ending, adapted plot events). A failing script gets `SCRIPT_PACING_REVISE:round=n/2`: revise
  your own layers and rerun S1 — no owner, no paid call. After two revisions the engine admits the script and records
  the gaps; the numbers also go to the final review's director pass as context.
- **S1 structural integrity (never admitted; device 1101 E24, 2026-11-23).** E24 shipped as a 56 s episode: 22
  one-person CU/MCU singles in one location, one framing / ambience / axis sentence on every shot, transition rows
  copied from E18, listener ids nobody defined, "Lingyao presses a dagger to Wang Defa throat" with cast = Lingyao.
  These are not taste: S1 reports `SCRIPT_INTEGRITY_REVISE:round=n/4` with the failures, you revise your own layers
  and rerun S1 (free, no owner); the same bytes rerun never use a round; after four failing revisions the engine
  admits the script and records `SCRIPT_INTEGRITY_ADMITTED_AFTER_EXHAUSTION:<codes>` (S1 result, CHECKPOINT, fleet
  note) so the line never stalls -- the gaps stay on the record. A revision that leaves the same rule codes with no
  fewer failures than the round before is admitted at once as `SCRIPT_INTEGRITY_ADMITTED_NO_PROGRESS:<codes>` (no
  further writer round; the producer is woken once, free, to diagnose the gate). Write so none of these fire:
  - **Length:** the shots' `target_seconds` total at least 0.85 × the brief's `target_seconds` (90 s default → ≥ 76.5 s; 110 s → ≥ 94 s;
    `SCRIPT_TOO_SHORT`) and at most 1.3 ×. Short? Adapt more plot events and the interactions the scenes miss.
  - **Every person an action touches is in the frame.** A name in `primary_action` that is the clause's subject or the
    one acted on / stood with (grab, pull, press … to, bind, hand, beside, behind; 抓住/拉住/抵住/扶着/站在…身旁) must be
    in that shot's `cast`, or declared off-screen (`role_semantic_disambiguation.entity_presence[id]:
    OFFSCREEN_VOICE_ONLY`, or written "… offscreen left" / "画外…"). A look or a line toward someone absent stays legal
    ("toward Holmes offscreen right", "向武松劝酒"). When `interaction_mode` is not `NONE`, `target_entity_id` is the
    other person (never the subject) and is in the cast. Every `CHAR-*` id used anywhere (audio speaker / listener,
    antagonist groups, introductions) is defined in `character_entities` (or in `offscreen_character_entities` for a
    person who is only mentioned); a listener is never the speaker (`CHARACTER_ENTITY_CONTRACT_FAIL`).
  - **Shot ids, source and schema:** every `*shot_id` is this episode's unless the row is marked `"carry_in": true`
    or names its `episode` (a recap, a prop acquired earlier); write this episode's transitions, never copy another
    episode's rows; `source_binding.source_file` is one of `source_binding.source_chapters` (a warning since
    2026-12-03); the contract validates
    against `agent_factory/claude_writer_v2/schemas/generation_contract.schema.json`
    (`SCRIPT_STRUCTURE_CONTRACT_FAIL:FOREIGN_EPISODE_SHOT_ID / SOURCE_FILE_NOT_IN_SOURCE_CHAPTERS / SCHEMA_INVALID`).
  - **Per-scene place, sound and axis — no series boilerplate.** Each scene gets its own `location_id`, its own
    `sound.ambience` (what is heard THERE), its own axis and its own `pacing.scene_plan` objective / conflict /
    physical action; never one sentence copied onto every shot of several scenes, never "the declared subject /
    location / beat" templates (`SCRIPT_INTEGRITY_FAIL:BOILERPLATE_TEXT / BOILERPLATE_PHRASE`). If a beat happens on a
    boat, in a shop or in the street, that is a scene in that place — two scene_ids "in the same place" whose action
    names another place is `SCENE_SPLIT_LOCATION_CONTRADICTS_ACTION` (not admitted).
  - **Coverage (line owner 2026-11-23, `direction_policy_gate` DP9):** CU + MCU at most 80 % of the shots; every
    scene with two or more characters has at least two shots with two or more of them in frame — a silent two-shot /
    group action or blocking shot, or a speaking unit with the listener over the speaker's shoulder
    (`DIRECTION_POLICY_INTEGRITY_FAIL:DP9_*`).
  - **Script review:** `contract.script_review` written by you is never evidence. The review that counts is
    `writer_capability/<EP>_SCRIPT_REVIEW_REPORT.json` from `script_review.py` with an independent `reviewer` (not the
    writer) and the `request_sha256` of the request it read (recorded at S1 as `script_review_independence`).

## BILI_V1: prose screenplay instead of the contract JSON (writer_format SCREENPLAY_V1, owner 2026-11-23)

A ROAN customer script under this profile (`series/ROAN_JOB.json`, no `drama_plan`; 2026-12-16): the brief is `BRIEF.md` with its `ADAPT` part
replaced by `CUSTOMER_SCRIPT.md` and its `OWN` parts left out; the dialogue register gate does not run; plot and line-count pacing findings are
recorded only (`CUSTOMER_STORY_CODES`). S1 compares the spoken lines with the script and reviews how the plan will look (`staging_review.py`); each
finding goes back to the writer once (`SCRIPT_CRAFT_REVISE:CUSTOMER_LINES` / `:STAGING_STILL`), then it is only recorded. Silent shots and actions in
front of a line get the time the ordered length leaves them, never more than the work described (`fit_timing`).

> Who writes these files reads `docs/knowledge/screenwriter_brief/BRIEF.md` (the same text the Opus writer is sent); this section is the engineering record behind it and is not sent.

Only for a series with `craft_profile: BILI_V1` and `writer_format: SCREENPLAY_V1` (`docs/knowledge/CRAFT_PROFILE.md`).
Every other series keeps the sections above unchanged.

- **What you write.** Four small files, never a generator script and never the 40 per-shot fields by hand:
  `SERIES_CARD.yaml` (once per series), `<EP>_OUTLINE.md` (L1, with one fenced `yaml` block),
  `<EP>_SCREENPLAY.md` (L2 scene cards + L3 Chinese prose screenplay, the compile input) and
  `<EP>_CAST_PROPS.yaml` (cast, props with owner and hand, locations, `ledger`). Format:
  `docs/knowledge/SCREENPLAY_FORMAT_V1.md`; worked example (E25, ch.226): `tools/tests/fixtures/screenplay_e25/`.
- **Non-Chinese series** (`project.language` en etc.): write dialogue, action lines and reactions in the series
  language (English), never Chinese-then-translate; keep the markup words as they are (`反应`, `道具`, `（无声）`,
  `（画面）`, `@card`/`@see` keys, `#` tags); set `dialogue_language` in `<EP>_CAST_PROPS.yaml` to the series
  language (do not copy the example's `zh`); names and props inside markup are one token without spaces
  (`[Mara 反应：…]`, `{道具 brass_token @Mara.右手 …}`), the full names live in CAST_PROPS.
- **English dialogue is spoken English** (1205 E17 2026-11-29: "Do not call it a mistake", "I am not ready", "You do
  not have to fight" read as stiff, translated prose): write the contractions people say -- don't, I'm, you're,
  can't, won't, it's, let's, we'll, I'd -- and keep the full form only for deliberate emphasis ("I do NOT forgive
  you"). Apostrophes are safe everywhere (compile, H3 `<d>[English] …</d>`, subtitles, ASR checks, word counts: a
  contraction is one word). Expanding a contraction never gets a line past the source-verbatim check (it compares
  contractions expanded): to keep a source line's meaning, rewrite it in the character's own voice.
- **Compile.** `python3 lines/nalu/runtime/tools/screenplay_compile.py <EP>` writes the four legacy layers, so S2–S8 are
  untouched. S1 recompiles by itself when the screenplay is newer than the contract. Exit 3 = English twins missing:
  **always answer the request in the same run** -- translate every row of `<EP>_SCREENPLAY_EN_REQUEST.json`
  literally (object, hand, verb, who acts on whom) into `<EP>_SCREENPLAY_EN.json` (keep the existing rows) and compile
  again until exit 0, after every screenplay edit. An unanswered request stops S1 with
  `SCREENPLAY_EN_TRANSLATION_REQUIRED:<key>:<n>` before any gate runs; it is a translation request, never an S1
  integrity round. The Codex tick resumes you up to 3 times (≥ 30 min apart); after that S1 proceeds on the
  compiler's generic English (`SCREENPLAY_EN_FALLBACK_USED:<n>`, recorded) -- worse H3 prompts, so answer the request.
- **Derived, not authored.** One dialogue line = one shot. Action lines become the shot's `primary_action` /
  `business_en`, reaction beats `listener_reaction(_en)` or `lead_in_reaction(_en)`, props `props.reference_cards` and
  the per-shot `props`. The emotion comes from the line's parenthetical and the scene type (`（情绪=怒）` overrides);
  nothing rotates. Fields the screenplay does not give are marked `field_sources: fallback`.
- **Checks that replace the blacklists** (`lines/nalu/runtime/tools/screenplay_checks.py`):
  `SCENE_CARD_REPEATED` (goal / obstacle / turn pairwise distinct), `EMOTION_PERIODIC` (no 3–6 word cycle),
  `ACTION_TEXT_TEMPLATE` (no two action texts ≥ 0.6 similar), `GENERATOR_SCRIPT_PRESENT` are integrity;
  `NO_TOUCH_IN_TWO_PERSON_SCENE` (≥ 1 touch / handover naming both people) is taste; `ACTION_LINES_THIN` (≥ 1 action
  line per 3 dialogue lines) is advisory since 2026-12-12 (no revise round, never invent business the scene lacks); `PROP_UNDECLARED` / `PROP_UNUSED` are advisory.
- **Coverage (11-23 rules, vertical grammar 11-25).** One speaker per unit.  The compiler + director pass now set the
  sizes for 9:16 (E27: 29/35 units MEDIUM and 33/35 two people in frame read as recitation): a line defaults to an MCU
  single of the speaker; every multi-character scene still gets >= 2 two-person shots (OTS listener, a reaction
  two-shot, a silent two-person action -- DP9) but they are not the default; the scene's hardest line (`#转折`) gets the
  tightest shot and the scene's one slow push; no more than 2 consecutive units share size + framing.  Write reaction
  beats only after trigger lines (attack / reveal / turn / payoff, <= 2 per scene) and name the other person in an
  action line only when they really interact -- a named person is pulled into the frame.  One continuous small action
  is allowed while speaking; reactions sit on the in-frame listener or the first 1–2 s of the next line.
- **Performance — you author it (11-26, E28 review).** Under every on-screen line write an `@演` block:
  `@演 要=<what they want from the other right now> | 压=<what they hold back> | 漏=<the physical leak: a swallow,
  knuckles whitening, a breath that fails> | 裂=<where the protective layer cracks, by meaning: 到"救他"时……> |
  做=<concrete visible face / eyes / hands / breath> | 收=<the end state> | 听=<the in-frame listener's visible
  reaction>`; per character per scene an `@arc 名字=入场→出场` (anger protecting itself -> self-justify -> a crack ->
  the first break -> admission; one step at a time, each line starts where the last one ended).  Grief = leak +
  self-control + a relationship goal, never "tears streaming".  Stress / pauses go in the parenthetical
  (先救他三个字落重, 在一部分前停顿): the engine takes the trigger from there, never guesses.  Never write stutters into the
  line text.  Translate the `perf` rows as visible behaviour or intent -- never quote or point at the spoken words,
  a syllable, the voice or a time (H3 burns quoted words in as text); the `delivery` rows are the voice only
  (volume, pace, pitch, breath, pauses) -- never which words are stressed (the compiler already drops them).  Lines without `@演` fall back to a generic
  lexicon timeline and S1 sends the script back once (`SCRIPT_CRAFT_REVISE:PERFORMANCE_UNAUTHORED`).
  **Vocal texture tag (owner 2026-12-04, lab 特殊声音质感).** `声=` may open with one fixed tag, then 「：」 and the free
  description: `声=哭腔：越说越碎，最后半句只剩气`.  哭腔 / 发抖 / 气声 work (气声 plays as a hushed urgent whisper);
  含着食物 sparingly, never on a line the plot depends on; 嘟囔 is not supported (H3 cannot mumble -- it is played as a
  soft, low, under-the-breath line with clear words).  The compiler turns the tag into one fixed English sentence of
  the physical act plus its visible action (哭腔 -> tears, chin trembling), so do not write them again; a 哭腔 line gets
  a single on the crying face.  Use 哭腔 only where the character really cries (the grief rule above still holds).
  Only what a camera can see reaches the video model (1205 E17, 11-29: it SPOKE "underneath…" / "choice becomes the
  gift" aloud): 要 / 压 steer the director and review only; write 漏 / 裂 / 做 / 收 as body behaviour (eyes, hands,
  breath, posture, a held object), because an abstract 裂 ("terms replaces family") is dropped before H3.  A line too
  long for one ~5 s unit is split by the compiler at a sentence boundary into two shots; write long lines as two
  sentences, not one run-on.
- **Continuity first (11-30, 0899 E20: static tableaux, the key moment never shown, room / posture / props drifting,
  lines that did not answer each other).** Write each scene as one continuous piece of space and action:
  `@站位 阿拾=坐在长木案左端的矮凳上 | 缺耳老叟=站在长木案右侧 | 物=佛珠@阿拾.右手;铜镜@案上;户籍卷@木架上 | 门=后方石阶`
  (every multi-person scene; every prop a line names must be placed here); under every line or silent shot
  `@接 应=它回应上一句的什么 | 入=第一帧已经在进行的动作 | 出=最后一帧仍在进行的动作 | 物=道具换手后在哪 | 姿=阿拾=站` --
  the next shot starts from this `出` (cut on action: 递镜 -> 接镜 -> 翻镜 -> 镜中的脸), never 停住 / 定住; the scene's key
  visual moment as `@关键 看见=铜镜里映出阿拾自己的新脸… | 谁=阿拾 | 反应=呼吸停了一拍…` right after the line on which
  the character looks (the engine adds the point-of-view insert and the reaction; do not let a character announce
  what we have not seen yet); every later scene opens with `@过场 …` (what visibly shows the time / place passage),
  and the last line of a scene should hand the next scene its subject (死透了，才好上户籍 -> 户籍拿来); show every
  entrance in an action line (陈七从石阶走下来); every line answers the one before (self-check with `应=`), and in each
  exchange the listener reacts in frame at least once. Translate the `flow` rows as actions in progress ("is pushing
  the pouch across the table"), never a feeling or the spoken words. Missing pieces come back once as
  `SCRIPT_CRAFT_REVISE:CONTINUITY:<codes>`. Format: `docs/knowledge/SCREENPLAY_FORMAT_V1.md` *Continuity*.
  State ledger (11-30): give every door / window its state in `@站位` (`门=石阶顶上的木门·关`) and write each change
  (`@接 景=门:开`, or 推门 in the action) — the next shot starts from it; write `看=人:看谁/看什么` when a character
  looks at something other than the person they talk to (a mirror, a paper); nobody looks into the camera unless you
  write `看=X:镜头`. Every prop that moves gets `物=` so the engine knows where it is at each shot's first frame.
- **Clean action lines (11-26).** Action lines, `@see` and `（画面）` describe acting, intent and visible business --
  never engine rules: no 首帧 / 画面外 / 入画 / 镜头 / 机位 / "不让X进入画面" (the engine handles first frames, framing and
  prop visibility; such clauses are dropped and reported, `SCRIPT_CRAFT_REVISE:RULE_TALK`).  One thing per character
  per shot: the action line, the `@演 做` and the `@see` business must not contradict each other (the shot's own action
  line wins).
- **Beats (11-25, script doctor; warnings `DOCTOR_*`, never blocking).** Opening in ~35 s: abnormal event ->
  immediate goal -> deadly rule -> time-limited obstacle -> identity / information reversal -> unanswered question.
  Every world fact changes someone's situation now; the obstacle character has their own interest; the reversal lands
  on visible evidence or an action; the ending enlarges the question; no monologue / narration / dialogue without a
  result; "he is in pain" becomes a choice he must make on the spot.  Fewer beats per episode -- let the central
  conflict build across a scene instead of covering six plot points in one or two lines each.
- **Silent units (11-25, E27 S01: 4 of 9 units were unreadable silent procedure inserts).** `（无声）` only for a beat
  the viewer reads at a glance: a reveal, a payoff, an attack, an entrance / exit, a reaction close-up (`#反应`, <= 3
  per episode), the music passage (`#音乐`, one <= 8 s per episode).  Small physical steps are written into the
  adjacent dialogue shot's action and done while speaking or listening (S7 cuts a dialogue unit to its words).  The
  compiler folds an untagged (or `#转折` / `#招牌`-only) silent shot into the adjacent line when it fits (<= 2 action
  sentences, 72 characters), merges two silent shots in a row, and warns about the rest (`SILENT_PROCEDURE_KEPT`,
  `SILENT_RUN`, `SILENT_UNITS_OVER`: > 1 per scene).  The first ~10 s show who / where / what is at stake
  (`OPENING_*` warnings).
- **What the viewer must see (11-25, 脑补).** A novel leaves the reader to imagine; video must show it.  Per scene
  write `@see 赌注=… | 关系=… | 环境=… | <name>=…`: the stakes and relationships as visible evidence (props, wounds,
  positions, who blocks whom), the environment's state and sensory specifics (rain on hair, breath, lantern light, wet
  stone), each character's own physical business and behaviour this scene; before a key shot a `（画面）…` line of
  what exactly is seen.  Never faces or looks (identity comes from the reference images).  They reach the H3 prompt
  as concrete English sentences (with their twins) and the keyframe as static facts; a missing `@see` is a warning.
- **Character voice (11-25).** Each main character has a distinct voice -- diction, rhythm and one verbal habit
  (`SERIES_CARD` `voice` + `verbal_habit`); every line carries subtext and an intent and changes the other person's
  situation; no exposition lines.  Script-doctor warnings: `DOCTOR_VOICE_UNDECLARED`, `DOCTOR_VOICES_ALIKE`,
  `DOCTOR_EXPOSITION_LINE`, `DOCTOR_LINE_LANDS_NOWHERE`, `DOCTOR_QUEST_LINE`.
- **Subtext, not quests (11-26, E28 review).** No quest-giver exchanges (「想压住邪气，得用清风神草」「青玄那里就有，我可以去找他」:
  a need, where the item is, who has it, "I can go and find him").  Self-check every line: does it press on the other
  person -- a demand, a refusal, a bargain, a threat, a dig -- and change their situation now?  If it only hands over
  information, rewrite it so the information rides as subtext (she refuses his help and names the price she will pay;
  he names the danger to make her back off).  Every speaker with >= 2 lines needs `voice` + `verbal_habit` on
  `SERIES_CARD.yaml`; when S1 returns `SCRIPT_CRAFT_REVISE:SERIES_CARD_VOICE_MISSING:<names>`, add them for those
  characters once (free; change nothing else on the card) and write their lines in that voice.
- **Scene card cost / result shot (2026-12-07).** Every `@card` also carries `cost=` (what the character risks or
  pays in this scene) and `result_shot=` (the image that lands the outcome: who holds what, who stands, who kneels);
  the scene's last shot ends on that image.
- **English lines (`dialogue_language: en`, 2026-12-07; the intern's breakdown of 6 ReelShort EP01s).** First
  conflict by 10-15 s; story beats every 10-30 s -- a gap over 30 s comes back once as `SCRIPT_CRAFT_REVISE:DEAD_GAP`
  (cut the repeated Q&A, re-stated information and waiting); power shown through props and decision moments (the
  bill, the ring, the helmet, the offer, the refusal, the punishment); suspense on who knows first and who will
  believe; listener / reaction shots about 30-45 %; one stressed word per line in `@演` (`重=never`), carried into
  the H3 Delivery.
- **Research-report craft (owner 2026-12-03; the intern's breakdown of 8 benchmark short dramas).** Writing rules
  only -- no extra shot, no extra credit, nothing blocks; the engine records the numbers.
  - *Opening checkpoints:* a concrete on-screen event (an action, an object, an entrance -- not an explanation) by
    3 s, 10 s and 30 s of the cut, and the first clear conflict or contrast inside the first 10 s, tagged `#攻击` or
    `#揭示` (compile `report.opening.checkpoints` / `first_conflict`; late = warning `OPENING_CONFLICT_LATE`).
  - *Cut to the listener at every information change* (reveal, threat, deal, reversal): the speaker finishes the
    whole line, then we see the person it lands on. Write the listener's own action line, then `[X 反应：…]`, then X's
    reply -- it compiles to the reply's `lead_in_reaction` and the director frames that shot on X's face
    (`director.reaction_cut`); no reply -> a `#反应` close-up (<= 3 per episode). Only information-change beats,
    <= 2 per scene; reaction shots about 15-35 % of the episode (`REACTION_SHARE_LOW/HIGH`,
    `INFO_BEAT_NO_REACTION`, advisories).
  - *Evidence close-up (物证特写):* land key information on a hand and a prop (ring, coin, document, token): after the
    reveal / reversal line use the scene's `@关键 看见=… | 谁=… | 反应=… | 物=…` or one `（无声）<hand + object> #插入`;
    the director frames it CLOSE_UP (`director.evidence_insert`, <= 2 per episode, exempt from `SILENT_UNITS_OVER`).
  - *Purposeful silence:* stretches with nobody speaking, carried by action and looks, about 15-30 % of the runtime
    (`NO_DIALOGUE_SHARE_LOW/HIGH`, estimated by the director pass). Put it in the reaction openings, the evidence
    close-ups, entrances / exits, `@过场` and the final image -- not in extra `（无声）` procedure shots; every silent
    stretch shows a change. It does not loosen the pacing: a payoff still every 20-30 s, and the silence is often the
    held breath before a payoff or the reaction after it.
  - *Pick up the previous episode's last image:* the first shot continues the last shot / action of the previous
    episode's final scene (`<prev>_SCREENPLAY.md`) -- the same action, object or person -- and pays the cliffhanger
    off within 5 s (craft standard S-07); never replay the previous episode or add a recap.

## Camera grammar (CAMERA_GRAMMAR_V1)

Landscape 16:9 series (`generation.aspect_ratio: "16:9"`, locked per series, owner 2026-12-02): the shot-size and
two-shot defaults below are portrait rules; a landscape series follows `docs/knowledge/LANDSCAPE_16x9_CRAFT_V1.md`
(over-the-shoulder shot / reverse shot on one axis, side-by-side two-shots, >= 3 two-person units per multi-character
scene, CU+MCU <= 65 %).  Pacing rules are unchanged; no new blocking check.

`finalize` stamps `"camera_grammar_policy": "CAMERA_GRAMMAR_V1"` on every newly sealed contract. It adds no
blocking check; direct the episode the way people watch films:

- The camera does not have to move. A no-dialogue shot may be `LOCKED` or a slow `DOLLY` `PUSH_IN` when someone
  performs inside the frame, or when it is a short evidence insert. Do not move the camera to avoid a
  static shot, and do not alternate directions for their own sake.
- Move the camera only for a reason: follow a moving subject, reveal what comes next, emphasise a beat, or a
  character's point of view. Never sweep across empty space or let the subject leave frame and return.
- No establishing shots (NALU_CRAFT_STANDARD_v1 C-01, line owner 2026-11-17): enter every location inside the
  conflict; the first two-shot of the conflict (an over-the-shoulder `MEDIUM`) gives the geography. `MCU`/`CU`
  dominate; `WIDE` / `MEDIUM_WIDE` at most ~3 per episode and only when the space itself is the drama (a chase, the
  distance of a stand-off, the creature appearing). At most three consecutive shots at the same `shot_scale`.
- Do not cut on every line of a dialogue scene, and do not put two people in frame while one of them speaks
  (line owner 2026-10-23; four lab runs: H3 turns/pushes the camera to the speaker, drops the listener, and ghosts
  or duplicates a person who is both in the opening frame and a face reference). One H3 unit carries one speaker (LINE_UNIT; under SCENE_CHUNK this holds per `[Shot N]` of a 10-15 s chunk with <= 3 speakers -- the engine's `H3_UNIT_MODEL.json` lock decides, 2026-12-08).
  The one-speaker rule governs SPEAKING units only. (1) Speaking shots show the speaker as the only front face and
  the only one speaking: a single, or (line owner 2026-11-23) an over-the-shoulder whose non-speaking listener is a
  back-of-head / shoulder figure — list that listener in `cast` with `face_visibility: "BACK_AND_SHOULDERS_ONLY"`
  (the `<PART>_ONLY` / `FACE_OUT_OF_FRAME` vocabulary the H3 prompt renderer reads as "only X's back and shoulders in
  frame; X's face is not shown" -- a free-text value such as `BACK_OF_HEAD_OTS` is NOT read and would put a second
  full face in the prompt) and as `dialogue_listener_id`; one speaker's consecutive lines stay in one shot.
  (2) Two-shots / group shots whenever nobody speaks: a silent stand-off, a physical reaction, and EVERY silent
  action unit whose action has a target — list both people in `cast` (each with its `face_visibility`), the other
  person as `target_entity_id` with `interaction_mode` ≠ `NONE`, and a prop card (`props.reference_cards` /
  `non_character_entities`) for every named prop the action uses (the dagger, the ledger, the handkerchief). Every
  scene with two or more characters needs at least two such two-person / group shots (DP9 above). (3) Rhythm: the first shot is already the conflict (no silent
  two-shot first), play the lines in singles, cut tighter at the turn, give the hardest line the tightest shot, and
  after every payoff cut to the loser's or an onlooker's silent close-up reaction. (4) L-cut: a silent reaction shot that directly follows a
  dialogue shot (next unit) may set `prompt_spec.transition.sound_bridge_from_previous_seconds` (0.3–2.0): S7 cuts the
  speaker's picture that much earlier and lets the line (and its subtitle) finish over the reaction, the reaction's own
  sound ducked to ambience. Omit it for a plain cut. Vertical silent two-shots: stack them front/back
  (over-the-shoulder), never two people pinned to the left and right edges. No extra cost: no multi-take, no post fixes.
  (5) During a spoken line the speaker's eyes stay on the listener (or just off-lens toward the listener's side).
  The engine writes the eyeline into the H3 prompt and the keyframe (line owner 2026-10-26, lab E05: "eyes on the
  listener" alone made speakers stare into the lens): "<name> looks just off the lens to the left/right, at
  <listener>, never into the camera"; the two singles of a shot/reverse pair look to opposite sides. To fix the
  side, add `role_semantic_disambiguation.dialogue_listener_screen_side: LEFT|RIGHT` (the listener's screen side).
  Never write the speaker turning to look at a window / door / off-screen object, or "eyes fixed on X", inside a
  speaking shot: H3 pans to reveal what they look at and loses the speaker (line owner 2026-10-24, lab Holmes E03).
  A look at something gets its own silent shot, or an insert of the thing.
- **`craft_profile: BILI_V1` series only — TV coverage (line owner 2026-11-23, Bilibili benchmark ep2 + ep3,
  `docs/knowledge/CRAFT_PROFILE.md`; every other series ignores this item and keeps the rules above).** The L4
  director pass (`lines/nalu/runtime/tools/director_pass.py`, run at S1) frames your shots; it never changes a line,
  an action, a prop or the order (`DIRECTOR_CHANGED_CONTENT` is integrity).
  (1) Dialogue default: one speaker per unit, the listener stays in frame — over-the-shoulder
  (`face_visibility: OTS_LISTENER`, back of the head and one shoulder) or a soft-focus profile (`SOFT_PROFILE`);
  never two sharp front faces while one speaks; the listener's mouth stays closed. Declare the listener as
  `dialogue_listener_id`; the director adds the OTS row when you leave it out, and keeps whatever you declare.
  (2) While speaking, ONE continuous small action is allowed (holds, eats, rubs hands, adjusts glasses or
  sunglasses, turns a token, rubs the neck, wipes tears, counts on fingers): write it in the shot's action with the
  hand and the object. A large action (enters, walks, grabs, shoves) still gets its own shot.
  (3) Camera locked by default; ONE slow push-in per scene (about 10 %), on the line you mark as the scene's
  hardest: `prompt_spec.hardest_line: true` on exactly one speaking shot per scene (a `beat_role: TURN` line is
  used when nothing is marked). H3 does not obey a push sentence reliably, so S7 performs it as a digital, face-centred
  crop-zoom (up to 10 %, eased) before the subtitles; S7 never stabilises it away. Nobody changes posture in a BILI_V1
  unit unless its action says so (the prompt holds the first-frame posture). An object-first entrance (`prompt_spec.object_first`)
  is that scene's one move instead.
  (4) Reactions (owner's cheap rule): after every `ATTACK` / `REVEAL` / `PUNCHLINE` / `TURN` / `PAYOFF` line the
  person it lands on reacts — (a) in the same shot as the in-frame listener (`action.listener_reaction` +
  `listener_reaction_en`; hands and props are fine), else (b) in the first 1–2 s of that person's next line
  (`action.lead_in_reaction` + `lead_in_reaction_en`; the director adds 1.5 s to that shot), else (c) a dedicated
  silent reaction close-up (`beat_role: REACTION`, ≥ 4 s billed): at most 3 per episode, only after a `REVEAL` /
  `TURN` / `ENDING` beat. S1 taste codes `REACTION_BEAT_UNCOVERED`, `DEDICATED_REACTION_OVER` (revise loop, then
  admitted). Keep the `sound_bridge_from_previous_seconds` L-cut onto a reaction.
  The director also adds at most 3 authored cuts / reverse angles per episode (turn first, then reveals, payoffs),
  each worth one more start keyframe; your own authored cuts count toward the 3. A reaction also counts when your
  action line already shows the person it lands on reacting in frame, or when their own next line follows.
  (5) Silence: one music passage per episode — 3–4 silent shots tagged `beat_role: MUSIC_PASSAGE`, ≤ 8 s together;
  other silent runs ≤ 4 s. The dialogue-time ratio is reported against 50–75 % and no longer fails (the 0.75 floor
  does not apply).
- **Comic beats are played straight** (`craft_profile: BILI_V1` series only; same benchmark; only where the source or the series is comic — never turn a
  serious series comic). The characters never know it is funny: absurd or petty stakes said with full melodrama
  (tears, oaths, slow push of emotion), deadpan against hysteria (one explodes, the other answers flat), and an
  argument that escalates by ever more specific evidence (names, numbers, a remembered detail) until the most
  specific line tops it; a timid or literal-minded third voice deflates it. The joke lands on the listener's silent
  reaction, not on a mugging face, a caption, a sticker or a cartoon sound.
- Every on-screen spoken line is written to take about 3.5 s to say (English ~9–11 words, Chinese ~14–16
  characters; line owner 2026-10-29, lab E08: with the 4 s HopsAPI minimum, shorter lines made H3 invent speech that
  S7 trimmed away, 96 s final instead of ~110 s). A shorter line gets a performed action in the same shot or is
  merged with the same speaker's next line. Speaking shots stay 4–5 s. Author ~115–120 s of shots so the episode
  lands at ~110 s after the trims.
  **Superseded 2026-11-02 (line owner, lab 化神 E01): keep the source's short lines; never pad a line to the 4 s floor.**
  Generation still requests 4 s; S7 cuts to the performance (`tools/performance_cut.py`: first scripted word − 0.15 s
  to last scripted word + 0.4 s, invented speech / a repeated line / talking in a silent unit cut away at the head or
  tail, min 1.2 s). Aim ~2–3 s per short shot in the edit. One speaker's CONTINUOUS_ACTION same-setup lines run back
  to back (no per-line 4 s slot). A line under 2.8 s is only an advisory (`SHORT_LINE_OK_S7_CUTS_TO_PERFORMANCE`,
  writer self-check advisory `R11_SHORT_LINE_OK_S7_CUTS`).
- One speaker's consecutive lines are ONE take (line owner 2026-11-01, lab Holmes E12 long-take test: a continuous
  12–14 s take of a monologue with a silent insert between groups played far better than one shot per line). Keep
  writing one ~3.5 s line per shot, but give those shots the SAME locked `camera_plan` (`shot_scale`,
  `camera_height`, `camera_side`, `motion_family: LOCKED`, `motion_direction`, `start_framing` identical) and
  `CONTINUOUS_ACTION` between them — never author a cut between two consecutive lines of one speaker. (Several lines
  of one speaker in one shot, one `Name：line` per row, are also fine; timed by their sum.) The grouper makes them one
  video unit of at most 12 s (H3 maximum 15 s). After about 8 s of one speaker's
  same-setup lines write a silent 1.5–2 s listener reaction (or evidence insert; `MOTIVATED_CUT` / `REACTION_CUT`,
  `target_seconds` 1.5–2: generated at 4 s, S7 keeps the window where it peaks), then return to the SAME setup (same
  `camera_plan`, `MOTIVATED_CUT` in); the engine reuses the earlier group's keyframe (no new image). The engine still
  splits a take at 12 s at the latest (H3 maximum 15 s). A change of speaker, of camera setup or an authored cut starts a new unit. Warnings only:
  grouping `writer_warning: MONOLOGUE_CUTAWAY_REQUIRED`, self-check `R12_MONOLOGUE_CUT_BETWEEN_LINES`,
  `R12_MONOLOGUE_OVER_12S_ADD_CUTAWAY`.
- Optional `prompt_spec.beat_role` (NALU_CRAFT_STANDARD_v1 S-02/S-05): `SETUP` (the provocation a payoff answers),
  `PAYOFF` (the visible power / information flip), `REACTION` (the silent close-up right after a payoff). S7 cuts a
  silent reaction to 1.5–2.5 s and any other silent shot to 2–3 s around the take's motion peak (free; never below
  the episode's runtime floor). Write silent action from frame 0 so the peak lands inside that window. Omitted =
  treated as an ordinary silent shot.
- Write the cuts the script implies: `internal_transition_authoring.transition_mode` `MOTIVATED_CUT` /
  `REACTION_CUT` / `MATCH_CUT` / `HARD_CUT` (or a scene change) makes the next video unit open on its own
  keyframe, a clean cut; continuous modes keep the previous unit's real tail as the start frame.
- Dialogue shots may add `prompt_spec.action.performance.delivery_en` (optional): one short English sentence of
  emotion + how the line is said, e.g. `"cold and contemptuous, low and clipped, a beat of silence before the
  second sentence"`. H3 reads it instead of the generic brisk-delivery line; without it, a common `emotion` word
  (厌/怒/冷/疑/…) is mapped to English, otherwise the generic line stays.
- Dialogue shots may add `prompt_spec.action.performance.business_en` (optional, PERFORMANCE_VARIETY_V1): one
  English verb phrase of the speaker's concrete physical business + micro-expression for this beat, motivated by its
  intent (`"adjusts one cuff, eyes still on him"`, `"glances away, then back"`, `"takes a half step closer"`).  No
  gesture family twice within 4 dialogue beats or more than twice per scene; never the stock "both palms spread
  outward / open-arms shrug" unless the beat is a shrug or a plea; face-only business in close-ups; no props that are
  not in the shot.  Characters may carry `character_entities[].mannerisms` (1-3 English verb phrases).  Without it
  the engine picks a non-repeating business (tools/performance_variety.py) and gives listeners reactive business.
- Optional `"h3_prompt_style": "DIRECTOR_PROMPT_V2"` (contract top level) switches the episode's H3 units to the
  director-style prompt (docs/knowledge/H3_SCRIPT_ADAPTATION_GUIDE.md §7b); absent = the current prompt, unchanged.
  Under it, dialogue shots may add `prompt_spec.action.listener_reaction_en` (optional): one English sentence of what
  the listener(s) do while the line is spoken, or `{<character_id or English name>: sentence}` per listener; without
  it the listener "listens without speaking, holding the speaker's gaze".
- `craft_profile: BILI_V1` series only (docs/knowledge/CRAFT_PROFILE.md, CHANGE_SPEC WP4): H3 units default to
  DIRECTOR_PROMPT_V2, and every Chinese field the H3 prompt needs carries its English twin, written in the same
  run — `action.primary_action` → `action.business_en`, `action.listener_reaction` → `action.listener_reaction_en`,
  `action.lead_in_reaction` (what the next speaker visibly does in the first ~1.5 s, before the line) →
  `action.lead_in_reaction_en`, `performance.delivery` → `performance.delivery_en`, a prop `description` →
  `description_en`. Translate literally: keep the object, the hand, the verb; no paraphrase into mood words. A
  missing twin is the S1 integrity finding `EN_TWIN_MISSING:<shot>:<field>`. A shot prop row
  (`prompt_spec.props[]`) may name its holder (`holder_id`) and `hand` (left | right | both); H3 then reads
  "<Owner>'s <hand> holds <description_en>". Authored `microexpression_design` / `contact_point` /
  `performance.body_sync` are stated in the V2 prompt (a builder template is not).

Under this policy the S1 static design gate reports its old forced-motion rules (R1–R4, R6, R7) as
`advisories`; they never block.

For MiniMax-H3 episodes, adapt the script to what H3 can shoot: `docs/knowledge/H3_SCRIPT_ADAPTATION_GUIDE.md`.

## Provenance and privacy

The installed TalentHub agent id is `ai-drama-factory`. The provider is the
actual author: `codex` (model from `CODEX_MODEL`/`--model-id`) or `storyclaw`
(model and task/session id from the host run).
Allowed model ids come from the project's private configuration. Generic names
such as `auto`, `opus`, or `default` are not provenance.

The source, input bundle, four layers, lexicon, receipts, lease, and seal stay
inside the private project root. The public repository and TalentHub workspace
contain only this contract, schemas, tools, and empty templates. A chat message,
an unsealed file set, or a self-written PASS cannot authorize S1.
