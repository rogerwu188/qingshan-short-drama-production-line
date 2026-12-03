# ROAN ad-segment fonts (skills/nalu-claude-code/scripts/roan_ad.py, SD-AD-3)

From the official Google Fonts repository (`github.com/google/fonts`, `ofl/<family>/`, downloaded 2026-12-03),
licensed under the **SIL Open Font License 1.1** (`licenses/`).  Used only to draw the ROAN ad card.

| file | family | weight | changes |
|---|---|---|---|
| `NotoSansSC-Black-GB2312.ttf` | Noto Sans SC (variable `wght`) | 900 (headline) | instance + subset |
| `NotoSansSC-Regular-GB2312.ttf` | Noto Sans SC (variable `wght`) | 400 (small text) | instance + subset |
| `SpaceGrotesk-Bold.ttf` | Space Grotesk (variable `wght`) | 700 (roan.life, room number) | instance |

The 700 weight is `../poster/NotoSansSC-Bold-GB2312.ttf`.  Subsets keep ASCII, Latin-1 / Latin Extended-A,
all of GB2312 and the CJK punctuation the card uses (fontTools `subset`, layout features kept, hinting dropped).
Every file is sha256-pinned in `roan_ad.FONTS`; a file that does not match, or a string a face cannot draw,
switches to the glyph-checked chain of `lines/nalu/runtime/tools/text_glyphs.py` (never tofu).
