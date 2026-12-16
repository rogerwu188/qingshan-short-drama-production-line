# Background-music library

Since 2026-12-15 an episode's music comes from a prebuilt library instead of a paid music task per cue (8 credits each,
16–24 per episode, and the provider sometimes failed).

## What is where

| Part | Place |
|---|---|
| Labels, loop points, sha256, credits, listening notes | `lines/nalu/runtime/configs/BGM_LIBRARY_V1.json` (repository: no audio, no links) |
| Audio (160 Opus files, about 240 MB) and `CREDITS.json` (source pages) | `~/nalu_assets/bgm_library/` on each machine, outside the engine checkout; `$NALU_BGM_LIBRARY_DIR` overrides |
| Choosing, fitting, credits | `lines/nalu/runtime/tools/bgm_library.py` |
| Preparing a delivery (workstation only) | `lines/nalu/runtime/tools/bgm_library_prepare.py` |

The audio must never be committed: the repository is public and several licences forbid passing the files on.

## How a cue gets its track

1. **S6 `source-plan`**: setting → family, mood → track. The family is the series' style family; a republic-era, campus,
   family-life or science-fiction story is recognised from its text and gets its own family (or set
   `project.bgm_style_family` to `republic_era`, `campus_youth`, `family_life` or `sci_fi`). The dialogue language plays
   no part.
2. Each track lists the moods it can play with a cost, from the collector's label and a blind listening pass, plus a
   `rank` (quality, how it sits under a line, whether it sounds like its setting). Lowest cost wins; an episode with a
   comic cue leans to playful tracks for its other moods. A track never plays
   twice in one episode, and one used in the last three episodes gives way to its variant, then to a related mood or
   family. A Chinese-period series never borrows from the piano families.
3. The file is sha-checked and copied into the episode's work folder. Re-entering S6 keeps the same track, and S7 does
   not need the library any more.
4. **S7 `qa`** renders the track to the cue's exact length. It loops at a seam checked when the library was prepared. On
   a cue that fades out, the track's own ending lands on the cue's end; on a story stop it is cut at the stop.

Ducking, levels, coverage and hard stops are the same code as for generated music.

## Going back to generation

`"project": {"bgm_library": "off"}` in `qingshan.json`. With the library on, only a cue without a usable track (library
missing or damaged, nothing suitable) is generated. The library never blocks an episode. Music an episode has already
paid for is always used.

## Credits

Each mix writes `<EP>_MUSIC_CREDITS.json` and `.txt`; S7 copies both to `deliverables/<EP>/`. The text file is ready to
paste. The X2C publisher adds its first line (tracks whose licence asks for attribution) to the description, within the
2000-character limit.

## A new machine

    python lines/nalu/runtime/tools/bgm_library.py install --from bgm_library_v1.tar   # copies, then verifies sha256
    python lines/nalu/runtime/tools/bgm_library.py status

The tar is kept by the line maintainer. Until it is installed the machine generates its music as before.

## A new delivery

    bgm_library_prepare.py analyse  --source <wav folder + library.json> --out <dir>
    bgm_library_prepare.py manifest --source <same> --out <dir> --listen <listening notes json>
