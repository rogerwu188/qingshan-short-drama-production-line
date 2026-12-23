#!/usr/bin/env python3
"""SCREENPLAY_V1: the writer's Chinese prose screenplay + light YAML -> the legacy four S1 layers.

Owner 2026-11-23 (Bilibili benchmark ep2 + ep3, ``~/nalu_lab/bili_work/CHANGE_SPEC.md`` WP2).  Under ``craft_profile:
BILI_V1`` with ``writer_format: SCREENPLAY_V1`` the writer (Codex) no longer fills the 40-field contract with a
generator script (``build_<ep>_layers.py`` -- the source of rotating emotions, "gesture variation N" and identical
scene plans).  It writes four small files under ``workflow/claude_writer_agent/scripts/``:

* ``SERIES_CARD.yaml`` (once per series): premise, engine, per main character want / fear / voice /
  ``signature_business`` / ``signature_prop`` / palette (WP6 reads the signature fields);
* ``<EP>_OUTLINE.md`` (L1): prose plus one fenced ``yaml`` block (main / secondary event, must-land facts, hook, end
  hook, ``plot_events``, ``cut``, ``knowledge`` rows for WP6);
* ``<EP>_SCREENPLAY.md`` (L2 scene cards + L3 prose screenplay; the compile input, ``docs/knowledge/
  SCREENPLAY_FORMAT_V1.md``);
* ``<EP>_CAST_PROPS.yaml``: cast -> entity ids, props (owner, hand), locations (time, weather, light, set pieces,
  ambience), ``ledger`` (WP6).

``compile_episode`` turns them into ``<EP>_NARRATIVE_CANONICAL_v1.md``, ``<EP>_DIRECTING_SCRIPT_v1.md``,
``<EP>_GENERATION_CONTRACT_v1.json`` and ``<EP>_manifest_v1.json`` so S2-S8 are untouched.  Rules:

* one dialogue line = one shot (``beat_role: LINE`` unless tagged); an action line attaches to the next line's shot
  (or back to the previous shot when its subject just spoke and the next line is someone else's); a trailing
  action block or a ``（无声）`` line is its own silent shot -- kept only when it carries a readable beat (a beat tag,
  an entrance / exit), else folded into the adjacent line (``apply_silent_policy``, E27 2026-11-25);
* ``@see`` (stakes / relations / environment / each character's business) and ``（画面）`` lines become
  ``prompt_spec.visual`` (+ English twins): what the viewer must SEE (E27 脑补);
* a reaction beat ``[X 反应：...]`` becomes ``listener_reaction`` (+ ``listener_reaction_en``) on the shot it
  follows, or ``lead_in_reaction`` on the next shot when nothing precedes it (WP3 decides the final placement);
* props (``{道具 名 @人.手}`` or YAML) become ``props.reference_cards`` and every shot's ``props`` list;
* ``@card`` becomes ``pacing.scene_plan`` (objective / conflict / physical_action = goal / obstacle / turn, plus
  ``source_detail_ids``, ``scene_type``, ``mirror_of``, ``mood``) and the ``screenplay_v1`` block the
  anti-template checks (``screenplay_checks.py``) read;
* the emotion is DERIVED (parenthetical cue -> lexicon word, else the scene type, else the line's punctuation);
  ``（情绪=怒）`` overrides.  Nothing rotates, because nothing cycles;
* every zh field H3 needs has an ``_en`` twin from ``<EP>_SCREENPLAY_EN.json`` (Codex translates the request rows
  this compile writes to ``<EP>_SCREENPLAY_EN_REQUEST.json`` in the same run; keyed by the zh text's sha, so an
  edit re-requests only what changed);
* a field the screenplay does not give is filled from the line itself and recorded in
  ``prompt_spec.action.field_sources`` as ``"fallback"`` (WP7 reports the share).

Pure functions + a CLI (``python3 screenplay_compile.py <EP> [--scripts-dir D] [--check]``).  Standard library
only (the light YAML subset parser below; JSON is accepted wherever YAML is).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import performance_timeline as _ptl  # noqa: E402 -- same directory (E27 2026-11-25 micro-performance)
import continuity_plan as _cont  # noqa: E402 -- same directory (CONTINUITY_V1, 0899 E20 2026-11-30)
import vocal_texture as _vt  # noqa: E402 -- same directory (vocal texture tags, lab 2026-12-04)
import rare_chars as _rare  # noqa: E402 -- same directory (rare characters in dialogue, owner review 2026-12-05)
import action_beats as _ab  # noqa: E402 -- same directory (ACTION_BEATS_V1, Mac line L02 owner review 2026-12-08)

SCHEMA = "nalu.screenplay_compile.v1"
BLOCK_SCHEMA = "nalu.screenplay_v1.block.v1"
EN_SCHEMA = "nalu.screenplay_en.v1"
EN_REQUEST_SCHEMA = "nalu.screenplay_en_request.v1"
LEXICON_PATH = _HERE.parent / "configs" / "PERFORMANCE_EMOTION_LEXICON_v1.json"
SCREENPLAY_LEXICON_PATH = _HERE.parent / "configs" / "SCREENPLAY_LEXICON_V1.json"
TOOL_ID = "lines/nalu/runtime/tools/screenplay_compile.py"
SILENT_SECONDS = 4.0
FALLBACK = "fallback"
AUTHORED = "screenplay"

# --- silent units policy (E27 2026-11-25, line owner: "开头有很多意义不明的没有台词的高频切镜头") -------------------
#: 1101 E27 S01 opened on 9 units, 4 of them silent 2.5-3 s procedure inserts (sword caught, rope cut, rope falls,
#: collapse) the viewer could not parse.  A silent unit must carry a beat the viewer can read (a reveal, a payoff, an
#: attack, a reaction close-up, the music passage, an insert the writer tags); a plain physical step -- also one
#: tagged only ``#转折`` -- is folded into the adjacent dialogue unit (the character does it while speaking or
#: listening).  Never a gate: what cannot be folded safely stays and is reported as a warning.
SILENT_READABLE_TAGS = frozenset({"揭示", "爽点", "笑点", "结尾", "钩子", "攻击", "音乐", "静默", "插入", "反应", "先物"})
#: owner-approved wordless units outside the per-scene count: the <= 8 s music passage, the <= 3 reaction close-ups
SILENT_EXEMPT_TAGS = frozenset({"音乐", "反应"})
SILENT_PER_SCENE_MAX = 1
#: a dialogue unit takes at most this many action sentences / characters of action after a fold (2-6 s H3 unit)
FOLD_MAX_ACTIONS = 2
FOLD_MAX_CHARS = 72
#: the first ~10 s of an episode must make who / where / what is at stake visible
OPENING_WINDOW_SECONDS = 10.0
#: research report 2026-12-03 (8 benchmark series): a concrete on-screen event by 3 / 10 / 30 s of the cut and the
#: first clear conflict or contrast (a tagged beat) within 10 s.  Recorded in report.opening; one warning, no gate.
OPENING_CHECKPOINTS = (3.0, 10.0, 30.0)
OPENING_CONFLICT_ROLES = frozenset({"ATTACK", "REVEAL", "TURN", "PAYOFF", "PUNCHLINE"})
OPENING_CONFLICT_MAX_SECONDS = 10.0
#: English lines (intern's ReelShort EP01 breakdown, 2026-12-07): the first conflict lands at 10-15 s
OPENING_CONFLICT_MAX_SECONDS_EN = 15.0
#: English lines: 5-8 story beats per EP01, mean gaps 9-32 s; the longest dead gaps (17-72 s) are repeated Q&A or
#: waiting.  A gap between consecutive story beats longer than this is flagged and sent to the writer once
#: (SCRIPT_CRAFT_REVISE:DEAD_GAP through the existing one-revision loop; advisory, never a gate)
DEAD_GAP_MAX_SECONDS_EN = 30.0
#: the tags that count as a story beat for the dead-gap clock (a conflict / reveal / turn / payoff / joke / hook)
STORY_BEAT_ROLES = frozenset({"ATTACK", "REVEAL", "TURN", "PAYOFF", "PUNCHLINE", "HOOK", "ENDING"})
#: 重= on an English line also reaches the H3 Delivery ("landing the stress on \"never\"").  Lab A/B 2026-11-26
#: (zh lines): a Delivery naming the stressed words went with burned subtitles more often; the S6 burn check is the
#: safety net.  Set False to keep the mark in the data only.
STRESS_IN_DELIVERY_EN = True
#: an unanswered visual English twin (advisory text): the prompt simply omits it, the compile never stalls on it
VISUAL_EN_NONE = "(none)"

# --- runtime budget after folding (E27 2026-11-25, coordinator: folding shortens the cut) ---------------------------
#: S7 cuts a dialogue unit to its words and a silent unit to its 2-3 s peak, so the nominal target_seconds (4 s per
#: shot) over-states the cut.  Calibrated on 1101 E27 (measured release timeline): 26 dialogue units cut to 79.4 s
#: against 82.0 s of derived line seconds (mean -0.1 s), 9 silent units to 27.7 s (3.1 s each); the model gives
#: 109 s for the 107.1 s that shipped.  The release holds below 0.85 x the brief target (final_fix_round
#: RUNTIME_MIN_RATIO); the writer is warned below 0.95 x so a fold-shortened script is deepened with scene content
#: (more exchanges, a developed conflict), never padded with silent inserts.  Warning only.
CUT_SILENT_SECONDS = 3.0
#: an action of one character on another that no adjacent line frames gets its own short shot (owner 2026-12-04)
INTERACTION_SHOT_SECONDS = 3.0
CUT_REACTION_SECONDS = 2.0
CUT_MUSIC_SECONDS = 2.0
RUNTIME_DEFAULT_TARGET_SECONDS = 90.0    # = nalu_pipeline.SCRIPT_DEFAULT_TARGET_SECONDS (owner 2026-12-11, was 110)
#: RUNTIME_BAND_V1 (owner 2026-12-15, 焚骨宴 E13: a 108 s cut for a 90 s brief passed S1): the expected cut must sit
#: within target +/-10 % (81-99 s for 90 s).  Outside the band the writer's existing revise round gets ONE concrete
#: trim / add instruction (which scenes and lines to compress, never padding); never a BLOCK gate, and a revision that
#: does not move the estimate is admitted and recorded (nalu_pipeline.s1_runtime_feedback).  Was 0.95 / no ceiling.
RUNTIME_WARN_RATIO = 0.90
RUNTIME_LONG_RATIO = 1.10
RUNTIME_HOLD_RATIO = 0.85                # = final_fix_round.RUNTIME_MIN_RATIO
#: folding / merging stops while the post-fold cut estimate would drop below this x target (coordinator 11-25)
RUNTIME_FOLD_FLOOR = 0.92


# =========================================================================== light YAML (subset)
class YamlError(ValueError):
    pass


def _strip_comment(line: str) -> str:
    out, quote = [], None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            break
        out.append(ch)
    return "".join(out).rstrip()


def _scalar(text: str) -> Any:
    value = text.strip()
    if value == "":
        return None
    if value[0] in "[{":
        return _flow(value)
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        inner = value[1:-1]
        return json.loads(f'"{inner}"') if value[0] == '"' else inner.replace("''", "'")
    low = value.lower()
    if low in ("null", "~"):
        return None
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if re.fullmatch(r"[-+]?\d+", value):
        return int(value)
    if re.fullmatch(r"[-+]?\d+\.\d*", value):
        return float(value)
    return value


def _split_flow(body: str) -> list[str]:
    parts, depth, quote, cur = [], 0, None, []
    for ch in body:
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        if ch in ",，" and depth == 0:
            parts.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    if "".join(cur).strip():
        parts.append("".join(cur))
    return parts


def _flow(text: str) -> Any:
    text = text.strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    if text.startswith("[") and text.endswith("]"):
        return [_scalar(p) for p in _split_flow(text[1:-1])]
    if text.startswith("{") and text.endswith("}"):
        out: dict[str, Any] = {}
        for part in _split_flow(text[1:-1]):
            key, sep, value = part.partition(":")
            if not sep:
                raise YamlError(f"flow mapping item without ':' -> {part!r}")
            out[key.strip().strip("'\"")] = _scalar(value)
        return out
    return text


def _key_value(text: str) -> tuple[str, str] | None:
    """``key: value`` (the key may be quoted or CJK); None when the text is not a mapping entry."""
    m = re.match(r"^(\"[^\"]*\"|'[^']*'|[^:\s][^:]*?)\s*:(?:\s+(.*)|\s*)$", text)
    if not m:
        return None
    key = m.group(1).strip()
    if key[0] in "'\"":
        key = key[1:-1]
    return key, (m.group(2) or "")


def load_yaml(text: str) -> Any:
    """The light YAML the writer uses: block mappings / lists (2-space indents), flow ``[...]`` / ``{...}``, quoted
    and plain scalars, ``|`` / ``>`` blocks and comments.  A JSON document is read as JSON."""
    stripped = (text or "").strip()
    if not stripped:
        return None
    if stripped[0] in "[{":
        try:
            return json.loads(stripped)
        except ValueError:
            pass
    raw = (text or "").replace("\t", "  ").splitlines()
    lines: list[tuple[int, str, int]] = []
    block_indent: int | None = None
    for no, line in enumerate(raw, 1):
        if block_indent is not None:
            indent = len(line) - len(line.lstrip(" "))
            if line.strip() == "" or indent > block_indent:
                lines.append((-1, line, no))
                continue
            block_indent = None
        clean = _strip_comment(line)
        if not clean.strip() or clean.strip() == "---":
            continue
        indent = len(clean) - len(clean.lstrip(" "))
        lines.append((indent, clean.strip(), no))
        if clean.rstrip().endswith(("|", ">", "|-", ">-")):
            block_indent = indent
    pos = 0

    def block_scalar(style: str, parent: int) -> str:
        nonlocal pos
        body: list[str] = []
        while pos < len(lines) and lines[pos][0] == -1:
            body.append(lines[pos][1])
            pos += 1
        nonblank = [b for b in body if b.strip()]
        cut = min((len(b) - len(b.lstrip(" ")) for b in nonblank), default=0)
        rows = [b[cut:] for b in body]
        while rows and not rows[-1].strip():
            rows.pop()
        return ("\n".join(rows) if style.startswith("|") else " ".join(r.strip() for r in rows if r.strip()))

    def parse_value(rest: str, indent: int) -> Any:
        nonlocal pos
        rest = rest.strip()
        if rest in ("|", ">", "|-", ">-"):
            return block_scalar(rest, indent)
        if rest:
            return _scalar(rest)
        if pos < len(lines) and lines[pos][0] > indent:
            return parse_block(lines[pos][0])
        if pos < len(lines) and lines[pos][0] == indent and lines[pos][1].startswith("- "):
            return parse_block(indent)  # "key:\n- a" (list at the key's own indent)
        return None

    def parse_block(indent: int) -> Any:
        nonlocal pos
        if pos >= len(lines):
            return None
        if lines[pos][1].startswith("- ") or lines[pos][1] == "-":
            out_list: list[Any] = []
            while pos < len(lines) and lines[pos][0] == indent and (lines[pos][1].startswith("- ")
                                                                     or lines[pos][1] == "-"):
                item = lines[pos][1][1:].strip()
                no = lines[pos][2]
                pos += 1
                kv = _key_value(item) if not item.startswith(("[", "{", '"', "'")) else None
                if kv is None:
                    if item:
                        out_list.append(_scalar(item))
                    else:
                        out_list.append(parse_block(lines[pos][0]) if pos < len(lines)
                                        and lines[pos][0] > indent else None)
                    continue
                child = indent + 2
                row: dict[str, Any] = {}
                key, rest = kv
                row[key] = parse_value(rest, child)
                while pos < len(lines) and lines[pos][0] == child and not lines[pos][1].startswith("- "):
                    kv2 = _key_value(lines[pos][1])
                    if kv2 is None:
                        raise YamlError(f"line {lines[pos][2]}: expected 'key: value' in list item from line {no}")
                    pos += 1
                    row[kv2[0]] = parse_value(kv2[1], child)
                out_list.append(row)
            return out_list
        out: dict[str, Any] = {}
        while pos < len(lines) and lines[pos][0] == indent:
            text, no = lines[pos][1], lines[pos][2]
            if text.startswith("- "):
                break
            kv = _key_value(text)
            if kv is None:
                raise YamlError(f"line {no}: expected 'key: value', got {text!r}")
            pos += 1
            out[kv[0]] = parse_value(kv[1], indent)
        return out

    result = parse_block(lines[0][0]) if lines else None
    if pos < len(lines):
        raise YamlError(f"line {lines[pos][2]}: unexpected indentation")
    return result


def _craft_ledger() -> Any:
    """WP6's module (``craft_ledger.py``: ledger / knowledge / series_card fields + the shared light-YAML parser),
    or None on an engine that does not ship it yet."""
    try:
        import craft_ledger as _cl  # noqa: PLC0415 -- same directory
        return _cl
    except Exception:  # noqa: BLE001
        return None


def read_light_yaml(text: str) -> Any:
    """The shared light-YAML reader: WP6's ``craft_ledger.load_light_yaml`` when present, else ``load_yaml``."""
    cl = _craft_ledger()
    loader = getattr(cl, "load_light_yaml", None) if cl else None
    if loader is not None:
        try:
            return loader(text)
        except Exception as exc:  # noqa: BLE001 -- report as ours
            raise YamlError(str(exc)) from exc
    return load_yaml(text)


def yaml_blocks_in_markdown(text: str) -> Any:
    """The first fenced ```yaml (or ```json) block of a markdown file (OUTLINE.md), parsed; None without one."""
    # FENCE_REPAIR_V1: an unclosed fence runs to the end of the file (it used to drop the whole outline silently)
    m = re.search(r"```(?:yaml|yml|json)\s*\n(.*?)(?:\n```|\Z)", text or "", re.DOTALL)
    return read_light_yaml(m.group(1)) if m else None


# =========================================================================== lexicons
_LEX_CACHE: dict[str, Any] = {}


def _lexicon(path: Path) -> dict[str, Any]:
    key = str(path)
    if key not in _LEX_CACHE:
        try:
            _LEX_CACHE[key] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _LEX_CACHE[key] = {}
    return _LEX_CACHE[key]


def emotion_lexicon() -> dict[str, Any]:
    return _lexicon(LEXICON_PATH)


def screenplay_lexicon() -> dict[str, Any]:
    return _lexicon(SCREENPLAY_LEXICON_PATH)


# =========================================================================== parse
_HEADING = re.compile(r"^##\s+(?P<num>S\d+)\s*(?P<rest>.*)$")
_CARD = re.compile(r"^@card\s+(?P<body>.+)$")
#: ``who`` may be a multi-word English name ("[Mara Quinn 反应：…]", 1205 English BILI_V1 2026-11-28)
_REACTION = re.compile(r"^\[(?P<who>[^\]\s：:](?:[^\]：:]*?[^\]\s：:])?)\s*反应\s*[：:](?P<text>[^\]]+)\]$")
_PROP = re.compile(r"^\{道具\s+(?P<name>[^\s@}]+)\s*(?:@(?P<owner>[^.\s}]+)(?:\.(?P<hand>[^\s}]+))?)?\s*"
                   r"(?P<desc>[^}]*)\}$")
_SILENT = re.compile(r"^[（(](?:无声|silent)[)）]\s*")
_VISUAL = re.compile(r"^[（(](?:画面|visual)[)）]\s*")
_SEE = re.compile(r"^@(?:see|画面)\s+(?P<body>.+)$")
#: E28 review (2026-11-26): the writer's own acting for the line above (``@演``) and a character's emotional arc
#: across the scene (``@arc 凌瑶=强撑的冷静→第一次求人``)
_PERF = re.compile(r"^@(?:演|表演|perf)\s+(?P<body>.+)$")
_ARC = re.compile(r"^@(?:arc|弧|情绪线)\s+(?P<body>.+)$")
#: CONTINUITY_V1 (0899 E20 2026-11-30, continuity_plan.py): the scene's geography at its first frame, the cut-on-action
#: flow of the line / silent shot above, the scene's key visual moment, the bridge the scene opens on
_BLOCKING = re.compile(r"^@(?:站位|blocking)\s+(?P<body>.+)$")
_FLOW = re.compile(r"^@(?:接|flow)\s+(?P<body>.+)$")
_KEY = re.compile(r"^@(?:关键|key)\s+(?P<body>.+)$")
_BRIDGE = re.compile(r"^@(?:过场|bridge)\s+(?P<body>.+)$")
#: engine rules leaking into the script (E28: 「拇指离开桌面，不让药碗进入首帧」): the engine enforces first-frame /
#: framing / prop-visibility rules itself; the script says what the character does and wants
RULE_TALK = re.compile(r"首帧|尾帧|画面外|画面之外|入画|出画|镜头|机位|景别|构图|取景|画框|"
                       r"不让[^，。；]{0,12}(?:进入|出现|入|露出)|(?:进入|离开|留在|保持在)(?:首帧|画面|画内|画外)|"
                       r"(?:不|别|勿)(?:进入|出现在)画面")
_SEE_KEYS = {"赌注": "stakes", "处境": "stakes", "stakes": "stakes", "关系": "relations", "站位": "relations",
             "relations": "relations", "relation": "relations", "环境": "environment", "env": "environment",
             "environment": "environment", "感官": "senses", "senses": "senses", "sense": "senses"}
_DIALOGUE = re.compile(r"^(?P<pre>[^：:（(\[{。！？]{1,40}?)(?:[（(](?P<paren>[^）)]*)[）)])?\s*[：:](?P<line>.+)$")
#: a colon tag's later segments may hold spaces ("#先物:PROP:brass token:TILT_UP", an English prop name)
_TAG = re.compile(r"\s+#(?P<tag>[^\s#:]+(?::[^#:\n]*[^\s#:])*:?)\s*$")


def _clean(value: Any) -> str:
    return " ".join(str(value if value is not None else "").split())


def _strip_markup(line: str) -> str:
    line = re.sub(r"^\s*>\s?", "", line)
    line = line.replace("**", "").replace("__", "")
    line = re.sub(r"\s*←.*$", "", line)  # format-doc annotations ("← action line")
    return line.strip()


def _tags(text: str) -> tuple[str, list[str]]:
    tags: list[str] = []
    while True:
        m = _TAG.search(text)
        if not m:
            break
        tags.insert(0, m.group("tag"))
        text = text[:m.start()].rstrip()
    return text, tags


def parse_card(body: str) -> dict[str, Any]:
    card: dict[str, Any] = {"goals": []}
    for part in re.split(r"\s*\|\s*", body.strip()):
        if not part:
            continue
        key, sep, value = part.partition("=")
        if not sep:
            continue
        key, value = key.strip(), value.strip()
        m = re.fullmatch(r"goal\[(?P<who>[^\]]+)\]", key)
        if m:
            card["goals"].append({"who": m.group("who").strip(), "goal": value})
            card.setdefault("goal", value)
            card.setdefault("goal_owner", m.group("who").strip())
            continue
        if key == "source":
            card["source_detail_ids"] = [x.strip() for x in re.split(r"[;；]", value) if x.strip()]
            continue
        if key == "source_lines":
            card["source_lines"] = [x.strip() for x in re.split(r"[;；]", value) if x.strip()]
            continue
        card[key] = None if value in ("-", "", "—") else value
    return card


def parse_see(body: str) -> dict[str, Any]:
    """``@see 赌注=… | 关系=… | 环境=… | 感官=… | 凌瑶=…``: what the viewer must SEE in this scene (E27 脑补).
    {stakes, relations, environment, senses, business: {name: text}}; a key that is not a known field is a
    character name (``人[凌瑶]`` / ``business[凌瑶]`` also accepted)."""
    see: dict[str, Any] = {"business": {}}
    for part in re.split(r"\s*[|｜]\s*", body.strip()):
        key, sep, value = part.partition("=")
        if not sep:
            key, sep, value = part.partition("＝")
        key, value = key.strip(), _clean(value)
        if not sep or not key or not value:
            continue
        field = _SEE_KEYS.get(key) or _SEE_KEYS.get(key.lower())
        if field:
            see[field] = "；".join(x for x in (see.get(field), value) if x)
            continue
        m = re.fullmatch(r"(?:人|business|who)\[(?P<who>[^\]]+)\]", key)
        name = (m.group("who") if m else key).strip()
        see["business"][name] = "；".join(x for x in (see["business"].get(name), value) if x)
    return see


def parse(md: str) -> dict[str, Any]:
    """The screenplay as data: {title, scenes: [{num, heading, location_name, time, light, card, items, line_no}],
    errors}.  Items: action / dialogue / reaction / prop (each with ``tags`` and ``line_no``); names are resolved
    later (``compile``), so parse never needs the cast."""
    scenes: list[dict[str, Any]] = []
    errors: list[str] = []
    title = ""
    current: dict[str, Any] | None = None
    for no, raw in enumerate((md or "").splitlines(), 1):
        line = _strip_markup(raw)
        if not line or line.startswith("<!--"):
            continue
        if line.startswith("# ") and current is None:
            title = line[2:].strip()
            continue
        m = _HEADING.match(line)
        if m:
            parts = [p.strip() for p in re.split(r"\s*[·•|｜]\s*", m.group("rest").strip()) if p.strip()]
            current = {"num": m.group("num").upper(), "heading": m.group("rest").strip(),
                       "location_name": parts[0] if parts else "", "time": parts[1] if len(parts) > 1 else "",
                       "light": parts[2] if len(parts) > 2 else "", "card": {"goals": []}, "items": [],
                       "see": {}, "line_no": no}
            scenes.append(current)
            continue
        if current is None:
            continue  # prose before the first scene (notes, title block)
        m = _CARD.match(line)
        if m:
            card = parse_card(m.group("body"))
            goals = current["card"].get("goals", []) + card.pop("goals", [])
            current["card"].update(card)
            current["card"]["goals"] = goals
            continue
        m = _PERF.match(line)
        if m:
            current["items"].append({"kind": "perf", "body": m.group("body").strip(), "tags": [], "line_no": no})
            continue
        m = _BLOCKING.match(line)
        if m:
            parsed_blocking = _cont.parse_blocking(m.group("body"))
            merged_blocking = current.setdefault("blocking", {"people": {}, "props": [], "set": {}})
            merged_blocking["people"].update(parsed_blocking["people"])
            merged_blocking["props"].extend(parsed_blocking["props"])
            merged_blocking["set"].update(parsed_blocking["set"])
            if parsed_blocking.get("sides"):
                merged_blocking["sides"] = parsed_blocking["sides"]
            continue
        m = _BRIDGE.match(line)
        if m:
            current["bridge"] = "；".join(x for x in (current.get("bridge"), _clean(m.group("body"))) if x)
            continue
        m = _FLOW.match(line) or _KEY.match(line)
        if m:
            current["items"].append({"kind": "flow" if _FLOW.match(line) else "key", "body": m.group("body").strip(),
                                     "tags": [], "line_no": no})
            continue
        m = _ARC.match(line)
        if m:
            for part in re.split(r"\s*[|｜]\s*", m.group("body").strip()):
                who, sep, value = part.partition("=")
                if not sep:
                    who, sep, value = part.partition("＝")
                if sep and who.strip() and value.strip():
                    ends = re.split(r"\s*(?:→|->|=>|＞|>)\s*", value.strip(), maxsplit=1) + [""]
                    current.setdefault("arc", {})[who.strip()] = {"entry": _clean(ends[0]), "exit": _clean(ends[1])}
            continue
        m = _SEE.match(line)
        if m:
            see = parse_see(m.group("body"))
            merged = current.setdefault("see", {})
            for key, value in see.items():
                if key == "business":
                    merged.setdefault("business", {}).update(value)
                else:
                    merged[key] = "；".join(x for x in (merged.get(key), value) if x)
            continue
        text, tags = _tags(line)
        if _VISUAL.match(text):
            current["items"].append({"kind": "visual", "text": _VISUAL.sub("", text).strip(), "tags": tags,
                                     "line_no": no})
            continue
        m = _REACTION.match(text)
        if m:
            current["items"].append({"kind": "reaction", "who": m.group("who").strip(), "text": m.group("text").strip(),
                                     "tags": tags, "line_no": no})
            continue
        m = _PROP.match(text)
        if m:
            current["items"].append({"kind": "prop", "name": m.group("name"), "owner": m.group("owner") or "",
                                     "hand": m.group("hand") or "", "description": (m.group("desc") or "").strip(),
                                     "tags": tags, "line_no": no})
            continue
        silent = bool(_SILENT.match(text))
        if silent:
            text = _SILENT.sub("", text)
        m = None if silent else _DIALOGUE.match(text)
        if m:
            current["items"].append({"kind": "dialogue_candidate", "pre": m.group("pre").strip(),
                                     "paren": (m.group("paren") or "").strip(), "line": m.group("line").strip(),
                                     "raw": text, "tags": tags, "line_no": no})
            continue
        current["items"].append({"kind": "action", "text": text, "silent": silent, "tags": tags, "line_no": no})
    if not scenes:
        errors.append("SCREENPLAY_NO_SCENES")
    seen: set[str] = set()
    for scene in scenes:
        if scene["num"] in seen:
            errors.append(f"SCREENPLAY_SCENE_DUPLICATE:{scene['num']}")
        seen.add(scene["num"])
    return {"title": title, "scenes": scenes, "errors": errors}


# =========================================================================== cast / names
class Cast:
    """Cast rows from CAST_PROPS (+ the series card) and their name index (longest label first)."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.labels: list[tuple[str, str]] = []
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            cid = _clean(row.get("id") or row.get("character_id"))
            name = _clean(row.get("name") or row.get("canonical_name"))
            if not cid or not name:
                continue
            self.rows[cid] = row
            for label in [name] + [_clean(a) for a in row.get("aliases") or [] if _clean(a)] + \
                    [_clean(a) for a in row.get("short_names") or [] if _clean(a)]:
                self.labels.append((label, cid))
        self.labels.sort(key=lambda x: -len(x[0]))

    def name(self, cid: str) -> str:
        row = self.rows.get(cid) or {}
        return _clean(row.get("name") or row.get("canonical_name")) or cid

    def short(self, cid: str) -> str:
        row = self.rows.get(cid) or {}
        shorts = [_clean(a) for a in row.get("short_names") or [] if _clean(a)]
        return shorts[0] if shorts else self.name(cid)

    def resolve(self, label: str) -> str | None:
        label = _clean(label)
        for text, cid in self.labels:
            if text == label:
                return cid
        return None

    def prefix(self, text: str) -> tuple[str, str] | None:
        """(cid, label) of the cast name ``text`` starts with (longest label)."""
        for label, cid in self.labels:
            if text.startswith(label):
                return cid, label
        return None

    def mentions(self, text: str) -> list[str]:
        """Character ids named in ``text``, in order of first mention (longest label wins at a position)."""
        found: list[tuple[int, str]] = []
        taken: list[tuple[int, int]] = []
        for label, cid in self.labels:
            for m in re.finditer(re.escape(label), text or ""):
                span = (m.start(), m.end())
                if any(a < span[1] and span[0] < b for a, b in taken):
                    continue
                taken.append(span)
                found.append((m.start(), cid))
        out: list[str] = []
        for _, cid in sorted(found):
            if cid not in out:
                out.append(cid)
        return out


# =========================================================================== emotion
#: a character just before an emotion cue that negates it
NEGATION = "不别没莫勿未毫"


def derive_emotion(paren: str, line: str, scene_type: str, explicit: str = "") -> tuple[str, str]:
    """(lexicon word, basis): the parenthetical's cue words, else the scene type, else the line's punctuation."""
    lex = emotion_lexicon()
    allowed = set(lex.get("emotions") or [])
    if explicit and explicit in allowed:
        return explicit, "explicit"
    cues = screenplay_lexicon().get("emotion_cues") or {}
    best: tuple[int, int, str] | None = None
    for word, keys in cues.items():
        if word not in allowed:
            continue
        for key in keys:
            at = (paren or "").find(key)
            while at > 0 and paren[at - 1] in NEGATION:  # 「不急」「别慌」 negate the cue (0899 E24: 不急 -> 急)
                at = paren.find(key, at + 1)
            if at >= 0:
                cand = (at, -len(key), word)
                best = cand if best is None or cand < best else best
    if best:
        return best[2], "parenthetical"
    by_type = screenplay_lexicon().get("scene_type_emotion") or {}
    hits = [k for k, w in by_type.items() if k in (scene_type or "") and w in allowed]
    if hits:
        # the scene type's LAST matching word (争吵→喜剧落空 ends as comedy)
        return by_type[max(hits, key=lambda k: (scene_type or "").rfind(k))], "scene_type"
    text = line or ""
    if re.search(r"[？?]\s*$", text):
        return ("疑" if "疑" in allowed else sorted(allowed)[0]), "punctuation"
    if re.search(r"[！!]\s*$", text):
        return ("急" if "急" in allowed else sorted(allowed)[0]), "punctuation"
    return ("冷" if "冷" in allowed else sorted(allowed)[0]), "default"


# =========================================================================== translations
def en_key(field: str, zh: str) -> str:
    return hashlib.sha256(f"{field}\n{_clean(zh)}".encode("utf-8")).hexdigest()[:16]


class Translations:
    """The writer's English answers.  ``fallback=True`` (the request went unanswered past the writer resumes; owner
    rule "never stall the line") fills a missing row with the compiler's own English and logs it."""

    def __init__(self, answers: dict[str, Any] | None, *, fallback: bool = False) -> None:
        rows = (answers or {}).get("rows") if isinstance(answers, dict) else None
        self.rows: dict[str, str] = {str(k): _clean(v) for k, v in (rows or {}).items() if _clean(v)}
        self.requests: dict[str, dict[str, Any]] = {}
        self.used: set[str] = set()
        self.fallback = fallback
        self.fallback_log: list[tuple[str, str, str]] = []  # (where, field, key)

    def get(self, field: str, zh: str, where: str, fallback: str = "") -> str:
        zh = _clean(zh)
        if not zh:
            return ""
        if not re.search(r"[㐀-鿿]", zh):  # already English (an English series' own prose): its own twin
            return zh
        key = en_key(field, zh)
        self.used.add(key)
        value = self.rows.get(key, "")
        if not value:
            self.requests.setdefault(key, {"key": key, "field": field, "zh": zh, "where": []})["where"].append(where)
            if self.fallback and fallback:
                self.fallback_log.append((where, field, key))
                return fallback
        return value

    def fallback_fields(self, where: str) -> list[str]:
        return list(dict.fromkeys(f for w, f, _ in self.fallback_log if w == where))


# =========================================================================== compile
def _sec_half(value: float) -> float:
    import math
    return math.ceil(value * 2 - 1e-9) / 2.0


def _dialogue_seconds(dialogue: str, language: str) -> float:
    try:
        import nalu_writer_selfcheck_seq29 as _s29  # noqa: PLC0415 -- same directory
        return float(_s29.derived_dialogue_seconds(dialogue, 4.0, {"chinese_characters_per_second": 4.0},
                                                   language))
    except Exception:  # noqa: BLE001
        spoken = dialogue.split("：", 1)[-1]
        return _sec_half(len(re.findall(r"[㐀-鿿]", spoken)) / 4.0 + 0.5)


#: English lines in the CUT (S7 trims a dialogue unit to its words): measured on 1205 E17 (2026-11-29, BILI_V1 /
#: SCREENPLAY_V1): 24 English dialogue units, 246 words, 83.7 s in the release timeline -> a least-squares fit of
#: 0.318 s/word + 0.22 s per unit (~3.1 words/s).  The writer-side floor (min_dialogue_seconds, 2.7 words/s + 0.5 s,
#: rounded up to 0.5 s) is what H3 is GIVEN, not what S7 keeps: it estimated 108.5 s for those 83.7 s, so the
#: 92.6 s cut was estimated at 114.5 s and RUNTIME_ESTIMATE_SHORT never reached the writer.
CUT_EN_WORDS_PER_SECOND = 3.1
CUT_EN_LINE_PAD_SECONDS = 0.25
#: Spanish lines in the cut (2026-12-14, no measured episode yet): the English fit scaled by the lang_profile word
#: rates (es 2.9 / en 2.7 words/s): 3.1 * 2.9 / 2.7 ~= 3.3 words/s, the same per-unit pad
CUT_ES_WORDS_PER_SECOND = 3.3
#: anime / cartoon English (US cartoon test line E01, 2026-12-15, LINE_UNIT): 17 dialogue units, 189 words, 75.73 s
#: in the cut -> 2.64 words/s at the same 0.25 s pad (5 of 17 units LINE_FILLS_SLOT: the drawn characters deliver
#: slower than live action).  The live-action rate read 76.2 s for that 86.45 s cut (-11.9 %).  Applied as a factor
#: to the Latin-script word rates (en / es) of an anime series only; the zh / SCENE_CHUNK paths have no anime data.
CUT_ANIME_RATE_FACTOR = 0.85


def _spanish(language: Any) -> bool:
    lang = _clean(language).lower()
    return lang == "es" or lang.startswith("es-") or lang.startswith("es_")


def _es_words(text: str) -> int:
    """Spanish words incl. accented letters ("también" is one word, not "tambi" + "n")."""
    try:
        import lang_profile as _lp  # noqa: PLC0415 -- same directory
        return _lp.speech_units(text, "es")
    except Exception:  # noqa: BLE001
        return len(re.findall(r"[A-Za-z\u00c0-\u00ff0-9]+(?:['\u2019][A-Za-z\u00c0-\u00ff0-9]+)*", text))


def _cut_dialogue_seconds(dialogue: str, language: str, render_style: str = "") -> float:
    """What S7 keeps of one dialogue unit (the cut-runtime estimate).  English: spoken words at
    CUT_EN_WORDS_PER_SECOND + CUT_EN_LINE_PAD_SECONDS (speaker labels stripped, contractions are one word);
    every other language: the derived line seconds (calibrated on 1101 E27).  An anime series speaks its Latin-script
    lines at CUT_ANIME_RATE_FACTOR x the live-action rate.  Never raises."""
    try:
        import nalu_prompt_rules as _npr  # noqa: PLC0415 -- same directory
        spoken = _npr.spoken_dialogue_text(dialogue)
        cjk = re.search(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", spoken)
        factor = CUT_ANIME_RATE_FACTOR if _clean(render_style).lower() == "anime" else 1.0
        if _spanish(language) and not cjk:
            words = _es_words(spoken)
            if words:
                return round(words / (CUT_ES_WORDS_PER_SECOND * factor) + CUT_EN_LINE_PAD_SECONDS, 2)
        if not cjk and re.search(r"[A-Za-z]", spoken):
            words = _npr._spoken_words(spoken)  # noqa: SLF001 -- the shared English word count
            if words:
                return round(words / (CUT_EN_WORDS_PER_SECOND * factor) + CUT_EN_LINE_PAD_SECONDS, 2)
    except Exception:  # noqa: BLE001
        pass
    return _dialogue_seconds(dialogue, language)


#: 1205 E17 2026-11-29: a two-sentence line in one speaking unit lost its second sentence ("Sorry cannot give me my
#: childhood back. Any relationship now is on my terms." -> only the first in the cut).  A dialogue unit must hold
#: the whole line at the measured speech rate (English CUT_EN_WORDS_PER_SECOND + CUT_EN_LINE_PAD_SECONDS; other
#: languages their lang_profile rate) plus the tail guard; a line that cannot fit the single-line maximum
#: (speaking_unit_duration.MAX_SECONDS) is split at a sentence boundary into two consecutive shots of the same
#: speaker (one locked take: the preproduction monologue group runs them back to back).  Every word is kept.
SPLIT_LINE_MAX_SECONDS = 5.0
#: the @演 keys the first half of a split line plays (the rest go to the second half)
HEAD_HALF_PERF_KEYS = ("want", "hide", "leak", "visible", "voice")
SPLIT_LINE_TAIL_GUARD_SECONDS = 0.5
_SENTENCE_END = re.compile(r"(?<=[.!?。！？])[\"'”’」』)）]*\s*")


def line_fit_seconds(line: str, language: str) -> float:
    """Seconds one dialogue line needs in its unit: the measured speech estimate + the tail guard."""
    spoken = str(line or "").strip()
    language = str(language or "zh").lower()[:2]
    if language == "en":
        words = len(re.findall(r"[A-Za-z0-9]+(?:['\u2019][A-Za-z0-9]+)*", spoken))
        speech = words / CUT_EN_WORDS_PER_SECOND + CUT_EN_LINE_PAD_SECONDS if words else 0.0
    elif language == "es":
        words = _es_words(spoken)
        speech = words / CUT_ES_WORDS_PER_SECOND + CUT_EN_LINE_PAD_SECONDS if words else 0.0
    else:
        try:
            import lang_profile as _lp  # noqa: PLC0415 -- same directory
            speech = _lp.speech_seconds(spoken, language)
        except Exception:  # noqa: BLE001
            speech = len(re.findall(r"[㐀-鿿]", spoken)) / 4.2
    return round(speech + SPLIT_LINE_TAIL_GUARD_SECONDS, 3) if speech else 0.0


def split_long_line(line: str, language: str) -> list[str]:
    """[line] when it fits one speaking unit, else [head, tail] split at the sentence boundary nearest its middle
    (by spoken units); [line] when it has a single sentence (the preproduction lengthens that unit)."""
    text = str(line or "").strip()
    if line_fit_seconds(text, language) <= SPLIT_LINE_MAX_SECONDS + 1e-9:
        return [line]
    cuts = [m.end() for m in _SENTENCE_END.finditer(text) if 0 < m.end() < len(text)]
    if not cuts:
        return [line]
    total = line_fit_seconds(text, language)
    cut = min(cuts, key=lambda c: abs(line_fit_seconds(text[:c], language) - total / 2))
    head, tail = text[:cut].strip(), text[cut:].strip()
    return [head, tail] if head and tail else [line]


def _has_any(text: str, words: list[str]) -> bool:
    return any(w and w in (text or "") for w in words)


def _has_any_en(text: str, words: list[str]) -> bool:
    """English verbs as whole words with their inflections (grab / grabs / grabbed / grabbing); never inside a
    longer word ("hand" never matches "handsome")."""
    low = (text or "").lower()
    return any(w and re.search(rf"\b{re.escape(w)}(?:s|es|ed|d|ing|\w?ed|\w?ing)?\b", low) for w in words)


#: English prose (an English series writes its actions in English, 1205 BILI_V1 2026-11-28): the same three
#: dimensions as the Chinese lists below, so an English action is not POSTURE-only
_POSSESSION_EN = ["hand over", "hands over", "handed over", "pass", "give", "gave", "take", "took", "taken",
                  "pick up", "picks up", "picked up", "snatch", "seize", "grab", "tuck", "put down", "puts down",
                  "set down", "sets down", "draw", "drew", "pocket", "offer", "toss", "throw", "threw", "drop"]
_POSITION_EN = ["stand", "stood", "rise", "rose", "sit", "sat", "walk", "step", "stride", "strode", "rush", "run",
                "ran", "enter", "leave", "left the", "exit", "turn", "back away", "backs away", "retreat", "kneel",
                "knelt", "approach", "cross", "crosses", "lunge", "climb", "descend", "move", "storm"]


def _contact(text: str) -> bool:
    lex = screenplay_lexicon()
    return _has_any(text, lex.get("contact_verbs_zh") or []) or _has_any_en(text, lex.get("contact_verbs_en") or [])


def _verbs(kind: str) -> tuple[list[str], list[str]]:
    lex = screenplay_lexicon()
    return list(lex.get(f"{kind}_verbs_zh") or []), list(lex.get(f"{kind}_verbs_en") or [])


def _says(text: str, kind: str) -> bool:
    zh, en = _verbs(kind)
    return _has_any(text, zh) or _has_any_en(text, en)


_PATIENT = "被"


def interaction_participants(text: str, scene: dict[str, Any], cast: "Cast",
                             prop_owners: dict[str, str] | None = None, before: list[str] | None = None) -> list[str]:
    """[actor, target] of an action line in which one character acts on another (hit, push, grab, pour, throw, hand
    over, embrace ...), else [] (owner 2026-12-04, 焚骨宴 E01: the staff's impact was folded into 秋雁's line, a shot
    with neither the striker nor the victim).  Decided by the line's structure, not by what kind of action it is:

    * 「X被Y…」 -> Y acts on X;
    * the line names two characters and one acts on the other through contact (the lexicon's ``contact_verbs``:
      grab, push, hand over, embrace ...) or across space (``across_verbs``: throw, pour, strike ...) -> the first
      named acts on the second;
    * the line names one character (or none) and an object: the actor is the named character, else whoever holds
      the object (the scene's ``@站位 物=``, its ``{道具}`` owner, CAST_PROPS ``prop_owners``); the target is the
      holder of an object the actor takes (contact: 「阿拾接过信」 -> the letter's holder), or -- for an action across
      space done with a held object (「木杖落下」) -- the character the actor's ``@站位`` row places him against
      (「赵六=春杏右侧半步」), else the last character an earlier line of the scene (``before``) put under 被."""
    text = _clean(text)
    if not text:
        return []
    sentences = [x for x in re.split(r"(?<=[。；;！？!?，,])", text) if x.strip("，,。；; ")]
    if len(sentences) > 1:  # one clause is one action: a clause never borrows another clause's names
        for sentence in sentences:
            found = interaction_participants(sentence, scene, cast, prop_owners, before)
            if found:
                return found
        return []
    named = cast.mentions(text)
    for label, cid in cast.labels:
        m = re.search(re.escape(label) + _PATIENT, text)
        if m:
            rest = [c for c in cast.mentions(text[m.end():]) if c != cid]
            return [rest[0], cid] if rest else []
    contact, across = _says(text, "contact"), _says(text, "across")
    if not (contact or across):
        return []
    if len(named) >= 2:
        return named[:2]
    holders: list[tuple[int, str, str]] = []  # (position, object name, holder)
    blocking = scene.get("blocking") or {}
    declared = [(r.get("name") or "", r.get("holder") or "") for r in blocking.get("props") or []]
    declared += [(it.get("name") or "", it.get("owner") or "") for it in scene.get("items") or []
                 if it.get("kind") == "prop"]
    # PROP_ALIAS_TOKEN_V1 (焚骨宴 E10-S03-04, 2026-12-12): every object name is matched as a token, the longest first,
    # a one-character alias only as a word of its own -- 时辰纸's alias 「纸」 (owner 沈彻) matched inside 秋雁's 「废纸」
    # and made 沈彻, who had left two scenes earlier, the target of her folding her own scrap.  A CAST_PROPS owner
    # counts only when he is in the scene (its @站位 people, or someone its lines name): a prop alias never pulls
    # an off-screen / departed owner into the shot.
    staged = [cid for cid in (cast.resolve(label) or (cast.prefix(label) or ("", ""))[0]
                              for label in (blocking.get("people") or {})) if cid]
    for it in scene.get("items") or []:  # plus whoever the scene's own lines / actions name (no @站位 row)
        for cid in ([cast.resolve(_clean(it.get("who")))] if it.get("who") else []) + \
                cast.mentions(_clean(it.get("text"))):
            if cid and cid not in staged:
                staged.append(cid)
    owner_of: dict[str, str] = {}  # name -> holder (scene-declared first)
    for name, owner in declared:
        cid = (cast.resolve(owner) or (cast.prefix(owner) or ("", ""))[0]) if owner else ""
        if name and not owner_of.get(name):
            owner_of[name] = cid
    for name, cid in (prop_owners or {}).items():
        if name and not owner_of.get(name):
            owner_of[name] = cid if cid in cast.rows and cid in staged else ""
    solo = {n for n in owner_of if len(n) == 1}
    for start, _end, name in _cont.name_spans(text, owner_of, solo=solo):
        if owner_of.get(name) and not any(h[1] == name for h in holders):
            holders.append((start, name, owner_of[name]))
    holders.sort()
    actor = named[0] if named else (holders[0][2] if holders else "")
    if not actor:
        return []
    if contact:
        other = next((h[2] for h in holders if h[2] != actor), "")
        if other:
            return [actor, other]
    if across and any(h[2] == actor for h in holders):
        rows = blocking.get("people") or {}
        for label, where in rows.items():
            if (cast.resolve(label) or (cast.prefix(label) or ("", ""))[0]) == actor:
                target = next((c for c in cast.mentions(where) if c != actor), "")
                if target:
                    return [actor, target]
        for earlier in reversed(before or []):
            hit = [cid for label, cid in cast.labels if cid != actor and label + _PATIENT in earlier]
            if hit:
                return [actor, hit[0]]
    return []


def _dims(texts: list[str], speaking: bool) -> list[str]:
    blob = " ".join(texts)
    dims: list[str] = []
    if _contact(blob):
        dims.append("CONTACT")
    if (_has_any(blob, ["递", "接过", "收回", "亮到", "拿起", "抢", "夺", "塞", "交给", "放下"])
            or _has_any_en(blob, _POSSESSION_EN)):
        dims.append("POSSESSION")
    if (_has_any(blob, ["起身", "下两级", "走", "冲上", "进", "出殿", "退", "转身", "跨", "坐直", "站起", "离开"])
            or _has_any_en(blob, _POSITION_EN)):
        dims.append("POSITION")
    if not dims or speaking:
        dims.append("POSTURE")
    return list(dict.fromkeys(dims))


def _entry_leaks(entry: str, completion: str, primary: str) -> bool:
    """True when the S5 entry-only check would reject ``entry`` (it quotes the completion or primary action)."""
    entry = _clean(entry)
    parts = (_clean(completion), _clean(primary))
    return any(p in entry for part in parts for p in {part, part.rstrip("。")} if p)


def _owner_led(cast: Any, cid: str, text: str) -> str:
    """``text`` opened by its owner's name -- unless it already opens with a character's name (its own, or
    the one the writer's 听= note is really about: 「赵六」 + 「刘嬷嬷低头看了她一眼」)."""
    text = _clean(text)
    if any(text.startswith(label) for label, _ in cast.labels):
        return text
    return f"{cast.name(cid)}{text}"


#: a point-of-view insert that shows the seer's own reflection (「铜镜里是她自己的新脸」): the seer is in that frame
#: a POV insert whose seen text names a hand / finger (no person): a partial-body insert (PARTIAL_BODY_INSERT_V1)
_INSERT_BODY_PART = re.compile(r"[手指掌腕拳]|指尖|指头|手背")
#: HAND_INSERT_V1 (ROAN "Everyday finds" E02-S01-07, 2026-12-16): an ``#插入`` whose subject is somebody's hand (Len's
#: hand turns the envelope / 沈彻的手把信转过来) is that hand and the thing, not portraits of everybody it names --
#: the start frame showed the other woman, in her coat, doing Len's action
_HAND_SUBJECT = re.compile(r"^\s*(?:'s|’s|的)?\s*(?:(?:right|left)\s+)?(?:hands?|fingers?|fingertips?|thumbs?|palms?)\b|"
                           r"^\s*的?(?:右|左|双|一只)?(?:手|指尖|指头|拇指|食指|手指|手掌|掌心)", re.I)


def hand_insert_owner(shot: dict[str, Any], cast: "Cast") -> str:
    """The person whose hand an insert shot is about, '' when it is no hand insert."""
    if "插入" not in (shot.get("tags") or []):
        return ""
    text = next((_clean(a.get("text")) for a in shot.get("actions") or [] if _clean(a.get("text"))), "")
    who = cast.prefix(text)
    return who[0] if who and _HAND_SUBJECT.match(text[len(who[1]):]) else ""
_SEER_REFLECTED = re.compile(r"(?:镜|倒影|映|水面).*(?:自己|她的脸|他的脸)|(?:自己|她|他)的?(?:脸|面容|样子).*(?:镜|倒影|映)")


def _state_owner(cast: Any, text: str, default: str) -> str:
    """The character a state sentence is about: the one it opens with, else ``default``."""
    body = re.sub(r"^(?:收在动作中|动作进行中|承上一拍动作|承上一拍|开场)[：:]", "", _clean(text))
    for label, cid in cast.labels:  # longest label first
        if body.startswith(label):
            return cid
    return default


def _sentence(text: str) -> str:
    text = _clean(text)
    return text if re.search(r"[。！？…!?.]$", text) else text + "。"


def _scene_id(episode: str, num: str) -> str:
    return f"{episode}-{num}"


def _has_cjk(text: str) -> bool:
    return any("\u3400" <= ch <= "\u9fff" for ch in str(text or ""))


def _resolve_location(scene: dict[str, Any], locations: list[dict[str, Any]]) -> dict[str, Any]:
    wanted = _clean(scene["card"].get("location"))
    for row in locations:
        if wanted and _clean(row.get("id")) == wanted:
            return row
    name = scene.get("location_name") or ""
    for row in locations:
        names = [_clean(row.get("name"))] + [_clean(a) for a in row.get("aliases") or []]
        if any(n and (n == name or n in name or name in n) for n in names):
            return row
    return {}


#: an object an action puts something on / into / by (「溅到X边沿」「按在X上」「放进X里」) -- grammar,
#: not a noun list; body parts, clothing and pronouns are the people themselves
_OBJECT_PLACE = re.compile(r"(?:在|到|进|向|往|从|于|朝|入)(?:那|这|一)?(?:只|个|把|张|块|根|条|口)?"
                           r"(?P<noun>[一-鿿]{1,5}?)(?:的)?(?:边沿|上面|里面|下面|旁边|上|里|边|沿|旁|下|中|内|口)")
_NOT_OBJECT = re.compile(r"[她他它我你手脚脸肩头额腰背腿膝眼嘴唇鼻耳指掌胸颈喉身袖衣裙鞋发心声话气地砖空半处被着了过得外面]")


def object_mentions(text: str) -> list[str]:
    """Objects the action text places something on / in / by (owner 2026-12-04 rule a: every object a shot's text
    needs is a known prop or set piece, or it is resolved before the prompt is built)."""
    out = []
    for m in _OBJECT_PLACE.finditer(_clean(text)):
        noun = m.group("noun")
        if not _NOT_OBJECT.search(noun) and noun not in out:
            out.append(noun)
    return out


def unregistered_objects(texts: list[str], known: str) -> list[str]:
    """The object mentions of ``texts`` that no known prop / set piece / place text (``known``) names."""
    return [n for t in texts for n in object_mentions(t) if n not in known and n[:2] not in known]


def frames(shot: dict[str, Any], cast: Cast) -> set[str]:
    """Who a (not yet compiled) shot puts in frame: its speaker (unless off-screen), the addressee its paren names,
    the characters its actions name and its reaction owners (the compiled cast puts each of them in frame)."""
    out: set[str] = set()
    if shot.get("speaker") and not _offscreen(shot.get("paren", "")):
        out.add(shot["speaker"])
    if shot.get("paren"):
        addressee = _addressee(shot["paren"], cast)
        if addressee:
            out.add(addressee)
    for a in shot.get("actions") or []:
        out.update(cast.mentions(a.get("text") or ""))
    out.update(r.get("who_id") for r in (shot.get("reactions") or []) + (shot.get("lead_in") or [])
               if r.get("who_id"))
    return out


def _shot_items(scene: dict[str, Any], cast: Cast, errors: list[str], language: str = "zh",
                prop_owners: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Resolve dialogue candidates (a cast name before '：') and group the scene's items into shots.

    An action of one character on another (:func:`interaction_participants`) goes into the adjacent line's shot only
    when that shot already frames actor and target; otherwise it gets its own short shot (``interaction``), and the
    reactions written under it still lead into the next line."""
    items: list[dict[str, Any]] = []
    for it in scene["items"]:
        if it["kind"] != "dialogue_candidate":
            items.append(it)
            continue
        pre = it["pre"]
        cid = cast.resolve(pre)
        inline_action = ""
        if not cid:
            hit = cast.prefix(pre)
            if hit and len(pre) > len(hit[1]) and not it["paren"]:
                cid, inline_action = hit[0], pre
        if not cid:
            # not a speaker: an action sentence that happens to contain '：'
            items.append({"kind": "action", "text": it["raw"], "silent": False, "tags": it["tags"],
                          "line_no": it["line_no"]})
            continue
        items.append({"kind": "dialogue", "speaker": cid, "paren": it["paren"], "line": it["line"],
                      "inline_action": inline_action, "tags": it["tags"], "line_no": it["line_no"]})

    def subject_of(text: str) -> str:
        hit = cast.prefix(text)
        if hit:
            return hit[0]
        named = cast.mentions(text)
        return named[0] if named else ""

    shots: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    lead_in: list[dict[str, Any]] = []
    props_next: list[dict[str, Any]] = []
    visual_next: list[dict[str, Any]] = []  # （画面） lines describe the shot that follows them

    def next_dialogue(index: int) -> dict[str, Any] | None:
        for it in items[index + 1:]:
            if it["kind"] == "dialogue":
                return it
            if it["kind"] == "action" and it.get("silent"):
                return None
        return None

    earlier: list[str] = []  # the scene's action text so far (an interaction's 「X被…」 target)

    def new_shot(kind: str, **kw: Any) -> dict[str, Any]:
        if shots:
            shots[-1].pop("interaction_open", None)
        shot = {"kind": kind, "actions": [], "reactions": [], "lead_in": list(lead_in), "props": list(props_next),
                "visual": list(visual_next), "tags": [], **kw}
        lead_in.clear()
        props_next.clear()
        visual_next.clear()
        shots.append(shot)
        return shot

    for index, it in enumerate(items):
        kind = it["kind"]
        if kind == "perf":
            # the writer's acting for the line just above (E28 review): attaches to the last dialogue shot
            target = next((sh for sh in reversed(shots) if sh["kind"] == "dialogue"), None)
            if target is None:  # a warning, never a blocker
                scene.setdefault("warnings", []).append(f"SCREENPLAY_PERF_WITHOUT_LINE:{scene['num']}:{it['line_no']}")
            else:
                target["perf"] = {**(target.get("perf") or {}), **_ptl.parse_authored(it["body"])}
                if target.get("split_head") is not None:
                    # a long line split in two: the first half plays 漏 / 做, the second 裂 / 收 (+ the listener);
                    # both keep 要 / 压 for directing and review
                    perf = target["perf"]
                    target["split_head"]["perf"] = {k: v for k, v in perf.items() if k in HEAD_HALF_PERF_KEYS}
                    tail = {k: v for k, v in perf.items() if k not in ("leak", "visible")}
                    if not (tail.get("crack") or tail.get("end")) and perf.get("visible"):
                        tail["visible"] = perf["visible"]
                    if perf.get("stress"):  # 重= goes with the half that says the word
                        in_head = bool(_ptl.marked_stress(perf["stress"], target["split_head"].get("line") or "")[0])
                        (target["split_head"]["perf"] if in_head else tail)["stress"] = perf["stress"]
                        if in_head:
                            tail.pop("stress", None)
                    target["perf"] = tail
            continue
        if kind in ("flow", "key"):
            # CONTINUITY_V1: the cut-on-action flow / the key moment of the shot just above (a line or a silent shot)
            target = shots[-1] if shots else None
            if target is None:
                scene.setdefault("warnings", []).append(f"SCREENPLAY_{kind.upper()}_WITHOUT_SHOT:{scene['num']}:"
                                                        f"{it['line_no']}")
            elif kind == "flow":
                target["flow"] = {**(target.get("flow") or {}), **_cont.parse_flow(it["body"])}
            else:
                target["key"] = _cont.parse_key(it["body"])
            continue
        if kind == "prop":
            props_next.append(it)
            continue
        if kind == "visual":
            visual_next.append(it)
            continue
        if kind == "dialogue":
            pieces = split_long_line(it["line"], language)
            head = None
            for number, piece in enumerate(pieces):
                shot = new_shot("dialogue", speaker=it["speaker"], paren=it["paren"], line=piece,
                                line_no=it["line_no"])
                if number == 0:
                    shot["actions"] = pending + ([{"kind": "action", "text": it["inline_action"], "tags": [],
                                                    "line_no": it["line_no"], "inline": True}]
                                                  if it["inline_action"] else [])
                    shot["tags"] = list(dict.fromkeys([t for a in pending for t in a.get("tags") or []] + it["tags"]))
                else:
                    shot["tags"] = list(it["tags"])
                    shot["split_head"] = head
                    shot["line_split"] = {"original": it["line"], "part": number + 1, "parts": len(pieces)}
                    head["line_split"] = {"original": it["line"], "part": 1, "parts": len(pieces)}
                head = shot
            if len(pieces) > 1:
                scene.setdefault("line_splits", []).append({"line_no": it["line_no"], "original": it["line"],
                                                            "pieces": pieces})
            pending = []
            continue
        if kind == "action":
            it = {**it, "subject": subject_of(it["text"])}
            participants = interaction_participants(it["text"], scene, cast, prop_owners, earlier)
            earlier.append(it["text"])
            if participants:
                it["participants"] = participants
                if not it["subject"]:
                    it["subject"] = participants[0]
            if it.get("silent"):
                shot = new_shot("silent", line_no=it["line_no"])
                shot["actions"] = pending + [it]
                shot["tags"] = list(dict.fromkeys([t for a in shot["actions"] for t in a.get("tags") or []]))
                if participants:
                    shot["interaction"] = participants
                pending = []
                continue
            prev = shots[-1] if shots else None
            nxt = next_dialogue(index)
            if participants:
                need = set(participants)
                if prev is not None and not pending and prev["kind"] == "dialogue" \
                        and prev.get("speaker") == participants[0] and need <= frames(prev, cast):
                    # the speaker of the line just above does it (Mac line L01 E01 S03: 瘦面魔修 tugs the sleeve right
                    # after his own line; it went onto 酒肆魔修's next line and became that speaker's business)
                    prev["actions"].append({**it, "after_line": True})
                    prev["tags"] = list(dict.fromkeys(prev["tags"] + _own_tags(it)))
                    continue
                if nxt is not None and need <= frames({**nxt, "actions": pending + [it]}, cast):
                    pending.append(it)  # the next line frames both: the action leads into it
                    continue
                if prev is not None and not pending and prev["kind"] == "dialogue" and need <= frames(prev, cast):
                    prev["actions"].append({**it, "after_line": True})  # the line just spoken already frames both
                    prev["tags"] = list(dict.fromkeys(prev["tags"] + _own_tags(it)))
                    continue
                # nobody adjacent frames actor + target: a short action shot of its own, before the next line
                shot = new_shot("silent", line_no=it["line_no"])
                shot["actions"] = pending + [it]
                shot["tags"] = list(dict.fromkeys([t for a in shot["actions"] for t in a.get("tags") or []]))
                shot["interaction"] = participants
                shot["interaction_open"] = True  # reactions written under it lead into the next line
                pending = []
                continue
            if (prev is not None and not pending and prev["kind"] == "dialogue" and it["subject"]
                    and it["subject"] == prev.get("speaker") and (nxt is None or nxt["speaker"] != it["subject"])):
                prev["actions"].append({**it, "after_line": True})
                prev["tags"] = list(dict.fromkeys(prev["tags"] + _own_tags(it)))
                continue
            pending.append(it)
            continue
        if kind == "reaction":
            who = cast.resolve(it["who"]) or (cast.prefix(it["who"]) or ("", ""))[0]
            if not who:
                errors.append(f"SCREENPLAY_REACTION_WHO_UNKNOWN:{scene['num']}:{it['who']}")
                continue
            row = {**it, "who_id": who}
            if pending or not shots or shots[-1].get("interaction_open"):
                lead_in.append(row)
            else:
                shots[-1]["reactions"].append(row)
                shots[-1]["tags"] = list(dict.fromkeys(shots[-1]["tags"] + _own_tags(it)))
    if pending:
        shot = new_shot("silent", line_no=pending[0]["line_no"])
        shot["actions"] = pending
        shot["tags"] = list(dict.fromkeys([t for a in pending for t in a.get("tags") or []]))
    if lead_in and shots:
        shots[-1]["reactions"].extend(lead_in)
        lead_in.clear()
    if props_next and shots:
        shots[-1]["props"].extend(props_next)
    if visual_next and shots:
        shots[-1]["visual"].extend(visual_next)
    for shot in shots:  # the twin link only routes the @演 block of a split line; never serialised
        shot.pop("split_head", None)
        if _cont._take.TAG in shot["tags"]:  # STEADY_TAKE_V1: no cut before this row
            shot["tags"] = [t for t in shot["tags"] if t != _cont._take.TAG]
            shot["same_take"] = True
        shot.pop("interaction_open", None)
    return shots


# =========================================================================== fight beats (ACTION_BEATS_V1)
_GENDER_FEMALE = re.compile(r"^(?:女|female|f|woman)$", re.I)
_GENDER_MALE = re.compile(r"^(?:男|male|m|man)$", re.I)


def resolve_pronouns(text: str, people: list[str], cast: Cast) -> str:
    """他 / 她 in a beat cut out of a paragraph -> the paragraph's one man / one woman by name (「他一把攥住她持扇的手腕」
    -> 「陆惊野一把攥住苏长今持扇的手腕」), so the beat's shot frames them and the prompt names them; ambiguous -> as is."""
    men = [c for c in people if _GENDER_MALE.match(_clean((cast.rows.get(c) or {}).get("gender")))]
    women = [c for c in people if _GENDER_FEMALE.match(_clean((cast.rows.get(c) or {}).get("gender")))]
    # where the scene's one man / woman is NOT the clause subject the sentence points at, the sentence wins
    text = resolve_pronouns_by_antecedent(text, cast, {"他": men[0] if len(men) == 1 else "",
                                                       "她": women[0] if len(women) == 1 else ""})
    if len(men) == 1:
        text = re.sub(r"他(?![们人])", cast.name(men[0]), text)
    if len(women) == 1:
        text = re.sub(r"她(?![们人])", cast.name(women[0]), text)
    return text


#: the end of a sentence: a pronoun never reaches back across it for its antecedent
_SENTENCE_STOP = re.compile(r"[。！？!?；;]")


def resolve_pronouns_by_antecedent(text: str, cast: Cast, scene_pick: dict[str, str] | None = None) -> str:
    """他 / 她 -> the subject of the NEAREST earlier clause of the same sentence whose gender fits (Mac line L01 E02
    2026-12-09: 「凌瑶右掌按进黑石地面，红色阵纹线从她掌下…」 became 「从白桃帝姬掌下」 because the scene's @站位 held
    one woman, 白桃帝姬, and 凌瑶 only lands in that shot).  A clause subject is the name a clause opens with; a name
    in the pronoun's own clause is never its antecedent (「商余烬走进殿门，龙夜澈、冥帝一左一右跟在他身后」: 他 =
    商余烬).  A pronoun with no such subject is left for the caller's scene-level rule; with ``scene_pick``
    ({pronoun: the id the scene rule would bind}) only a pronoun the scene rule would bind to SOMEONE ELSE is
    rewritten here (an ambiguous or agreeing one keeps its text and the scene rule).  Never raises."""
    text = str(text or "")
    if not re.search(r"[他她](?![们人])", text):
        return text
    try:
        out: list[str] = []
        last = 0
        for m in re.finditer(r"[他她](?![们人])", text):
            want = _GENDER_MALE if m.group() == "他" else _GENDER_FEMALE
            stop = max((s.end() for s in _SENTENCE_STOP.finditer(text, 0, m.start())), default=0)
            clauses = re.split(r"[，,]", text[stop:m.start()])
            own = set(cast.mentions(clauses[-1]))
            pick = ""
            for clause in reversed(clauses[:-1]):
                hit = cast.prefix(clause.lstrip(" “”「」"))
                if hit and hit[0] not in own and want.match(_clean((cast.rows.get(hit[0]) or {}).get("gender"))):
                    pick = hit[0]
                    break
            if pick and scene_pick is not None and scene_pick.get(m.group()) in ("", pick):
                pick = ""
            if pick:
                out.append(text[last:m.start()] + cast.name(pick))
                last = m.end()
        return "".join(out) + text[last:] if out else text
    except Exception:  # noqa: BLE001 -- naming help never breaks the compile
        return text


#: a group the line names by count or as a crowd (「三人被掀飞」「三个徒弟」「众人」): the present people it means
GROUP_NOUN = re.compile(r"(?:(?P<n>[两二三四五六七八九十]|\d+)(?:个|名|位)?(?:人(?![份形])|徒弟|弟子|师兄弟|兄弟|男人|女人|"
                        r"护卫|侍卫|魔修|追兵|少年|姑娘))|众人|他们|她们|大家|所有人|一行人")
_GROUP_NUMBERS = {"两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def group_members(text: str, candidates: list[str], recency: dict[str, int]) -> list[str]:
    """The people a group noun in ``text`` means: the candidates (present, already entered, not gone) -- with a
    count, the ``n`` most recently seen of them (Mac line L01 E02 2026-12-09: 「三人被掀飞」 after 白桃 fled framed
    白桃 alone; it means the three disciples the last shots showed), in candidate order.  [] without a group noun."""
    m = GROUP_NOUN.search(_clean(text))
    if not m or not candidates:
        return []
    raw = m.group("n") or ""
    n = int(raw) if raw.isdigit() else _GROUP_NUMBERS.get(raw, 0)
    if n and len(candidates) > n:
        ranked = sorted(candidates, key=lambda c: -recency.get(c, -1))[:n]
        return [c for c in candidates if c in ranked]
    return list(candidates)


#: an action that takes its subject out of the place (「抱着右肩往广场左侧外跑」「独自逃走」): presence ends after it
EXIT_ACTION = re.compile(r"逃走|逃离|逃跑|逃命|溜走|遁走|跑远|扬长而去|落荒而逃|"
                         r"往[^，。；]{0,10}外(?:跑|逃|飞|走)|(?:跑|逃|飞|走)出(?:了)?(?:画|广场|院|门|殿|城)")


#: AUTHORED_ONE_END_V1 (焚骨宴 E10 VU-018 / VU-021, 2026-12-12): the writer's @接 出 (the last frame, still in motion)
#: and @演 收 (the end state) describe the same moment.  When they disagree -- one has the person gone and the other
#: still in the room (出=人走到门边停住，一只手搭在门框上 / 收=推门出去), or the same hand up in one and down in the other
#: (出=手推在半空 / 收=手垂回身侧，按回柜门), or two postures -- H3 got both as "at the end" and S5 review failed the unit.
#: 出 is the continuity contract (the next shot's entry), so it wins in the prompt; 收 is dropped and the writer is told
#: once through the S1 CONTINUITY feedback (never a gate).
END_GONE = re.compile(r"(?:推门|走|跨|迈|退|转身|摔门)出去|(?<![没未不有])离(?:开|去)(?=[了。，,；;]|$)|出了门|走远|"
                      r"走出(?:门|屋|院|房)")
#: the person explicitly still here at the last frame (停住 / 停在门边 / 站着没动)
END_STAYS = re.compile(r"停住|停在|站定|站着没动|没有动|没动|不动|定在")
HAND_UP = re.compile(r"半空|伸出|伸着|伸向|伸在|举着|举在|举到|举起|抬着|抬在|抬到|悬着|悬在|推在")
HAND_DOWN = re.compile(r"垂回|垂在|垂下|垂着|身侧|放下|按回|收回|揣进|插进|背到身后|落回")
#: a speaker whose own 做 / 收 turns his back on the listener he talks to: the dialogue shot frames the listener over
#: the shoulder and the speaker's face toward her, so the turned-away clause is dropped (the writer is told once)
TURNED_AWAY = re.compile(r"(?<![手脚])背(?:对|朝|向)|背着身|背着[他她你]|没有?回头|不回头|头也不回")
_POSTURE_ONLY = (("蹲", "crouching"), ("跪", "kneeling"), ("坐", "seated"), ("躺", "lying"), ("站", "standing"))


def _end_posture(text: str) -> str:
    text = re.sub(r"站起|起身|坐起", "", str(text or ""))
    return next((p for w, p in _POSTURE_ONLY if w in text), "")


def end_state_conflict(out_text: str, end_text: str) -> str:
    """AUTHORED_ONE_END_V1: why the authored 出 and 收 cannot both be the last frame ('EXIT' / 'HAND' / 'POSTURE'),
    else ''."""
    out_text, end_text = _clean(out_text), _clean(end_text)
    if not out_text or not end_text or end_text in ("-", "—"):
        return ""
    gone_o, gone_e = bool(END_GONE.search(out_text)), bool(END_GONE.search(end_text))
    if (gone_o and not gone_e and END_STAYS.search(end_text)) or (gone_e and not gone_o and END_STAYS.search(out_text)):
        return "EXIT"
    if "手" in out_text and "手" in end_text:
        up_o, dn_o = bool(HAND_UP.search(out_text)), bool(HAND_DOWN.search(out_text))
        up_e, dn_e = bool(HAND_UP.search(end_text)), bool(HAND_DOWN.search(end_text))
        if (up_o and not dn_o and dn_e and not up_e) or (dn_o and not up_o and up_e and not dn_e):
            return "HAND"
    po, pe = _end_posture(out_text), _end_posture(end_text)
    if po and pe and po != pe:
        return "POSTURE"
    return ""


def _drop_clauses(text: str, pattern: re.Pattern[str]) -> str:
    parts = [c for c in re.split(r"(?<=[，,；;。])", str(text or "")) if c.strip()]
    kept = [c for c in parts if not pattern.search(c)]
    out = "".join(kept).strip().rstrip("，,；;")
    out = re.sub(r"^[^：:]{1,8}[：:]\s*$", "", out)  # 「沈彻：」 with nothing left
    return out


def reconcile_authored(perf: dict[str, Any], flow_out: str, *, listener_present: bool) -> tuple[dict[str, Any], list[str]]:
    """AUTHORED_ONE_END_V1: (the speaker's @演 as one consistent performance, [kinds dropped]).  Pure."""
    perf = dict(perf or {})
    kinds: list[str] = []
    why = end_state_conflict(flow_out, perf.get("end", ""))
    if why:
        perf.pop("end", None)
        kinds.append("END_" + why)
    if listener_present:
        for key in ("visible",):  # 做 plays during the line; a 收 that walks off without looking back is after it
            if perf.get(key) and TURNED_AWAY.search(_clean(perf[key])):
                kept = _drop_clauses(_clean(perf[key]), TURNED_AWAY)
                if kept:
                    perf[key] = kept
                else:
                    perf.pop(key, None)
                if "TURNED_AWAY" not in kinds:
                    kinds.append("TURNED_AWAY")
    return perf, kinds


def lead_pronoun_antecedent(beat: str, prev_subject: str, cast: Cast) -> str:
    """A split beat that opens on 他 / 她 the paragraph left ambiguous is the previous beat's actor when the gender
    fits (Mac line L03 E02 2026-12-08: 「Alessandro 扑上来把她横推到长桌边，枪响，子弹打进他右侧肋下，他整个人被带得撞上墙」
    -- the beat 「他整个人被带得撞上墙」 fell back to the paragraph's first name, Diego).  Unchanged otherwise."""
    if not prev_subject or not cast.name(prev_subject):
        return beat
    gender = _clean((cast.rows.get(prev_subject) or {}).get("gender"))
    pronoun = "他" if _GENDER_MALE.match(gender) else "她" if _GENDER_FEMALE.match(gender) else ""
    if not pronoun:
        return beat
    if re.match(rf"^{pronoun}(?![们人])", beat or ""):
        return cast.name(prev_subject) + beat[1:]
    # the object of a contact move by ANOTHER named actor is never that actor (「Santos 起身扣住他的左臂把他抡回来」 after
    # 「Diego 从椅子上弹起来往门口冲」: 他 = Diego) -> the previous beat's actor
    hit = cast.prefix(beat)
    same_gender = [c for c in cast.mentions(beat) if c != (hit or [""])[0] and _clean(
        (cast.rows.get(c) or {}).get("gender")) == gender]
    if hit and hit[0] != prev_subject and not same_gender:  # 「扣住 Crusher 的后颈把他」: 他 is the one named
        beat = _OBJECT_PRONOUN[pronoun].sub(cast.name(prev_subject), beat)
    return beat


_OBJECT_VERB = r"(?<=[住把推踢踹抡摔拖扳撞砸刺砍拍拽拧捅揪扣抓攥勒掐压])"
_OBJECT_PRONOUN = {p: re.compile(_OBJECT_VERB + p + r"(?![们人])") for p in ("他", "她")}


#: the structure gate's hook window and the state changes it reads as a shock (script_structure_contract_gate)
HOOK_WINDOW_SECONDS = 5.0
HOOK_SHOCK_DIMENSIONS = frozenset({"MOMENTUM", "CONTACT"})


def opening_hook(shots: list[dict[str, Any]]) -> tuple[float, str, str]:
    """(at_seconds, shot_id, type) of the episode's opening hook: the first shot's line (question / dialogue), or the
    first shot as a shock.  A silent first shot with no blow or momentum is no shock: when a line lands inside the
    first 5 s the hook is that line (Mac line L02 E02 2026-12-08: a silent landing, then 「摘了面具」 at 4 s, was
    declared a shock and failed HOOK_SHOT_NOT_SHOCK)."""
    if not shots:
        return 0, "", "shock"

    def line_of(shot: dict[str, Any]) -> str:
        return _clean((shot.get("prompt_spec") or {}).get("dialogue"))

    def kind(line: str) -> str:
        return "question" if re.search(r"[？?]", line) else "dialogue"

    first = shots[0]
    if line_of(first):
        return 0, first.get("shot_id") or "", kind(line_of(first))
    dims = {str(d).upper() for d in first.get("state_delta_dimensions") or []}
    if not dims & HOOK_SHOCK_DIMENSIONS:
        start = 0.0
        for shot in shots:
            if start > HOOK_WINDOW_SECONDS:
                break
            if line_of(shot):
                return round(start, 2), shot.get("shot_id") or "", kind(line_of(shot))
            try:
                start += float(shot.get("target_seconds") or 0)
            except (TypeError, ValueError):
                break
    return 0, first.get("shot_id") or "", "shock"


#: both fighters of a two-person exchange (「两人在阶上角力」, 「两人同时出手」)
BOTH_FIGHTERS = re.compile(r"两人|二人|双方|彼此")


def scene_people(scene: dict[str, Any], cast: Cast) -> list[str]:
    """The character ids the scene's ``@站位`` row places in it, in row order."""
    out: list[str] = []
    for label in ((scene.get("blocking") or {}).get("people") or {}):
        cid = cast.resolve(label) or (cast.mentions(label) or [None])[0]
        if cid and cid not in out:
            out.append(cid)
    return out


def frame_fighters(sh: dict[str, Any], present: list[str], cast: Cast) -> None:
    """A silent fight line names its fighters by pronoun (「她一脚蹬在他胸口」) or as 「两人」: 他 / 她 -> the scene's
    one man / one woman by name, and 「两人」 in a two-person scene frames both (Mac line L02 E02 2026-12-08: five
    of eleven duel shots framed one fighter -- 「她扇柄往下一压」 cast only 陆惊野).  In place; never raises."""
    try:
        act = sh["actions"][-1]
        text = _clean(act.get("text"))
        resolved = resolve_pronouns(text, present, cast)
        if resolved != text:
            act["text"] = resolved
            hit = cast.prefix(resolved)
            if hit and (not act.get("subject") or re.match(r"[他她]", text)):
                act["subject"] = hit[0]  # 「她单手撑住阶沿…」 is her move, whoever the line above was about
        if len(present) == 2 and not act.get("participants") and \
                (BOTH_FIGHTERS.search(resolved) or set(cast.mentions(resolved)) == set(present)):
            first = (cast.mentions(resolved) or [act.get("subject") or present[0]])[0]
            pair = [first, next(c for c in present if c != first)] if first in present else list(present)
            act["participants"] = pair
            sh.setdefault("interaction", pair)
    except Exception:  # noqa: BLE001 -- framing help never breaks the compile
        pass


def split_action_beats(grouped: list[tuple[str, list[dict[str, Any]]]], scenes: list[dict[str, Any]], cast: Cast,
                       prop_owners: dict[str, str] | None = None,
                       budget: float = _ab.EXTRA_SECONDS_MAX) -> dict[str, Any]:
    """Mac line L02 E01 (owner 2026-12-08 「动作戏时长太少」): a silent fight paragraph (掷弓、抽剑、踢刀、扇剑相撞、
    攥腕、甩开) compiled to ONE 2.5 s shot.  Each silent fight paragraph is cut into its beats
    (:func:`action_beats.split_beats`), one silent shot per beat with ``action_beat`` {index, of, seconds, source};
    the engine-made split adds at most ``budget`` s per episode (densest fight first; :func:`action_beats.split_budget`).
    A silent fight shot the writer already wrote as one beat gets ``action_beat`` (source ``writer``) so it plays
    its moves.  The first beat keeps the shot's lead-in / props / visuals, the last its flow / key / reactions.
    In place; returns {split: [{scene, line_no, beats}], skipped_budget: [...], writer_beats}."""
    names = [label for label, _cid in cast.labels]
    by_num = {scene["num"]: scene for scene in scenes}
    candidates: list[dict[str, Any]] = []
    writer_beats = 0
    for num, shots in grouped:
        present = scene_people(by_num.get(num) or {}, cast)
        # NONCOMBAT_BUSINESS_V1 (焚骨宴 E10-S01-05): 侧身 / 挡住 / 攥住 ... are fight moves only in a scene that has a
        # real fight move (a strike / weapon / spell word); in a drama scene they are ordinary business
        fight = any(_ab.is_combat(_clean(a.get("text"))) for sh in shots if sh.get("kind") == "silent"
                    for a in sh.get("actions") or [])
        for sh in shots:
            if sh.get("kind") != "silent" or sh.get("action_beat") or not sh.get("actions"):
                continue
            text = _clean(sh["actions"][-1].get("text"))
            if _ab.is_combat(text, loose=fight) or BOTH_FIGHTERS.search(text) or re.search(r"[他她](?![们人])", text):
                frame_fighters(sh, present, cast)
                text = _clean(sh["actions"][-1].get("text"))
            beats = _ab.split_beats(text, names, loose=fight)
            if len(beats) >= 2:
                candidates.append({"key": (num, id(sh)), "beats": beats, "line_no": sh.get("line_no")})
            elif _ab.is_combat(text, loose=fight):
                sh["action_beat"] = {"index": 1, "of": 1, "seconds": _ab.beat_seconds(text), "source": "writer",
                                     "line_no": sh.get("line_no")}
                writer_beats += 1
    granted = _ab.plan_splits(candidates, budget)
    report = {"split": [], "skipped_budget": [], "writer_beats": writer_beats,
              "extra_seconds_max": budget}
    for cand in candidates:
        if cand["key"] not in granted:
            report["skipped_budget"].append({"scene": cand["key"][0], "line_no": cand["line_no"],
                                             "beats": len(cand["beats"])})
    for gi, (num, shots) in enumerate(grouped):
        out: list[dict[str, Any]] = []
        for sh in shots:
            beats = granted.get((num, id(sh)))
            if not beats:
                out.append(sh)
                continue
            src = sh["actions"][-1]
            n = len(beats)
            fighters = cast.mentions(_clean(src.get("text")))
            prev_subject = ""
            for i, beat in enumerate(beats):
                beat = resolve_pronouns(beat, fighters, cast)
                beat = lead_pronoun_antecedent(beat, prev_subject, cast)
                participants = interaction_participants(beat, by_num.get(num) or {}, cast, prop_owners, []) \
                    or (fighters[:2] if len(fighters) >= 2 and not cast.mentions(beat) else [])
                hit = cast.prefix(beat)
                if not participants and len(fighters) == 2 and _ab.is_combat(beat):
                    # a blow of a two-fighter exchange frames both (「陆惊野自阶上劈下」 framed only the striker)
                    lead = hit[0] if hit and hit[0] in fighters else fighters[0]
                    participants = [lead, next(c for c in fighters if c != lead)]
                subject = hit[0] if hit else (cast.mentions(beat) or [src.get("subject") or ""])[0]
                # a beat cut at 「；」/「，」 keeps no dangling clause mark (it read 「横扫她腰间；。」 in the prompt)
                act = {**src, "text": beat.rstrip("，,、；; "), "paragraph": _clean(src.get("text")),
                       "subject": participants[0] if participants and not hit else subject}
                prev_subject = act["subject"]
                if participants:
                    act["participants"] = participants
                else:
                    act.pop("participants", None)
                new = {"kind": "silent", "actions": (sh["actions"][:-1] if i == 0 else []) + [act],
                       "reactions": list(sh.get("reactions") or []) if i == n - 1 else [],
                       "lead_in": list(sh.get("lead_in") or []) if i == 0 else [],
                       "props": list(sh.get("props") or []) if i == 0 else [],
                       "visual": list(sh.get("visual") or []) if i == 0 else [],
                       "tags": list(sh.get("tags") or []), "line_no": sh.get("line_no"),
                       "action_beat": {"index": i + 1, "of": n, "seconds": _ab.beat_seconds(beat),
                                       "source": "engine_split", "line_no": sh.get("line_no")}}
                if participants:
                    new["interaction"] = participants
                if i == n - 1:
                    for key in ("flow", "key", "merged", "folded"):
                        if sh.get(key):
                            new[key] = sh[key]
                out.append(new)
            report["split"].append({"scene": num, "line_no": sh.get("line_no"), "beats": beats,
                                    "seconds": [_ab.beat_seconds(b) for b in beats]})
        grouped[gi] = (num, out)
    return report


# =========================================================================== silent units policy (E27)
def _tag_heads(shot: dict[str, Any]) -> set[str]:
    return {str(t).partition(":")[0] for t in shot.get("tags") or []}


def silent_readable(shot: dict[str, Any]) -> bool:
    """A silent shot that carries a beat the viewer can read: the writer tagged it as one, or it is an entrance /
    exit (someone walks in or out: a WIDE of its own, never folded into a line)."""
    if _tag_heads(shot) & SILENT_READABLE_TAGS:
        return True
    text = "".join(_clean(a.get("text")) for a in shot.get("actions") or [])
    return _has_any(text, screenplay_lexicon().get("entrance_words_zh") or [])


def silent_exempt(shot: dict[str, Any]) -> bool:
    return bool(_tag_heads(shot) & SILENT_EXEMPT_TAGS)


def _action_load(*shots: dict[str, Any]) -> tuple[int, int]:
    rows = [a for sh in shots for a in sh.get("actions") or []]
    return len(rows), sum(len(_clean(a.get("text"))) for a in rows)


def _fits(*shots: dict[str, Any]) -> bool:
    count, chars = _action_load(*shots)
    return count <= FOLD_MAX_ACTIONS and chars <= FOLD_MAX_CHARS


def _merge_tags(first: list[str], second: list[str]) -> list[str]:
    return list(dict.fromkeys([*first, *second]))


def _own_tags(item: dict[str, Any]) -> list[str]:
    """The tags a row gives the shot it is added to; "the picture goes on" is about the row's own start, not that shot's."""
    return [t for t in item.get("tags") or [] if t != _cont._take.TAG]


def _fold_into(target: dict[str, Any], src: dict[str, Any], where: str) -> None:
    """Fold the silent ``src`` into the dialogue ``target``: before its line (``next``) or after it (``prev``).  The
    target's own tags win the beat role (they come last); the silent shot's reactions play as the target's
    listener reactions, so no lead-in second is added."""
    if where == "next":
        target["actions"] = [*src["actions"], *target["actions"]]
        target["lead_in"] = [*src.get("lead_in", []), *target["lead_in"]]
        target["reactions"] = [*src.get("reactions", []), *target["reactions"]]
        target["visual"] = [*src.get("visual", []), *target.get("visual", [])]
        if src.get("same_take") or target.get("same_take"):  # the joined shot opens where the silent row did
            target["same_take"] = bool(src.get("same_take"))
    else:
        target["actions"] = [*target["actions"], *src["actions"]]
        target["reactions"] = [*target["reactions"], *src.get("lead_in", []), *src.get("reactions", [])]
        target["visual"] = [*target.get("visual", []), *src.get("visual", [])]
    target["props"] = [*target["props"], *src.get("props", [])]
    target["tags"] = _merge_tags(src.get("tags") or [], target.get("tags") or [])
    target.setdefault("folded", []).append({"line_no": src.get("line_no"), "where": where,
                                            "text": "".join(_sentence(a["text"]) for a in src["actions"])})


def _procedure_rank(shot: dict[str, Any]) -> int:
    """How readable a foldable silent step still is: 0 untagged, 1 ``#招牌`` (signature business), 2 ``#转折``."""
    heads = _tag_heads(shot)
    return 2 if "转折" in heads else 1 if heads else 0


def apply_silent_policy(shots: list[dict[str, Any]], scene_num: str,
                        allowed: set[Any] | None = None, cast: Cast | None = None) -> dict[str, Any]:
    """Fold / merge the scene's silent procedure shots in place.  {applied, warnings, before, after}.

    1. an untagged (or only ``#转折`` / ``#招牌``) silent shot folds into the adjacent dialogue shot -- the line it
       leads into when its subject speaks next or nobody spoke just before, else the line it follows -- while that
       shot keeps <= FOLD_MAX_ACTIONS actions / FOLD_MAX_CHARS characters (an off-screen line never takes one);
    2. two silent shots in a row (not both the music passage) merge into one when they fit, else warn;
    3. more than SILENT_PER_SCENE_MAX silent shots (music passage / reaction close-ups exempt) warn.

    ``allowed`` (runtime-aware folding, :func:`fold_budget`): the ``line_no`` of the silent shots the runtime budget
    lets go; any other one is kept (``SILENT_KEPT_FOR_RUNTIME``) and still gets its SILENT_* advisory.  None = all.
    ``removed`` in the result: [{line_no, rank, scene}] of the shots folded / merged away.

    An interaction shot (``interaction``: [actor, target]) folds only into a line that already frames both
    (:func:`frames`, needs ``cast``), and never merges with another silent shot."""
    applied: list[str] = []
    warnings: list[str] = []
    removed: list[dict[str, Any]] = []

    def budget_ok(sh: dict[str, Any]) -> bool:
        if allowed is None or sh.get("line_no") in allowed:
            return True
        tag = f"SILENT_KEPT_FOR_RUNTIME:{scene_num}:L{sh.get('line_no')}"
        if tag not in warnings:
            warnings.append(tag)
        return False

    before = sum(1 for sh in shots if sh["kind"] == "silent")
    i = 0
    while i < len(shots):
        sh = shots[i]
        if sh["kind"] != "silent" or silent_readable(sh) or not sh.get("actions"):
            i += 1
            continue
        prv = shots[i - 1] if i > 0 else None
        nxt = shots[i + 1] if i + 1 < len(shots) else None
        subject = next((a.get("subject") for a in sh["actions"] if a.get("subject")), "")
        options = []
        for cand, where in ((nxt, "next"), (prv, "prev")):
            if cand is None or cand["kind"] != "dialogue" or _offscreen(cand.get("paren", "")):
                continue
            options.append((cand, where))
        # the subject's own line first (he does it while he speaks), then the line it leads into
        options.sort(key=lambda o: (o[0].get("speaker") != subject, o[1] != "next"))
        fitting = [(cand, where) for cand, where in options if _fits(cand, sh)]
        if sh.get("interaction"):
            fitting = [(cand, where) for cand, where in fitting
                       if cast is not None and set(sh["interaction"]) <= frames(cand, cast)]
        if not fitting or not budget_ok(sh):
            warnings.append(f"SILENT_PROCEDURE_KEPT:{scene_num}:L{sh.get('line_no')}")
            i += 1
            continue
        cand, where = fitting[0]
        removed.append({"line_no": sh.get("line_no"), "rank": _procedure_rank(sh), "scene": scene_num})
        _fold_into(cand, sh, where)
        applied.append(f"SILENT_FOLDED:{scene_num}:L{sh.get('line_no')}->{where}:L{cand.get('line_no')}")
        del shots[i]
    i = 1
    while i < len(shots):
        a, b = shots[i - 1], shots[i]
        if a["kind"] == "silent" and b["kind"] == "silent" and not ("音乐" in _tag_heads(a) and "音乐" in _tag_heads(b)):
            if a.get("action_beat") and b.get("action_beat"):  # ACTION_BEATS_V1: exchanged fight beats stay apart
                i += 1
                continue
            if _fits(a, b) and not (silent_exempt(a) or silent_exempt(b) or a.get("interaction") or b.get("interaction")) \
                    and budget_ok(b):
                removed.append({"line_no": b.get("line_no"), "rank": _procedure_rank(b), "scene": scene_num})
                a["actions"] = [*a["actions"], *b["actions"]]
                a["reactions"] = [*a["reactions"], *b.get("lead_in", []), *b["reactions"]]
                a["props"] = [*a["props"], *b["props"]]
                a["visual"] = [*a.get("visual", []), *b.get("visual", [])]
                a["tags"] = _merge_tags(a["tags"], b["tags"])
                a.setdefault("merged", []).append(b.get("line_no"))
                applied.append(f"SILENT_MERGED:{scene_num}:L{b.get('line_no')}->L{a.get('line_no')}")
                del shots[i]
                continue
            warnings.append(f"SILENT_RUN:{scene_num}:L{b.get('line_no')}")
        i += 1
    counted = [sh for sh in shots if sh["kind"] == "silent" and not silent_exempt(sh)
               and (sh.get("action_beat") or {}).get("index", 1) == 1]  # a fight's beats count once
    if len(counted) > SILENT_PER_SCENE_MAX:
        warnings.append(f"SILENT_UNITS_OVER:{scene_num}:{len(counted)}")
    return {"applied": applied, "warnings": warnings, "before": before, "removed": removed,
            "after": sum(1 for sh in shots if sh["kind"] == "silent")}


def _grouped_estimate(grouped: list[list[dict[str, Any]]], language: str) -> float:
    """The cut estimate (:func:`cut_runtime_estimate`'s model) of the grouped, not yet compiled shots."""
    total = 0.0
    for shots in grouped:
        for sh in shots:
            if sh["kind"] == "dialogue":
                total += _cut_dialogue_seconds(f"X：{sh.get('line') or ''}", language)
            else:
                heads = _tag_heads(sh)
                total += CUT_REACTION_SECONDS if "反应" in heads else CUT_MUSIC_SECONDS if "音乐" in heads \
                    else CUT_SILENT_SECONDS
    return total


def fold_budget(grouped: list[tuple[str, list[dict[str, Any]]]], language: str, target: float) -> dict[str, Any]:
    """Runtime-aware folding (E27 2026-11-25): which silent shots may fold / merge while the post-fold cut estimate
    stays >= RUNTIME_FOLD_FLOOR x target.  A dry run finds the foldable ones; they are granted in order -- the
    opening scene first (the owner's complaint was the opening), then the least readable step (untagged before
    ``#招牌`` before ``#转折``), then script order -- each costing CUT_SILENT_SECONDS of cut.  Pure."""
    import copy as _copy  # noqa: PLC0415
    pre = _grouped_estimate([shots for _, shots in grouped], language)
    floor = RUNTIME_FOLD_FLOOR * target
    budget = pre - floor
    candidates = []
    for order, (num, shots) in enumerate(grouped):
        for row in apply_silent_policy(_copy.deepcopy(shots), num)["removed"]:
            candidates.append((order, row["rank"], row["line_no"] or 0, row))
    allowed: set[Any] = set()
    spent = 0.0
    for _, _, _, row in sorted(candidates, key=lambda c: c[:3]):
        if spent + CUT_SILENT_SECONDS <= budget + 1e-9:
            allowed.add(row["line_no"])
            spent += CUT_SILENT_SECONDS
    return {"pre_fold_estimate": round(pre, 1), "floor_seconds": round(floor, 1), "target_seconds": target,
            "foldable": len(candidates), "allowed": allowed, "granted": len(allowed),
            "held_back": sorted(c[3]["line_no"] for c in candidates if c[3]["line_no"] not in allowed),
            "post_fold_estimate": round(pre - spent, 1)}


def _visual_block(sh: dict[str, Any], shot_id: str, visible: list[tuple[str, str]], env_zh: str,
                  business_by_id: dict[str, str], tr: "Translations") -> dict[str, Any]:
    """``prompt_spec.visual`` (E27 脑补): {stakes, detail, environment, business: {cid}} + English twins.  An
    unanswered twin is left out (the H3 prompt omits the sentence); never a blocker."""

    def en(text: str) -> str:
        value = tr.get("visual", text, shot_id, VISUAL_EN_NONE)
        return "" if value == VISUAL_EN_NONE else value

    out: dict[str, Any] = {}
    rows = sh.get("visual") or []
    stakes = "；".join(_clean(v["text"]) for v in rows if v.get("stakes") and _clean(v["text"]))
    detail = "".join(_sentence(v["text"]) for v in rows if not v.get("stakes") and _clean(v["text"]))
    for key, text in (("stakes", stakes), ("detail", detail), ("environment", env_zh)):
        if text:
            out[key] = text
            english = en(text)
            if english:
                out[f"{key}_en"] = english
    business = {cid: business_by_id[cid] for cid, _ in visible if business_by_id.get(cid)}
    if business:
        out["business"] = business
        english = {cid: en(text) for cid, text in business.items()}
        english = {cid: text for cid, text in english.items() if text}
        if english:
            out["business_en"] = english
    return out


def _shot_scene(shot: dict[str, Any]) -> str:
    """The shot's scene key: ``scene_id`` / ``scene`` when set, else the ``S<nn>`` of an ``E01-S02-03`` shot id."""
    for key in ("scene_id", "scene"):
        if _clean(shot.get(key)):
            value = _clean(shot.get(key))
            m = re.search(r"S\d+", value)
            return m.group(0) if m else value
    m = re.search(r"-(S\d+)-", _clean(shot.get("shot_id")))
    return m.group(1) if m else "?"


def cut_runtime_estimate(shots: list[dict[str, Any]], *, language: str = "zh", target: Any = None,
                         target_declared: bool | None = None, unit_model: str = "",
                         render_style: str = "") -> dict[str, Any]:
    """The expected content runtime of the cut (after folding, after S7's trims) vs the brief target.

    {nominal_seconds, estimated_cut_seconds, target_seconds, target_declared, ratio, warn_below, warn_above,
    hold_below, band_seconds, dialogue_seconds, silent_units, per_shot, warning}.  ``warning`` is
    ``RUNTIME_ESTIMATE_SHORT:<est>s<<floor>s(target T)`` below RUNTIME_WARN_RATIO x target,
    ``RUNTIME_ESTIMATE_LONG:<est>s><ceiling>s(target T)`` above RUNTIME_LONG_RATIO x target, else ''.
    ``per_shot`` rows {shot_id, scene, seconds, dialogue} feed the concrete trim / add plan
    (:func:`runtime_band_plan`).  Never raises."""
    try:
        declared = float(target) if target not in (None, "") else None
    except (TypeError, ValueError):
        declared = None
    goal = declared or RUNTIME_DEFAULT_TARGET_SECONDS
    nominal = dialogue = silent_total = 0.0
    silent_units = 0
    per_shot: list[dict[str, Any]] = []
    chunk_seconds = None
    fight_seconds: dict[str, float] = {}
    if str(unit_model or "").upper() == "SCENE_CHUNK":
        # SCENE_CHUNK (tools/h3_scene_chunk.py): S7 keeps each chunk whole, so the cut is the shots' natural in-chunk
        # times (line + pad, lead-in reaction, entrance, insert, silent beat)
        try:
            try:
                from tools import h3_scene_chunk as _hc  # noqa: PLC0415
            except ModuleNotFoundError:  # pragma: no cover
                import h3_scene_chunk as _hc  # type: ignore  # noqa: PLC0415
            chunk_seconds = _hc.natural_shot_seconds
            fight_seconds = _hc.six_section_fight_seconds(shots or [], language=language)
        except Exception:  # noqa: BLE001 -- the LINE_UNIT estimate
            chunk_seconds = None
    for shot in shots or []:
        if not isinstance(shot, dict):
            continue
        try:
            nominal += float(shot.get("target_seconds") or 0)
        except (TypeError, ValueError):
            pass
        spec = shot.get("prompt_spec") if isinstance(shot.get("prompt_spec"), dict) else {}
        line = _clean(spec.get("dialogue") or shot.get("dialogue"))
        spoken = bool(line and line.split("：", 1)[-1].strip())
        if chunk_seconds is not None:
            seconds = fight_seconds.get(_clean(shot.get("shot_id"))) or float(chunk_seconds(shot, language))
        elif spoken:
            seconds = _cut_dialogue_seconds(line, language, render_style)
        else:
            role = _clean(spec.get("beat_role")).upper()
            seconds = (CUT_REACTION_SECONDS if role == "REACTION" else
                       CUT_MUSIC_SECONDS if role == "MUSIC_PASSAGE" else CUT_SILENT_SECONDS)
        if spoken:
            dialogue += seconds
        else:
            silent_units += 1
            silent_total += seconds
        per_shot.append({"shot_id": _clean(shot.get("shot_id")), "scene": _shot_scene(shot),
                         "seconds": round(seconds, 2), "dialogue": spoken,
                         "line": line.split("：", 1)[-1].strip()[:40] if spoken else ""})
    estimate = round(dialogue + silent_total, 1)
    ratio = round(estimate / goal, 3) if goal else 0.0
    floor = round(goal * RUNTIME_WARN_RATIO, 1)
    ceiling = round(goal * RUNTIME_LONG_RATIO, 1)
    warning = (f"RUNTIME_ESTIMATE_SHORT:{estimate:g}s<{floor:g}s(target {goal:g}s)" if estimate < floor else
               f"RUNTIME_ESTIMATE_LONG:{estimate:g}s>{ceiling:g}s(target {goal:g}s)" if estimate > ceiling else "")
    return {"nominal_seconds": round(nominal, 1), "estimated_cut_seconds": estimate, "target_seconds": goal,
            "target_declared": declared is not None if target_declared is None else target_declared,
            "ratio": ratio, "warn_below": RUNTIME_WARN_RATIO, "warn_above": RUNTIME_LONG_RATIO,
            "hold_below": RUNTIME_HOLD_RATIO, "band_seconds": [floor, ceiling],
            "dialogue_seconds": round(dialogue, 1), "silent_units": silent_units, "per_shot": per_shot,
            "render_style": _clean(render_style) or "live_action", "warning": warning}


#: RUNTIME_BAND_V1: what the writer does about RUNTIME_ESTIMATE_LONG (no story text; the plan names the scenes / lines)
RUNTIME_LONG_FIX = ("the cut will run long of the brief: compress, do not pad and do not just shave each line -- merge "
                    "two consecutive lines of one speaker into one, cut a line that restates what the scene already "
                    "showed or explains the plot, tighten the longest lines to their point, drop a silent step that "
                    "repeats a beat; keep every plot event, the opening hook and the ending hook")


def runtime_band_plan(estimate: dict[str, Any], *, max_rows: int = 4) -> str:
    """RUNTIME_BAND_V1: the concrete trim / add instruction for an estimate outside the band: how many seconds, which
    scenes carry the most / least time and which lines to compress (LONG) or which scenes to deepen (SHORT).
    '' inside the band.  Pure, never raises."""
    try:
        warning = str((estimate or {}).get("warning") or "")
        rows = [r for r in (estimate or {}).get("per_shot") or [] if isinstance(r, dict)]
        if not warning or not rows:
            return ""
        est = float(estimate.get("estimated_cut_seconds") or 0)
        goal = float(estimate.get("target_seconds") or RUNTIME_DEFAULT_TARGET_SECONDS)
        low, high = (estimate.get("band_seconds") or [goal * RUNTIME_WARN_RATIO, goal * RUNTIME_LONG_RATIO])[:2]
        scenes: dict[str, float] = {}
        for r in rows:
            scenes[r["scene"]] = scenes.get(r["scene"], 0.0) + float(r.get("seconds") or 0)
        fmt = lambda pairs: "，".join(f"{k} {v:.0f} 秒" for k, v in pairs)  # noqa: E731
        if warning.startswith("RUNTIME_ESTIMATE_LONG"):
            need, ideal = round(est - float(high), 1), round(est - goal, 1)
            ranked = sorted(scenes.items(), key=lambda kv: -kv[1])
            lines = sorted((r for r in rows if r.get("dialogue")), key=lambda r: -float(r["seconds"]))[:max_rows]
            silent = [r for r in rows if not r.get("dialogue")][:max_rows]
            out = [f"压缩方案（RUNTIME_BAND_V1）：估算成片 {est:g} 秒，目标 {goal:g} 秒（±10% = {float(low):g}–"
                   f"{float(high):g} 秒）。至少删 {need:g} 秒，最好删约 {ideal:g} 秒回到目标。",
                   "按场用时（先压最长的场）：" + fmt(ranked[:max_rows]) + "。",
                   "最长的台词（并句、删复述、收紧到要点）：" + "；".join(
                       f"{r['shot_id']} {float(r['seconds']):g} 秒「{r['line']}」" for r in lines) + "。"]
            if silent:
                out.append("无声镜（重复节拍的删掉，开场钩子和结尾钩子保留）：" + "，".join(
                    f"{r['shot_id']} {float(r['seconds']):g} 秒" for r in silent) + "。")
            out.append("不删剧情事件，不加新场；不要只把每句压短一点。")
            return "".join(out)
        need = round(float(low) - est, 1)
        ranked = sorted(scenes.items(), key=lambda kv: kv[1])
        return (f"补足方案（RUNTIME_BAND_V1）：估算成片 {est:g} 秒，目标 {goal:g} 秒（±10% = {float(low):g}–"
                f"{float(high):g} 秒），至少补 {need:g} 秒。用时最短的场（在这些场里加交锋：一次要求被拒、一句反问、"
                "一次反击）：" + fmt(ranked[:max_rows]) + "。不加无声插入镜、不加新剧情事件、不加填充字。")
    except Exception:  # noqa: BLE001 -- a plan never breaks the estimate
        return ""


def runtime_long_fix(estimate: dict[str, Any] | None = None) -> str:
    """The writer's fix for RUNTIME_ESTIMATE_LONG: compress, with the concrete plan when the estimate carries one."""
    plan = runtime_band_plan(estimate or {})
    return f"{RUNTIME_LONG_FIX}. {plan}" if plan else RUNTIME_LONG_FIX


#: what the writer does about RUNTIME_ESTIMATE_SHORT (no story text)
RUNTIME_SHORT_FIX = ("the cut will run short of the brief after S7's trims (silent steps were folded into lines): "
                     "deepen the scenes you have -- more back-and-forth exchanges, a resisted demand, one more turn "
                     "per scene, the source's own business and reactions inside the lines; never pad with silent "
                     "inserts or new plot events")
#: the same on a fight brief (Mac line L02 E02 2026-12-08: the generic fix made the writer of a 45 s duel piece add
#: three dialogue lines and fold its fight beats into fewer, longer lines)
RUNTIME_SHORT_FIX_ACTION = ("the cut will run short of the brief after S7's trims: this is a fight episode -- add "
                            "fight time, not talk: split every compound fight line into one exchange per silent line "
                            "(attack / parry / counter / reposition / result, each 2-3 s, who, which prop, where it "
                            "lands, how the other body or weapon is moved) and add a dodge or reposition beat; do not "
                            "add dialogue lines or new plot events")


def runtime_short_fix(brief: dict[str, Any] | None) -> str:
    """The writer's fix for RUNTIME_ESTIMATE_SHORT: fight beats on a fight brief, deeper scenes otherwise."""
    try:
        return RUNTIME_SHORT_FIX_ACTION if _ab.action_heavy(brief) else RUNTIME_SHORT_FIX
    except Exception:  # noqa: BLE001
        return RUNTIME_SHORT_FIX


def _english(language: Any) -> bool:
    """English -- or Spanish (2026-12-14): the Western short-drama rules (15 s opening, beat gaps, the stressed word
    in the English Delivery) are language-of-market rules, and a Spanish line is played to the same market."""
    lang = _clean(language).lower()
    return lang == "en" or lang.startswith("en-") or lang.startswith("en_") or _spanish(lang)


def stress_delivery_en(delivery_en: str, word: str) -> str:
    """The English Delivery with the stressed word: 'low and tight, landing the stress on "never"'.  Put first when
    the Delivery is long (the H3 renderer cuts it at ~240 characters)."""
    clause = f'landing the stress on "{word}"'
    body = _clean(delivery_en).rstrip(" .;,")
    if not body:
        return clause
    if clause.lower() in body.lower():
        return body
    if len(body) + len(clause) + 2 > 220:
        return f"{clause}, {body[:1].lower()}{body[1:]}"
    return f"{body}, {clause}"


def _shot_seconds_fn(language: str) -> Any:
    try:
        try:
            from tools import h3_scene_chunk as _hc  # noqa: PLC0415
        except ModuleNotFoundError:  # pragma: no cover - flat sys.path deployments
            import h3_scene_chunk as _hc  # type: ignore  # noqa: PLC0415
        return lambda shot: float(_hc.natural_shot_seconds(shot, language))
    except Exception:  # noqa: BLE001
        return lambda shot: float(shot.get("target_seconds") or 0)


def beat_gaps(shots: list[dict[str, Any]], language: str = "zh") -> dict[str, Any]:
    """English short-drama report (2026-12-07): the story beats (tagged conflict / reveal / turn / payoff / joke /
    hook / ending shots) on the cut clock (natural in-cut times) and the gaps between them -- from the cut's start to
    the first beat, between beats, and from the last beat to the end.  ``longest``: {seconds, from, to}."""
    seconds_of = _shot_seconds_fn(language)
    clock, beats, rows = 0.0, [], []
    for shot in shots:
        role = _clean((shot.get("prompt_spec") or {}).get("beat_role")).upper()
        if role in STORY_BEAT_ROLES:
            beats.append({"at": round(clock, 1), "shot_id": shot.get("shot_id"), "role": role})
        try:
            clock += seconds_of(shot)
        except Exception:  # noqa: BLE001
            clock += float(shot.get("target_seconds") or 0)
    marks = [{"at": 0.0, "shot_id": "START"}] + beats + [{"at": round(clock, 1), "shot_id": "END"}]
    for a, b in zip(marks, marks[1:]):
        rows.append({"from": a["shot_id"], "to": b["shot_id"], "seconds": round(b["at"] - a["at"], 1)})
    longest = max(rows, key=lambda r: r["seconds"]) if rows else None
    gaps = [r["seconds"] for r in rows[1:-1]]
    return {"beats": beats, "gaps": rows, "longest": longest, "estimated_seconds": round(clock, 1),
            "mean_gap": round(sum(gaps) / len(gaps), 1) if gaps else None}


def opening_timeline(shots: list[dict[str, Any]], language: str = "zh") -> dict[str, Any]:
    """Research report 2026-12-03: what is on screen at 3 / 10 / 30 s of the cut (the shots' natural in-cut times,
    tools/h3_scene_chunk; nominal target_seconds when that module is missing) and when the first tagged conflict /
    contrast beat starts.  ``checkpoints``: [{at, shot_id, event, authored_action}]."""
    try:
        try:
            from tools import h3_scene_chunk as _hc  # noqa: PLC0415
        except ModuleNotFoundError:  # pragma: no cover - flat sys.path deployments
            import h3_scene_chunk as _hc  # type: ignore  # noqa: PLC0415
        seconds_of = lambda shot: float(_hc.natural_shot_seconds(shot, language))  # noqa: E731
    except Exception:  # noqa: BLE001
        seconds_of = lambda shot: float(shot.get("target_seconds") or 0)  # noqa: E731
    marks, rows, clock, first = list(OPENING_CHECKPOINTS), [], 0.0, None
    for shot in shots:
        spec = shot.get("prompt_spec") or {}
        action = spec.get("action") or {}
        try:
            dur = seconds_of(shot)
        except Exception:  # noqa: BLE001
            dur = float(shot.get("target_seconds") or 0)
        if first is None and _clean(spec.get("beat_role")).upper() in OPENING_CONFLICT_ROLES:
            first = {"at": round(clock, 1), "shot_id": shot.get("shot_id"), "role": _clean(spec.get("beat_role"))}
        while marks and clock + dur >= marks[0]:
            line = _clean(spec.get("dialogue") or shot.get("dialogue"))
            event = _clean(action.get("primary_action")) or line
            rows.append({"at": marks.pop(0), "shot_id": shot.get("shot_id"), "event": event[:60],
                         "authored_action": action.get("source") == AUTHORED})
        clock += dur
        if not marks and first is not None:
            break
    return {"checkpoints": rows, "first_conflict": first}


def opening_check(shots: list[dict[str, Any]], scenes: list[dict[str, Any]], language: str = "zh") -> dict[str, Any]:
    """The first ~OPENING_WINDOW_SECONDS must show who / where / what is at stake (E27: 阿夜, bound to the
    pillar, was not on screen for the first 15 s).  Warnings only."""
    warnings: list[str] = []
    clock, window = 0.0, []
    for shot in shots:
        if clock >= OPENING_WINDOW_SECONDS:
            break
        window.append(shot)
        clock += float(shot.get("target_seconds") or 0)
    seen = {_clean(r.get("character_id")) for s in window for r in (s.get("prompt_spec") or {}).get("cast") or []
            if isinstance(r, dict)}
    first = scenes[0] if scenes else {}
    unseen = [cid for cid in first.get("present") or [] if cid not in seen]
    warnings += [f"OPENING_CAST_UNSEEN:{cid}" for cid in unseen]
    stakes = any(((s.get("prompt_spec") or {}).get("visual") or {}).get("stakes") for s in window)
    if scenes and not stakes:
        warnings.append(f"OPENING_STAKES_UNDECLARED:{_clean(first.get('scene_id'))}")
    silent = sum(1 for s in window if not s.get("dialogue"))
    if silent >= 2:
        warnings.append(f"OPENING_SILENT_HEAVY:{silent}")
    timeline = opening_timeline(shots, language)
    first_at = (timeline["first_conflict"] or {}).get("at")
    limit = OPENING_CONFLICT_MAX_SECONDS_EN if _english(language) else OPENING_CONFLICT_MAX_SECONDS
    if shots and (first_at is None or first_at > limit):
        warnings.append("OPENING_CONFLICT_LATE:" + ("none" if first_at is None else f"{first_at:g}s"))
    return {"warnings": warnings, "window_shots": [s.get("shot_id") for s in window], "cast_seen": sorted(seen),
            "cast_unseen": unseen, "stakes_visible": stakes, "silent_shots": silent, **timeline}


def _offscreen(paren: str) -> bool:
    tokens = [t.strip() for t in re.split(r"[，,、；;\s]+", paren or "") if t.strip()]
    offs = set(screenplay_lexicon().get("offscreen_tokens") or [])
    return any(t.upper() in {o.upper() for o in offs} for t in tokens)


def _addressee(paren: str, cast: Cast) -> str:
    # 「背对三个徒弟」 is where the speaker's back is, not who the line is said to (Mac line L01 E02 2026-12-09)
    m = re.search(r"(?<![背])对([^，,、；;）)]+)", paren or "")
    if m:
        return cast.resolve(m.group(1)) or (cast.prefix(m.group(1)) or ("", ""))[0]
    # ENGLISH_ADDRESSEE_V1 (ROAN "Everyday finds" E03, 2026-12-17): 「(to Miri, across the whole room)」 was not read, the
    # listener was guessed, and the speaker's eyes went to whoever stood nearest
    for part in re.split(r"[，,、；;]", paren or ""):
        m = re.match(r"\s*to\s+(?:the\s+)?([A-Za-z][\w'’. -]*)", part, re.I)
        if m:
            who = cast.resolve(m.group(1).strip()) or cast.resolve(part.strip()[3:].strip()) \
                or (cast.prefix(m.group(1).strip()) or ("", ""))[0]
            if who:
                return who
    return ""


#: ENGLISH_TOUCH_V1: in an English action a person named only as a place ("from beside Jo, toward Miri") is not touched
_EN_PLACED_BY = re.compile(r"\b(?:beside|behind|towards?|past|near|next to|in front of|away from|opposite|between)\s+"
                           r"(?:the\s+)?[A-Z][\w'’-]*(?:\s+and\s+(?:the\s+)?[A-Z][\w'’-]*)?")


def _touch_named(action_texts: list[str], named: list[str], cast: Cast) -> list[str]:
    """The named people an action can land on: for an English action, those of the clause with the contact in it that are
    not only a place.  A Chinese action keeps every name, as before."""
    text = " ".join(action_texts)
    if re.search(r"[\u3400-\u9fff]", text):
        return named
    hit: list[str] = []
    for clause in re.split(r"[,.;]", text):
        if _contact(clause):
            hit += cast.mentions(_EN_PLACED_BY.sub(" ", clause))
    return [c for c in named if c in hit]


#: PRESENCE_V1 directing-script wording of a presence state
PRESENCE_ZH = {"transformed": "不再以人形在场", "exit": "离场", "dead": "已死（不作听者）", "carried": "被带着（不作听者）"}


def _addressed_to_nonperson(paren: str, perf: Any, cast: Cast, prop_rows: dict[str, dict[str, Any]]) -> bool:
    """PRESENCE_V1: the line is said to a creature / an object (a registered prop's name in 「对…」 or in the @演
    listener note), to oneself or to nobody (自言自语 / 听=（无人）) -- it gets no human over-the-shoulder listener."""
    names = [n for row in prop_rows.values()
             for n in [_clean(row.get("name"))] + [_clean(a) for a in row.get("aliases") or []] if n]
    m = re.search(r"对([^，,、；;）)]+)", paren or "")
    target = m.group(1) if m else ""
    if target and not cast.mentions(target):
        if _cont.SELF_ADDRESS.search(target) or any(n in target for n in names):
            return True
    if re.search(r"自言自语|自语|独白", paren or ""):
        return True
    # the @演 listener note in parentheses is the writer's "nobody listens" form: 听=（无人） / 听=（蛟龙昏迷）
    note = _clean((perf or {}).get("listener")) if isinstance(perf, dict) else ""
    if re.fullmatch(r"[（(][^（()）]+[）)]", note) and not cast.mentions(note):
        return bool(_cont.SELF_ADDRESS.search(note) or any(n in note for n in names))
    return False


def _explicit_emotion(paren: str) -> str:
    m = re.search(r"(?:情绪|emotion)\s*[=＝:：]\s*(\S)", paren or "")
    return m.group(1) if m else ""


def _delivery_cues(paren: str) -> str:
    tokens = [t.strip() for t in re.split(r"[，,、；;]+", paren or "") if t.strip()]
    offs = {o.upper() for o in screenplay_lexicon().get("offscreen_tokens") or []}
    keep = [t for t in tokens if t.upper() not in offs and not re.match(r"^(?:对|情绪|emotion)", t)]
    return "，".join(keep)


#: owner 2026-12-03 (0899 E24 "voices have flat emotion"): the parenthetical tokens that direct the VOICE (pitch,
#: volume, pace, breath, pause, tone) -- a face / body token (皱眉, 垂首) is not a vocal cue and became "No vocal
#: quality is specified." on H3
VOCAL_TOKEN = re.compile(r"声|音|嗓|语|调|腔|气|息|喘|哽|颤|抖|哑|沙|尖|粗|笑|哭|叹|喊|吼|嚷|叫|骂|嘟囔|喃|低|高|"
                         r"轻|重|快|慢|急|缓|顿|停|拖|拉长|冷|淡|柔|软|硬|平|稳|狠|厉|闷|脆|咬|压|扬|沉|飘|紧|"
                         r"耳语|悄|大声|小声|一字一|结巴|迟疑|犹豫|赔笑|讨好|不耐|嘲|讥|讽|怒|恼|慌|怯|温|甜|冲")
#: a parenthetical token about the face / body only (皱眉, 垂首, 回头, 看着他): not a voice cue, dropped from the Delivery
BODY_TOKEN = re.compile(r"眉|垂首|低头|抬头|回头|扭头|点头|摇头|偏头|眼|目光|看|望|盯|瞪|瞥|瞄|打量|端详|扫视|手|指尖|掌|拳|拍|握|抱|搂|"
                        r"推开|拉住|扶|递|接过|起身|坐下|站起|走|跑|后退|退后|"
                        r"靠|转身|侧身|俯|仰|弯腰|鞠|跪|踱|凑|挪|背对|面向|嘴角|撇嘴|咬唇|抿")
#: a 裂 / 漏 clause that is about the voice (「说到不掺和三个字声音低下去」) carries into the Delivery
VOCAL_CLAUSE = re.compile(r"声|音|嗓|语气|语调|腔调|哽|气息|气声|咬字|一字一顿|笑出|叹气|喊|吼")
#: the compiler's English when a line has no vocal direction at all (owner 2026-12-03: every line carries a voice
#: cue; replaces "<emotion>, clear and natural, the voice unchanged", which H3 played flat)
VOICE_FALLBACK_EN = {
    "冷": "cold and clipped, low and level, each phrase bitten off short",
    "急": "fast and urgent, the pitch climbing, breath short between phrases",
    "怒": "angry, the volume rising hard, almost shouting by the end",
    "惧": "afraid, breathy and unsteady, the voice shrinking at the end",
    "怯": "timid and halting, soft, trailing off at the end",
    "疑": "doubtful, slow, the pitch rising at the end like a real question",
    "喜": "bright and quick, warm, the pitch lifting",
    "讥": "mocking, drawn out, a short scornful laugh in the voice",
    "慌": "flustered, fast and uneven, words tumbling over each other",
    "狠": "menacing, low and slow, every word pressed down hard",
    "哀": "sad, low and soft, the voice catching near the end",
    "羞": "shy, quiet and quick, dropping away at the end",
    "傲": "haughty, slow and level, the chin-up drawl of someone above it",
    "厌": "disgusted, flat and curt, tossed off at the end",
    "悔": "regretful, quiet and heavy, slowing down toward the end",
    "惊": "startled, sharp and high, the words jumping out",
    "怜": "tender, soft and slow, warm and low",
    "倦": "weary, slow and low, sighing out the words",
    "坚": "firm, steady and low, each word set down clearly",
    "戏": "teasing, light and sing-song, a smile in the voice",
}


def vocal_direction(cues: str, authored: dict | None, emotion: str = "") -> str:
    """The line's vocal direction in Chinese for the Delivery: the writer's own 声= (@演), plus the
    parenthetical's tokens except the face / body-only ones (皱眉, 回头) and a 裂 / 漏 clause about the voice.  "" when the
    writer gave none (the compiler's per-emotion English then stands in)."""
    authored = authored or {}
    parts: list[str] = []
    if authored.get("voice"):
        parts.append(str(authored["voice"]).strip("，,；;。 "))
    for token in re.split(r"[，,、；;]+", cues or ""):
        token = token.strip()
        if token and (VOCAL_TOKEN.search(token) or not BODY_TOKEN.search(token)) and token not in "，".join(parts):
            parts.append(token)
    if not authored.get("voice"):
        for key in ("crack", "leak"):
            clause = _ptl.strip_anchor(authored.get(key) or "")
            if clause and VOCAL_CLAUSE.search(clause):
                parts.append(clause)
                break
    # 「说到一次付清时尾音轻了一分」 points at the line's words (H3 then burns them as captions): keep the vocal change
    # only, placed by time (「随后尾音轻了一分」)
    parts = [_WORD_ANCHOR.sub("随后", p).strip("，,；; ") for p in parts]
    return "，".join(dict.fromkeys(p for p in parts if p))


_WORD_ANCHOR = re.compile(r"(?:说到|讲到|念到|提到|到)[「“\"'‘]?[^，,；;」”\"'’]{1,14}?[」”\"'’]?"
                          r"(?:[两三四五六七八九十]个字)?(?:时候?|的时候|那里|处)|"
                          r"(?:说到|讲到|念到|提到)[「“\"'‘]?[^，,；;」”\"'’]{1,14}?[」”\"'’]?[两三四五六七八九十]个字")


def rule_talk(text: str) -> tuple[str, list[str]]:
    """(text without the clauses that state an engine rule, the dropped clauses) -- E28 review: 「拇指离开桌面，不让
    药碗进入首帧」.  The engine enforces first-frame / framing / prop-visibility itself (director pass, keyframe
    builder); a script line describes acting and visible business only."""
    parts = re.split(r"(?<=[，,；;。！？!?])", str(text or ""))
    kept, dropped = [], []
    for part in parts:
        if part and RULE_TALK.search(part):
            dropped.append(part.strip("，,；;。 "))
        elif part:
            kept.append(part)
    out = "".join(kept).strip().rstrip("，,；;")
    if out and dropped and not re.search(r"[。！？!?]$", out):
        out += "。"
    return out, dropped


#: the writer's acting, rendered on H3 only from its English twin (field ``perf``; ``(none)`` = deliberately empty)
PERF_EN_NONE = "(none)"
#: one-time writer feedback (S1 sends the codes back once, like RUNTIME_ESTIMATE_SHORT; never a hard stop)
CRAFT_FEEDBACK_PREFIX = "SCRIPT_CRAFT_REVISE"
#: PROP_HOLDER_CONTINUITY_V1 (焚骨宴 E11 销账纸): the fix the writer gets for a cross-scene prop holder jump
PROP_HOLDER_FIX = ("这件道具上一场结束时在前一个人手里/身上，本场 @站位 却写在另一个人手里，中间没有交代。二选一："
                   "在上一场末或本场开头（@接 / @see / 第一镜动作）写出这次交接，谁把它交给谁、怎么拿到；"
                   "或者把本场 @站位 的 物= 改回上一场的持有人，后面的动作照这个持有人来写。")
PERF_UNAUTHORED_SHARE = 1 / 3
CRAFT_FIX = {
    "PERFORMANCE_UNAUTHORED": ("write an @演 block under every on-screen line: 要 (what the character wants from the "
                               "other right now) | 压 (what they hold back) | 漏 (the physical leak) | 裂 (where the "
                               "guard cracks, by meaning) | 做 (visible face / eyes / hands / breath) | 收 (the end "
                               "state) | 听 (the listener's visible reaction if in frame); add @arc per character per "
                               "scene (entry→exit)"),
    "SERIES_CARD_VOICE_MISSING": ("add voice (diction + rhythm) and verbal_habit (one habit only this character has) "
                                  "for these characters to SERIES_CARD.yaml once; change nothing else on the card"),
    "CONTINUITY": ("CONTINUITY_V1 (docs/knowledge/SCREENPLAY_FORMAT_V1.md, Continuity): per multi-person scene one "
                   "@站位 line (who sits / stands where, 物=每件关键道具@人.手 or @地方, 门=…); under every line or silent "
                   "shot @接 应=它回应上一句的什么 | 入=第一帧已在进行的动作 | 出=最后一帧仍在进行的动作（不写停住/定住）| "
                   "物=道具换手后的位置; the scene's key visual moment as @关键 看见=… | 谁=… | 反应=…; every later "
                   "scene opens with @过场 (the time / place passage); show every entrance in an action line; in each "
                   "exchange let the listener react in frame at least once ([X 反应：…] or 听=); "
                   "AUTHORED_SELF_CONTRADICTION@<shots>: in each named shot @接 出 and @演 收 are the same last frame -- "
                   "one hand position, one posture, the person either still in the room or gone (write the exit as 出 "
                   "or drop it from 收), and a speaker faces the person he talks to (no 背对 / 不回头 on a spoken line)"),
    "DEAD_GAP": ("English short-drama pacing (ReelShort EP01 breakdown): story beats (#攻击 #揭示 #转折 #爽点 #笑点 "
                 "#钩子) come every 9-30 s; the span named here runs longer with no beat.  Cut the repeated question "
                 "and answer, the re-stated information and the waiting in it; land a new beat inside it (a decision, "
                 "a prop that changes hands, someone who learns or refuses to believe something).  Do not pad, do not "
                 "add shots"),
    "RULE_TALK": ("action lines describe acting, intent and visible business only; the engine handles first frames, "
                  "framing and what is in or out of the picture -- delete phrases like 首帧 / 画面外 / 不让…进入 / 镜头"),
}


def compile_screenplay(parsed: dict[str, Any], cast_props: dict[str, Any], series_card: dict[str, Any] | None,
                       outline: dict[str, Any] | None, *, episode: str, translations: dict[str, Any] | None = None,
                       brief: dict[str, Any] | None = None, en_fallback: bool = False) -> dict[str, Any]:
    """{contract, narrative_md, directing_md, manifest, en_request, report}.  Pure.  ``en_fallback``: fill English
    twins the writer never answered with compiler English (marked fallback; ``report.en_fallback_used``)."""
    errors: list[str] = list(parsed.get("errors") or [])
    warnings: list[str] = []
    cast_props = cast_props if isinstance(cast_props, dict) else {}
    series_card = series_card if isinstance(series_card, dict) else {}
    outline = outline if isinstance(outline, dict) else {}
    brief = brief if isinstance(brief, dict) else {}
    episode = _clean(episode or cast_props.get("episode")).upper()
    # brief dialogue_language > a non-zh series language (runtime project.language, passed by S1 as
    # series_dialogue_language) > CAST_PROPS > zh.  A CAST_PROPS copied from the zh worked example must not turn an
    # English series Chinese (1205 BILI_V1, 2026-11-28); a zh series keeps the historical CAST_PROPS-first order.
    declared_language = _clean(cast_props.get("dialogue_language"))
    series_language = _clean(brief.get("series_dialogue_language"))
    if _clean(brief.get("dialogue_language")):
        language = _clean(brief.get("dialogue_language"))
    elif series_language and series_language.lower()[:2] != "zh":
        language = series_language
    else:
        language = declared_language or series_language or "zh"
    if declared_language and declared_language.lower()[:2] != language.lower()[:2]:
        warnings.append(f"DIALOGUE_LANGUAGE_OVERRIDDEN:{declared_language}->{language}")
    cast = Cast(list(cast_props.get("cast") or []))
    if not cast.rows:
        errors.append("CAST_PROPS_NO_CAST")
    tr = Translations(translations, fallback=en_fallback)
    locations = [r for r in cast_props.get("locations") or [] if isinstance(r, dict)]
    prop_rows: dict[str, dict[str, Any]] = {}
    for row in cast_props.get("props") or []:
        if isinstance(row, dict) and _clean(row.get("id")) and _clean(row.get("name")):
            prop_rows[_clean(row["id"])] = dict(row)

    def prop_by_name(name: str) -> str:
        for pid, row in prop_rows.items():
            if name in [_clean(row.get("name"))] + [_clean(a) for a in row.get("aliases") or []]:
                return pid
        return ""

    shots_out: list[dict[str, Any]] = []
    scene_states: list[dict[str, Any]] = []
    scene_plan: list[dict[str, Any]] = []
    block_scenes: list[dict[str, Any]] = []
    transitions: list[dict[str, Any]] = []
    dialogue_units: list[dict[str, Any]] = []
    ambient_by_scene: dict[str, Any] = {}
    beat_sheet: list[dict[str, Any]] = []
    first_shot: dict[str, str] = {}
    prop_uses: dict[str, list[str]] = {}
    narrative: list[str] = []
    directing: list[str] = []
    structure: list[dict[str, Any]] = []
    tag_roles = screenplay_lexicon().get("tag_beat_roles") or {}
    turn_shots: dict[str, tuple[str, str]] = {}
    silent_applied: list[str] = []
    silent_counts: list[dict[str, Any]] = []
    interaction_rows: list[dict[str, Any]] = []
    presence_rows: list[dict[str, Any]] = []  # PRESENCE_V1: mid-scene exits / transformations (report)
    objects_unregistered: list[dict[str, Any]] = []
    rule_talk_hits: list[str] = []
    perf_counts = {"authored": 0, "fallback": 0, "unauthored_shots": [], "spoken": 0, "voice_missing": [],
                   "vocal_texture": {}, "en_lines": 0, "stress_missing": []}

    # group every scene first: the runtime budget of the silent policy is episode-wide (opening scene first)
    def _resolve(label: str) -> str:
        return cast.resolve(label) or (cast.prefix(label) or ("", ""))[0] if _clean(label) else ""

    continuity_warnings: list[str] = []
    self_contradictions: list[str] = []  # AUTHORED_ONE_END_V1 shot ids (sent with the S1 CONTINUITY feedback)
    prop_owners: dict[str, str] = {}  # CAST_PROPS {prop name / alias: owner cid}: an interaction's actor
    for row in prop_rows.values():
        owner = _clean(row.get("owner"))
        owner = owner if owner in cast.rows else _resolve(owner) if owner else ""
        for name in [_clean(row.get("name"))] + [_clean(a) for a in row.get("aliases") or []]:
            if name and owner:
                prop_owners.setdefault(name, owner)
    grouped = [(scene["num"], _cont.ensure_key_moment(_shot_items(scene, cast, errors, language, prop_owners), scene,
                                                      _resolve,
                                                      continuity_warnings))
               for scene in parsed.get("scenes") or []]
    continuity_codes: list[str] = []
    continuity_stats: list[dict[str, Any]] = []
    prop_jumps: list[dict[str, str]] = []  # PROP_HOLDER_CONTINUITY_V1 (advisory, rides along with a revision)
    try:
        fold_target = float(brief.get("target_seconds") or outline.get("target_seconds")
                            or RUNTIME_DEFAULT_TARGET_SECONDS)
    except (TypeError, ValueError):
        fold_target = RUNTIME_DEFAULT_TARGET_SECONDS
    beat_split = split_action_beats(grouped, parsed.get("scenes") or [], cast, prop_owners,
                                    _ab.split_budget(brief, fold_target))
    prop_carry: dict[str, Any] = {}  # PROP_HANDOVER_V1: held props + drawn weapons across scenes
    budget = fold_budget(grouped, language, fold_target)
    for scene_index, scene in enumerate(parsed.get("scenes") or []):
        sid = _scene_id(episode, scene["num"])
        card = scene["card"]
        loc = _resolve_location(scene, locations)
        if not loc:
            errors.append(f"SCREENPLAY_LOCATION_UNDECLARED:{scene['num']}:{scene.get('location_name')}")
        loc_id = _clean(loc.get("id")) or f"LOC-{scene['num']}"
        loc_name = _clean(loc.get("name")) or scene.get("location_name") or loc_id
        set_pieces = [_clean(x) for x in loc.get("set_pieces") or [] if _clean(x)]
        # LOCATION_SPECIFICITY_V1 (1205 E18 2026-11-30): the place's concrete look ("Bryson's grey five-seat SUV,
        # interior") reaches every shot's space as words -- a bare id / name ("stationary passenger car") let the
        # image and video models alternate a car and a bus inside one scene
        loc_desc = _clean(loc.get("description"))
        loc_words_en = (_clean(loc.get("description_en")) or _clean(loc.get("name_en"))
                        or next((w for w in (loc_desc, loc_name) if w and not _has_cjk(w)), ""))
        ambience = _clean(loc.get("ambience")) or f"{loc_name}的环境声"
        if not _clean(loc.get("ambience")):
            warnings.append(f"LOCATION_AMBIENCE_FALLBACK:{loc_id}")
        time_of_day = scene.get("time") or _clean(loc.get("time"))
        light = scene.get("light") or _clean(loc.get("light"))
        weather = _clean(loc.get("weather")) or "晴"
        scene_type = _clean(card.get("type"))
        for pr in [it for it in scene["items"] if it["kind"] == "prop"]:
            pid = prop_by_name(pr["name"])
            owner = cast.resolve(pr["owner"]) if pr["owner"] else ""
            if not pid:
                pid = "PROP-" + hashlib.sha256(pr["name"].encode("utf-8")).hexdigest()[:8].upper()
                prop_rows[pid] = {"id": pid, "name": pr["name"], "owner": owner, "hand": pr["hand"],
                                  "description": pr["description"] or pr["name"], "declared_in": "screenplay"}
            else:
                prop_rows[pid].setdefault("owner", owner)
                if pr["hand"]:
                    prop_rows[pid]["hand"] = pr["hand"]
        shots = grouped[scene_index][1]
        warnings.extend(scene.get("warnings") or [])
        # E28 review: engine rules written into the script are dropped from the acting text and reported
        for sh in shots:
            for a in list(sh["actions"]):
                clean, dropped = rule_talk(a["text"])
                if dropped:
                    rule_talk_hits.append(f"{scene['num']}:{'/'.join(dropped)[:40]}")
                    a["rule_talk_dropped"] = dropped
                    a["text"] = clean
                    if not clean:
                        sh["actions"].remove(a)
            for v in sh.get("visual") or []:
                clean, dropped = rule_talk(v["text"])
                if dropped:
                    rule_talk_hits.append(f"{scene['num']}:{'/'.join(dropped)[:40]}")
                    v["text"] = clean
        arc_by_id: dict[str, dict[str, str]] = {}
        for name, row in (scene.get("arc") or {}).items():
            cid = cast.resolve(name) or (cast.prefix(name) or ("", ""))[0]
            if cid:
                arc_by_id[cid] = row
            else:
                warnings.append(f"ARC_WHO_UNKNOWN:{scene['num']}:{name}")
        policy = apply_silent_policy(shots, scene["num"], budget["allowed"], cast)
        silent_applied.extend(policy["applied"])
        warnings.extend(policy["warnings"])
        silent_counts.append({"scene": scene["num"], "before": policy["before"], "after": policy["after"]})
        # 脑补 (E27): what the viewer must SEE.  The scene's stakes / relations play in its first shot (the
        # establishing beat: whoever they name is put in frame); the environment and each character's business
        # ride on every shot of the scene; （画面） lines describe the shot that follows them.
        see = dict(scene.get("see") or {})
        for key in ("stakes", "relations", "environment", "senses"):
            if see.get(key):
                clean, dropped = rule_talk(see[key])
                if dropped:
                    rule_talk_hits.append(f"{scene['num']}:{'/'.join(dropped)[:40]}")
                    see[key] = clean
        stakes_zh = "；".join(_clean(see.get(k)) for k in ("stakes", "relations") if _clean(see.get(k)))
        env_zh = "；".join(_clean(see.get(k)) for k in ("environment", "senses") if _clean(see.get(k)))
        business_by_id: dict[str, str] = {}
        for name, text in (see.get("business") or {}).items():
            cid = cast.resolve(name) or (cast.prefix(name) or ("", ""))[0]
            if cid:
                business_by_id[cid] = _clean(text)
            else:
                warnings.append(f"SEE_WHO_UNKNOWN:{scene['num']}:{name}")
        if not (stakes_zh or env_zh or business_by_id):
            warnings.append(f"SEE_MISSING:{scene['num']}")
        if stakes_zh and shots:
            shots[0].setdefault("visual", []).insert(0, {"kind": "visual", "text": stakes_zh, "stakes": True})
        known_objects = " ".join([loc_name, loc_desc, " ".join(set_pieces), _clean(loc.get("description_en")),
                                  json.dumps(scene.get("see") or {}, ensure_ascii=False),
                                  json.dumps(scene.get("blocking") or {}, ensure_ascii=False)]
                                 + [" ".join([_clean(r.get("name"))] + [_clean(a) for a in r.get("aliases") or []]
                                             + [_clean(r.get("description"))]) for r in prop_rows.values()]
                                 + [label for label, _ in cast.labels])
        present: list[str] = []
        for sh in shots:
            for cid in ([sh.get("speaker")] if sh.get("speaker") and not _offscreen(sh.get("paren", "")) else []) + \
                    [c for a in sh["actions"] for c in cast.mentions(a["text"])] + \
                    [c for v in sh.get("visual") or [] for c in cast.mentions(v["text"])] + \
                    [r["who_id"] for r in sh["reactions"] + sh["lead_in"]] + \
                    [c for a in sh["actions"] for c in a.get("participants") or []]:
                if cid and cid not in present:
                    present.append(cid)
        # PRESENCE_V1 (Mac L01 E01 S02, 2026-12-08): a `姿=` exit / transformation / death ends a character's human
        # presence from the next shot on -- never framed, never a backfilled listener, never an interaction target
        def _action_exits(a: dict[str, Any]) -> bool:
            # the exit verb is the subject's own: nobody else is named before it (「凌瑶看着他往门外跑」 is not hers)
            text = _clean(a.get("text"))
            m = EXIT_ACTION.search(text)
            return bool(m) and not [c for c in cast.mentions(text[:m.start()]) if c != a.get("subject")]

        presence_by_shot = _cont.presence_timeline(shots, lambda label: cast.resolve(label) or
                                           (cast.prefix(label) or ("", ""))[0], _offscreen, _action_exits)
        presence_notes: list[str] = []
        for p_index, p_now in enumerate(presence_by_shot):
            for cid, row in p_now.items():
                if str(p_index) == str(int(row["since"]) + 1):
                    presence_notes.append(f"在场变化：{cast.name(cid)} 自 {sid}-{p_index + 1:02d} 起"
                                     f"{PRESENCE_ZH.get(row['state'], row['state'])}（姿={row['value']}）")
                    presence_rows.append({"shot_id": f"{sid}-{p_index + 1:02d}", "character_id": cid,
                                          "state": row["state"], "value": row["value"]})
        block_lines: list[dict[str, Any]] = []
        prev_completion = ""
        prev_speaker = ""
        # who a creature / group / subjectless line means (Mac line L01 E02 2026-12-09): the scene's staged people
        # and whoever a shot already showed -- never someone who has not entered yet or has left
        staged = scene_people(scene, cast)
        recency: dict[str, int] = {}
        prev_actor = ""
        prev_owner = ""  # whose body the previous shot's completion shows (PARTIAL_BODY_INSERT_V1)
        creature_labels = sorted(((lab, pid) for pid, row in prop_rows.items()
                                  if _clean(row.get("kind")).upper() in {"CREATURE", "ANIMAL"}
                                  or isinstance(row.get("creature_card"), dict)
                                  for lab in [_clean(row.get("name"))] + [_clean(a) for a in row.get("aliases") or []]
                                  if lab), key=lambda x: -len(x[0]))
        curve = _ptl.EmotionCurve()  # per character per scene: each line's exit state is that character's next entry
        scene_shot_ids: list[str] = []
        continuity_pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
        narrative.append(f"## {sid}｜{loc_id}｜{time_of_day or '—'}｜线A")
        narrative.append("")
        directing.append(f"## {sid} {loc_name} · {time_of_day} · {light}")
        directing.append(f"场景卡：目标={card.get('goal') or '—'}｜阻力={card.get('obstacle') or '—'}｜"
                         f"转折={card.get('turn') or '—'}｜类型={scene_type or '—'}"
                         + (f"｜代价={card['cost']}" if _clean(card.get("cost")) else "")
                         + (f"｜结果镜={card['result_shot']}" if _clean(card.get("result_shot")) else ""))
        for cid, row in arc_by_id.items():
            directing.append(f"情绪线：{cast.name(cid)} {row.get('entry') or '—'} → {row.get('exit') or '—'}")
        directing.extend(presence_notes)
        directing.append("")
        for index, sh in enumerate(shots, 1):
            shot_id = f"{sid}-{index:02d}"
            scene_shot_ids.append(shot_id)
            absent = _cont.gone_ids(presence_by_shot[index - 1])
            inert = _cont.inert_ids(presence_by_shot[index - 1])
            present_now = [c for c in present if c not in absent]
            if absent:  # the creature / object a character became is not the character (no interaction target)
                for a in sh["actions"]:
                    if a.get("participants"):
                        a["participants"] = [c for c in a["participants"] if c not in absent]
                if sh.get("interaction"):
                    sh["interaction"] = [c for c in sh["interaction"] if c not in absent]
            for noun in unregistered_objects([a["text"] for a in sh["actions"]] + [v["text"] for v in sh.get("visual")
                                                                                   or [] if not v.get("stakes")],
                                             known_objects):
                # rule a (owner 2026-12-04): register it (CAST_PROPS props / {道具 名 @人.手 描述}) or rewrite the mention;
                # until then the H3 prompt's no-new-objects rule keeps it out of the frame (advisory, no gate)
                objects_unregistered.append({"shot_id": shot_id, "object": noun})
                warnings.append(f"OBJECT_UNREGISTERED:{shot_id}:{noun}")
            speaking = sh["kind"] == "dialogue"
            speaker = sh.get("speaker") or ""
            for a in sh["actions"] if sh["kind"] != "dialogue" else []:
                # a silent action shot since their last line ends that line's carried exit pose (Mac line L01 VU-019:
                # the silent dragon pickup); a speaker's own lead-in business in a dialogue shot keeps the carry
                if not a.get("inline"):
                    for cid in [a.get("subject")] + list(a.get("participants") or []):
                        if cid:
                            curve.acted(cid)
            paren = sh.get("paren") or ""
            # a transformed speaker (the dragon still talks) is a voice, not his human face
            offscreen_speaker = speaking and (_offscreen(paren) or speaker in absent)
            action_texts = [_sentence(a["text"]) for a in sh["actions"]]
            own_actions = [a for a in sh["actions"] if a.get("subject") == speaker or a.get("inline")]
            subject = speaker if speaking and not offscreen_speaker else \
                (next((a.get("subject") for a in sh["actions"] if a.get("subject")), "") or speaker)
            if speaking and not offscreen_speaker and not own_actions:
                # the line's only action belongs to someone else (商余烬 laughs, 白桃 asks "你笑什么"): the frame's
                # action -- and the reaction WP3 measures -- is that character's, the speaker keeps the lips
                partner = next((a.get("subject") for a in sh["actions"] if a.get("subject") not in ("", speaker)), "")
                subject = partner or subject
            if subject in absent:
                subject = next((a.get("subject") for a in sh["actions"] if a.get("subject")
                                and a.get("subject") not in absent), "")
            action_blob = " ".join(_clean(a.get("text")) for a in sh["actions"])
            entered = [c for c in present_now if c not in inert and
                       (c in staged or c in recency or c in cast.mentions(action_blob))]
            group = group_members(action_blob, entered, recency) if not speaking else []
            if not group and not speaking and not cast.mentions(action_blob):
                # an engine-split beat that names nobody (「魔物仰头长啸，原地旋身甩尾」 of 「…三人被逼得连退」): the
                # group its written line names is in that frame too
                group = group_members(" ".join(_clean(a.get("paragraph")) for a in sh["actions"]), entered, recency)
            # a line whose first named being is a registered creature (「魔物仰头长啸…三人被逼得连退」): the creature
            # acts, the people it names / the group it hits are the frame's people
            creature_actor = next((pid for lab, pid in creature_labels if action_blob.startswith(lab)), "") \
                if action_blob and not speaking and not cast.prefix(action_blob) else ""
            if creature_actor and subject and action_blob.find(cast.name(subject)) < 0 and \
                    subject not in cast.mentions(action_blob):
                subject = ""
            if not subject:
                # the group the line names, else the previous shot's actor while still here, else the first
                # entered person (never the first @站位 row by default: a fled 白桃帝姬 framed four later shots)
                subject = group[0] if group else (
                    prev_actor if prev_actor and prev_actor in entered else (
                        entered[0] if entered else (present_now[0] if present_now else "")))
            addressee = _addressee(paren, cast) if speaking else ""
            # PRESENCE_V1: a line to a creature, an object, oneself or someone gone / inert has no human listener
            no_listener = speaking and (addressee in absent | inert
                                        or (not addressee and _addressed_to_nonperson(paren, sh.get("perf"), cast,
                                                                                        prop_rows)))
            if no_listener:
                addressee = ""
            if speaking and not addressee and not no_listener:
                # whoever the attached action puts opposite the speaker, else the last other speaker, else anyone
                unfit = absent | inert | {speaker}
                partners = [a.get("subject") for a in sh["actions"] if a.get("subject") and a.get("subject")
                            not in unfit] + \
                    [c for a in sh["actions"] for c in cast.mentions(a["text"]) if c not in unfit]
                others = [c for c in present_now if c not in unfit]
                # the people the writer's 听= note has react hear the line (Mac line L01 E02: 「听=君离尘怔了一下…」 --
                # the fallback "first present person" made the fled 白桃帝姬 the listener)
                perf = sh.get("perf") if isinstance(sh.get("perf"), dict) else {}
                hearers = [c for c in cast.mentions(_clean(perf.get("listener"))) if c not in unfit]
                addressee = (partners[0] if partners else hearers[0] if hearers else
                             prev_speaker if prev_speaker and prev_speaker not in unfit else (others[0] if others else ""))
            # who is visible: the speaker (unless OS), whoever the actions put on screen, the reaction owners, and
            # the addressee as an over-the-shoulder listener (11-23 rule: dialogue with the listener in frame)
            named: list[str] = []
            for a in [*sh["actions"], *(sh.get("visual") or [])]:
                for cid in cast.mentions(a["text"]):
                    if cid not in named and cid not in absent:
                        named.append(cid)
            for cid in group:  # 「三人被掀飞」: the three are in frame
                if cid not in named:
                    named.append(cid)
            reactors = [r["who_id"] for r in sh["reactions"] + sh["lead_in"] if r["who_id"] not in absent]
            # an interaction's actor + target are in frame (owner 2026-12-04, 焚骨宴 E01): its own shot leads with
            # them; a line that took it already frames them (speaker / addressee / named)
            participants = list(dict.fromkeys(c for a in sh["actions"] for c in a.get("participants") or []
                                              if c not in absent))
            visible: list[tuple[str, str]] = []
            if speaking and not offscreen_speaker:
                visible.append((speaker, "FRONT_FACE_VISIBLE"))
            if not speaking:
                visible.extend((cid, "FRONT_FACE_VISIBLE") for cid in participants
                               if cid not in [v[0] for v in visible])
            for cid in named + reactors:
                if cid and cid not in [v[0] for v in visible] and not (offscreen_speaker and cid == speaker
                                                                         and cid not in named):
                    visible.append((cid, "THREE_QUARTER_BUST" if speaking else "FRONT_FACE_VISIBLE"))
            if speaking and addressee and addressee not in [v[0] for v in visible] and len(present_now) >= 2:
                # an OS line plays on the listener's face; an on-screen line keeps the listener over the shoulder
                visible.append((addressee, "FRONT_FACE_VISIBLE" if offscreen_speaker else "BACK_AND_SHOULDERS_ONLY"))
            for cid in participants:
                if cid not in [v[0] for v in visible]:
                    visible.append((cid, "THREE_QUARTER_BUST"))
            pov = sh.get("key_moment") if isinstance(sh.get("key_moment"), dict) else {}
            pov = pov if pov.get("role") == "POV_INSERT" and not speaking else {}
            if pov and subject == pov.get("seer") and visible == [] and _SEER_REFLECTED.search(_clean(pov.get("seen"))):
                pov = {}  # the seer's own face in a mirror / water: the reflection is the seer (kept in frame)
            if pov and subject and subject not in [v[0] for v in visible]:
                # a point-of-view insert frames what the seer sees, never the seer: the frame's actor is whoever
                # the seen description shows acting (侯爷右手指尖仍压在牌上 -> the marquis), else nobody -- the
                # object is the subject (焚骨宴 E05 S03-13 2026-12-06: the observer 阿拾 became the actor of a frame
                # showing only the marquis's fingertips, and the keyframe builder refused the absent actor)
                subject = visible[0][0] if visible else ""
            seen_zh = _clean(pov.get("seen")) if pov else ""
            if pov and not visible and _INSERT_BODY_PART.search(seen_zh):
                # PARTIAL_BODY_INSERT_V1 (焚骨宴 E10-S02-06, 2026-12-11): what is seen names a hand / finger but no
                # person -- it is the hand of whoever last acted on screen (the previous completion's owner), else
                # the seer: that person is in frame as hands only, face out of frame, so the prompt never says
                # "no hands" over a fingertip
                owner = prev_owner if prev_owner in present_now else (pov.get("seer") or "")
                if owner and owner in cast.rows:
                    visible.append((owner, "HANDS_ONLY_FACE_OUT_OF_FRAME"))
                    subject = owner
            if not speaking and hand_insert_owner(sh, cast):
                subject = hand_insert_owner(sh, cast)
                visible = [(subject, "HANDS_ONLY_FACE_OUT_OF_FRAME")]
                participants, named = [], [subject]  # it acts on the thing; nobody else is in the frame to be acted on
                sh.pop("interaction", None)
                for a in sh["actions"]:
                    a.pop("participants", None)
            if not visible and subject:
                visible.append((subject, "FRONT_FACE_VISIBLE"))
            if speaking and not offscreen_speaker and sh.get("perf"):
                # AUTHORED_ONE_END_V1: one last frame (出 wins over a contradicting 收), a speaker faces the listener
                fixed, kinds = reconcile_authored(sh["perf"], _clean((sh.get("flow") or {}).get("out")),
                                                  listener_present=bool(addressee and addressee != speaker
                                                                        and addressee in present_now))
                if kinds:
                    sh["perf_authored"], sh["perf"] = dict(sh["perf"]), fixed
                    self_contradictions.append(shot_id)
                    warnings.append(f"AUTHORED_SELF_CONTRADICTION:{shot_id}:{'+'.join(kinds)}")
            authored = dict(sh.get("perf") or {}) if speaking and not offscreen_speaker else {}
            # the @演 listener note is a visible reaction: of the character it names when it names one who is in the
            # scene (Mac line L03 E01-S03-01: 「Alonzo 的手指在桌沿上收紧」 was bound to the addressee Luca and Alonzo
            # was not in frame -> H3_ACTION_NAMES_PERSON_NOT_IN_FRAME), else of the in-frame addressee (E28 review)
            note_named = [c for c in cast.mentions(authored.get("listener") or "")
                          if c != speaker and c not in absent and c not in inert]
            reactor = note_named[0] if note_named and note_named[0] in present_now else ""
            if authored.get("listener") and not sh["reactions"] and reactor:
                if reactor not in [v[0] for v in visible]:
                    visible.append((reactor, "THREE_QUARTER_BUST"))
                sh["reactions"] = [{"kind": "reaction", "who_id": reactor, "text": authored["listener"],
                                    "tags": [], "line_no": sh.get("line_no"), "from_perf": True}]
            elif authored.get("listener") and not sh["reactions"] and not note_named and addressee and \
                    addressee in [v[0] for v in visible]:
                sh["reactions"] = [{"kind": "reaction", "who_id": addressee, "text": authored["listener"],
                                    "tags": [], "line_no": sh.get("line_no"), "from_perf": True}]
            cast_rows = []
            for cid, face in visible:
                row = cast.rows.get(cid) or {}
                cast_rows.append({"character": cast.name(cid), "character_id": cid, "life_state": "alive",
                                  "face_visibility": face, "first_frame_visible": True,
                                  **({"wardrobe_garments": _wardrobe(row)} if _wardrobe(row) else {})})
            # props on this shot: declared on it, or named in its action text (owner + hand carried)
            shot_props: list[dict[str, Any]] = []
            for pr in sh["props"]:
                pid = prop_by_name(pr["name"])
                if pid and pid not in [p["prop_id"] for p in shot_props]:
                    shot_props.append(_prop_ref(prop_rows[pid], cast))
            blob = " ".join(action_texts + [r["text"] for r in sh["reactions"] + sh["lead_in"]])
            for pid in _cont.props_named_in(blob, prop_rows):  # longest name wins: 黑陶酒碗 is not 酒碗
                if pid not in [p["prop_id"] for p in shot_props]:
                    shot_props.append(_prop_ref(prop_rows[pid], cast))
            if no_listener:
                # PRESENCE_V1: the creature / object a line is said to is in the shot when the listener note or the
                # speaker's own business names it (凌瑶 lifts the dragon by the tail and scolds it)
                business = " ".join([_clean((sh.get("perf") or {}).get(k)) for k in ("listener", "visible", "end")]
                                    + action_texts)
                for pid, row in prop_rows.items():
                    names = [_clean(row.get("name"))] + [_clean(a) for a in row.get("aliases") or []]
                    if pid not in [p["prop_id"] for p in shot_props] and \
                            any(n and n in paren and n in business for n in names):
                        shot_props.append(_prop_ref(row, cast))
            for p in shot_props:
                if p.get("owner_id") in absent:  # its owner has left / become it: nobody is holding it
                    p.pop("owner_id", None)
                    p.pop("owner_name", None)
                prop_uses.setdefault(p["prop_id"], []).append(shot_id)
            line = sh.get("line") or ""
            tags = list(sh.get("tags") or [])
            dialogue = f"{cast.name(speaker)}：{line}" if speaking else ""
            explicit = _explicit_emotion(paren)
            own_text = "".join(a["text"] for a in own_actions)
            emotion, emotion_basis = derive_emotion(paren + ("；" + own_text if own_text else ""), line, scene_type,
                                                    explicit)
            cues = _delivery_cues(re.sub(r"(?:情绪|emotion)\s*[=＝:：]\s*\S", "", paren))
            sources: dict[str, str] = {}
            listener_name = cast.name(addressee) if addressee else ""
            # primary action / states
            if action_texts:
                primary = "".join(action_texts)
                sources["primary_action"] = AUTHORED
            elif speaking:
                primary = f"{cast.name(speaker)}对{listener_name or '众人'}说出「{line}」"
                sources["primary_action"] = FALLBACK
            else:
                primary = ""
            reaction_zh = "；".join(f"{cast.name(r['who_id'])}：{r['text']}" for r in sh["reactions"])
            lead_zh = "；".join(f"{cast.name(r['who_id'])}：{r['text']}" for r in sh["lead_in"])
            if not prev_completion:
                opening = next((a for a in scene["items"] if a["kind"] == "action"), None)
                entry = _sentence(opening["text"]) if opening and index == 1 and action_texts else ""
                entry = entry or f"{loc_name}里，{'、'.join(cast.name(c) for c, _ in visible) or '众人'}已在场"
                sources["entry_state"] = AUTHORED if (opening and index == 1 and action_texts) else FALLBACK
                entry = "开场：" + entry if sources["entry_state"] == AUTHORED else entry
            elif not visible:
                # INSERT_NO_CARRIED_BODY_V1 (焚骨宴 E10-S02-06, 2026-12-11): a frame with nobody in it starts on the
                # thing it shows, never on the previous beat's people (「承上一拍：阿拾说完…」 / a finger on the mark
                # in an object insert whose prompt says no person, no hands)
                seen = _clean(pov.get("seen")) if pov else ""
                entry = f"{loc_name}里，{seen}" if seen else f"{loc_name}里，画面内没有人"
                sources["entry_state"] = FALLBACK
            else:
                # the head names this shot's own people (the keyframe binds them), then carries the last beat
                entry = (f"{'、'.join(cast.name(c) for c, _ in visible) or loc_name}在{loc_name}；"
                         f"承上一拍：{prev_completion}")
                sources["entry_state"] = "carried"
            if own_actions or (action_texts and not speaking):
                last_action = (own_actions or sh["actions"])[-1]
                completion = _sentence(last_action["text"])
                completion_owner = last_action.get("subject") or (speaker if own_actions else subject)
                sources["completion_state"] = AUTHORED
            elif sh["reactions"]:
                # a reaction text (an @演 听= note above all) usually already opens with its owner's name:
                # prefixing it again wrote 「阿拾阿拾背对着门…」 (焚骨宴 E01 S04-01, 2026-12-04)
                last_reaction = sh["reactions"][-1]
                completion = _sentence(_owner_led(cast, last_reaction["who_id"], last_reaction["text"]))
                completion_owner = last_reaction["who_id"]
                sources["completion_state"] = AUTHORED
            else:
                said = line if len(line) <= 16 else line[:15] + "…"
                completion = f"{cast.name(speaker)}说完「{said}」，{listener_name or '对方'}还没有接话"
                completion_owner = speaker
                sources["completion_state"] = FALLBACK
            # the completion sentence belongs to whoever it opens with, never to the shot's subject by default
            completion_owner = _state_owner(cast, completion, completion_owner)
            if sources["entry_state"] == AUTHORED and _entry_leaks(entry, completion, primary):
                # The scene's opening action is this shot's own action: quoting it as the frozen entry would
                # leak the completion / primary action into the S5 keyframe (COMPLETION_STATE_LEAK).  The
                # entry is then the static "people already in place" frame; the action stays the completion.
                entry = f"{loc_name}里，{'、'.join(cast.name(c) for c, _ in visible) or '众人'}已在场"
                sources["entry_state"] = FALLBACK
            if _clean(entry) == _clean(completion):
                completion = completion + "（本拍结束）"
            prev_completion = completion.rstrip("。")
            prev_owner = completion_owner if completion_owner in cast.rows else ""
            for cid, _face in visible:
                recency[cid] = index
            prev_actor = subject if subject and not speaking else prev_actor
            body_action = "".join(_sentence(a["text"]) for a in own_actions) or (cues and f"{cast.name(speaker)}{cues}")
            sources["body_action"] = AUTHORED if body_action else FALLBACK
            if not body_action and speaking:
                body_action = f"{cast.name(speaker)}说「{line[:10]}」时身体前倾半步、视线压住{listener_name or '对方'}"
            # a texture tag at the head of 声= (「哭腔：越说越碎」, lab 2026-12-04) maps to a fixed English sentence below;
            # only the free description after it is translated
            texture_tag, voice_rest = _vt.split_tag(authored.get("voice")) if authored.get("voice") else ("", "")
            voice_note = vocal_direction(cues, {**authored, "voice": voice_rest} if texture_tag else authored, emotion)
            written = "，".join(x for x in (str(authored.get("voice") or "").strip("，,；; "), cues) if x)
            delivery = written or f"按「{emotion}」说出这一句"  # the data keeps the full note (stress words too)
            sources["delivery"] = AUTHORED if written else FALLBACK
            if speaking:
                perf_counts["spoken"] += 1
                if not voice_note and not texture_tag:
                    perf_counts["voice_missing"].append(shot_id)
            # English twins (Codex translates the request rows in the same run)
            own_text = "".join(_sentence(a["text"]) for a in own_actions)
            business_en = tr.get("action", own_text, shot_id, _en_action_fallback(cast, own_text)) \
                if own_actions else ""
            action_en = tr.get("action", "".join(action_texts), shot_id,
                               _en_action_fallback(cast, "".join(action_texts))) if action_texts else ""
            # the H3 Delivery is the voice only: the stress note's words are dropped before translation (lab A/B
            # 2026-11-26: a Delivery naming / paraphrasing the stressed words made H3 burn the line as subtitles)
            voice_cues = _ptl.voice_only(voice_note, line) if voice_note else ""
            delivery_en = tr.get("delivery", voice_cues, shot_id,
                                 EMOTION_EN.get(emotion, "steady") + ", clear and natural") \
                if speaking and voice_cues else ""
            # WP4 EN twins: an authored zh field is translated (request rows); a compiler fallback gets the
            # compiler's own English (marked fallback, never sent to the translator)
            if speaking and not action_texts:
                action_en = (f"{_en_name(cast, speaker)} says the line to {_en_name(cast, addressee)}"
                             if addressee else f"{_en_name(cast, speaker)} says the line")
                sources["business_en"] = FALLBACK
            if speaking and not voice_cues:
                delivery_en = VOICE_FALLBACK_EN.get(emotion, VOICE_FALLBACK_EN["冷"])
                sources["delivery_en"] = FALLBACK
            reaction_en = tr.get("reaction", reaction_zh, shot_id, _en_reaction_fallback(cast, sh["reactions"])) \
                if reaction_zh else ""
            lead_en = tr.get("reaction", lead_zh, shot_id, _en_reaction_fallback(cast, sh["lead_in"])) \
                if lead_zh else ""
            for field in tr.fallback_fields(shot_id):
                sources[{"action": "business_en", "delivery": "delivery_en", "reaction": "reaction_en"}
                        .get(field, field + "_en")] = FALLBACK
            beat_role = "LINE" if speaking else "ACTION"
            for tag in tags:
                head, _, sub = tag.partition(":")
                role = tag_roles.get(head)
                if role and role != "REPORT":
                    beat_role = role
                if head in ("转折", "爽点", "揭示", "攻击", "笑点") and (sub or head in ("转折", "爽点", "揭示")):
                    kind = sub.upper() if sub else {"转折": "REVERSAL", "爽点": "POWER_SHIFT",
                                                    "揭示": "IDENTITY_REVEAL"}[head]
                    beat_sheet.append({"shot_id": shot_id, "type": kind,
                                       "setup_shot_id": scene_shot_ids[-2] if len(scene_shot_ids) > 1 else shot_id})
            is_turn = "转折" in [t.partition(":")[0] for t in tags] or \
                (card.get("turn_line") and str(card.get("turn_line")) in line)
            n_visible = len([v for v in visible if v[1] != "BACK_AND_SHOULDERS_ONLY"])
            entrance = _has_any(" ".join(action_texts), screenplay_lexicon().get("entrance_words_zh") or [])
            if not speaking or entrance:
                scale = "WIDE" if (entrance or len(visible) >= 3) else "MEDIUM"
            elif is_turn:
                scale = "CLOSE_UP"
            elif index == 1 or n_visible >= 2:
                scale = "MEDIUM"
            else:
                scale = "MEDIUM_CLOSE_UP"
            push = bool(is_turn)
            motion = {"motion_family": "DOLLY", "motion_direction": "PUSH_IN"} if push else \
                {"motion_family": "LOCKED", "motion_direction": "NONE"}
            names_visible = "、".join(cast.name(c) for c, f in visible if f != "BACK_AND_SHOULDERS_ONLY")
            ots = [cast.name(c) for c, f in visible if f == "BACK_AND_SHOULDERS_ONLY"]
            piece = set_pieces[(index - 1) % len(set_pieces)] if set_pieces else loc_name
            framing = (f"{names_visible or cast.name(subject)}在{loc_name}{piece}旁"
                       + (f"，{'、'.join(ots)}的后脑与肩在前景虚化" if ots else "")
                       + (f"，{light}" if light else ""))
            if speaking and not offscreen_speaker:
                framing += f"；{cast.name(speaker)}视线略偏离镜头，朝{listener_name or '对方'}一侧"
            camera_text = (f"{scale}，" + ("缓推约一成，「动机：本场转折」" if push else "固定机位")
                           + (f"，过肩{'、'.join(ots)}" if ots else ""))
            cps = 4.0
            if speaking:
                seconds = _dialogue_seconds(dialogue, language)
                target = max(_sec_half(seconds), 4.0)
            else:
                target = INTERACTION_SHOT_SECONDS if sh.get("interaction") else SILENT_SECONDS
                if sh.get("action_beat"):  # ACTION_BEATS_V1: a fight beat plays its moves (>= the 3 s action shot)
                    target = max(INTERACTION_SHOT_SECONDS, float(sh["action_beat"].get("seconds") or 0))
            dims = _dims(action_texts, speaking)
            # each visible entity gets only a state that is its own: the completion goes to the entity it names
            # (a listener's 听= reaction was attached to the speaker as 「CHAR-LIUMAMA=阿拾…」, 焚骨宴 E01 S04-01)
            entity_states = {cid: (completion if cid == completion_owner else f"{cast.name(cid)}在{piece}旁")
                             for cid, _ in visible}
            presence = {cid: "VISIBLE_AND_IDENTITY_LOCKED" for cid, _ in visible}
            if offscreen_speaker:
                presence[speaker] = "OFFSCREEN_VOICE_ONLY"
            role = {
                "status": "PASS",
                "primary_actor": cast.name(subject) if subject else "",
                "primary_actor_id": subject,
                "primary_actor_kind": "CHARACTER",
                "dialogue_speaker": cast.name(speaker) if speaking else "",
                "dialogue_speaker_id": speaker if speaking else "",
                "dialogue_listener": listener_name if speaking else "",
                "dialogue_listener_id": addressee if speaking else "",
                "lip_owner_id": speaker if speaking and not offscreen_speaker else "",
                "entity_states": entity_states,
                "entity_presence": presence,
            }
            if offscreen_speaker:
                # an OS line: the frame belongs to whoever is on screen
                role["primary_actor"] = cast.name(subject) if subject != speaker else (
                    cast.name(visible[0][0]) if visible else "")
                role["primary_actor_id"] = subject if subject != speaker else (visible[0][0] if visible else "")
            if pov and not subject:
                # an object-only insert: the prop it shows is the frame's subject, no character acts in it
                pov_prop = (prop_by_name(_clean(pov.get("prop"))) if _clean(pov.get("prop")) else "") or (
                    shot_props[0]["prop_id"] if shot_props else "")
                role.update({"primary_actor": _clean((prop_rows.get(pov_prop) or {}).get("name")) if pov_prop
                             else "环境本身（无人物空镜）",
                             "primary_actor_kind": "PROP" if pov_prop else "ENVIRONMENT",
                             **({"primary_actor_entity_id": pov_prop} if pov_prop else {})})
            actor = role["primary_actor_id"]
            touch_partner = ""
            if _contact(" ".join(action_texts)):
                # a group the line names only by count (「落在三个徒弟与魔物之间」) is where it happens, not who is hit
                others_named = [c for c in _touch_named(action_texts, named, cast) if c != actor and c not in group]
                touch_partner = others_named[0] if others_named else ""
            if sh.get("interaction") and len(sh["interaction"]) > 1 and actor == sh["interaction"][0]:
                touch_partner = sh["interaction"][1]  # the action lands on the target the shot frames
            # CREATURE_ROLE_V1 (Mac line L01 E02 2026-12-09): a registered creature is a real counterpart -- the actor
            # of its own move (tail sweep, roar; the role's PROP actor, like an object insert) or the target of a
            # move on it (the sword on its leg, the array under its feet); every shot used to target its own actor
            creature_name = lambda pid: _clean((prop_rows.get(pid) or {}).get("name")) or pid  # noqa: E731
            initiator = actor
            if creature_actor and not speaking:
                receiver = next((c for c in named + group if c and c in [v[0] for v in visible]), "")
                role.update({"primary_actor": creature_name(creature_actor), "primary_actor_id": "",
                             "primary_actor_kind": "PROP", "primary_actor_entity_id": creature_actor})
                actor, initiator, touch_partner = "", creature_actor, receiver
            elif not speaking and not touch_partner and actor:
                touch_partner = next((pid for lab, pid in creature_labels if lab in action_blob), "")

            def _label(eid: str) -> str:
                return creature_name(eid) if eid in prop_rows else cast.name(eid)

            action: dict[str, Any] = {
                "subject_id": actor,
                "initiator_entity_id": initiator,
                "target_entity_id": touch_partner or initiator,
                "interaction_mode": "CONTACT" if touch_partner else "NONE",
                "action_kind": "NON_COMBAT",
                "primary_action": primary,
                # ACTION_AFTER_LINE_V1 (焚骨宴 E12-S02-04, 2026-12-14): every action of this line was written AFTER it
                # (「陈七把洗衣篮横着推上板车」 under his 「我推车」); the renderer plays it after the line, never before
                **({"after_line": True} if speaking and sh["actions"]
                   and all(a.get("after_line") for a in sh["actions"]) else {}),
                "start_state": entry,
                "completion_state": completion,
                "physical_causality": (f"{_label(initiator)}的动作直接作用于{_label(touch_partner)}，对方随之反应"
                                       if touch_partner else f"由{cast.name(actor) if actor else '在场者'}的这一句/这一动作引出"),
                "state_delta_dimensions": dims,
                "state_delta_evidence": {d: {"entry": entry, "exit": completion} for d in dims},
                "source": AUTHORED if sources.get("primary_action") == AUTHORED else FALLBACK,
                "field_sources": sources,
            }
            if sh.get("action_beat"):
                action["action_beat"] = dict(sh["action_beat"])
            if participants:
                # the shot frames the interaction's actor + target (director_pass keeps both in the frame)
                action["interaction"] = {"actor_id": participants[0],
                                             **({"target_id": participants[1]} if len(participants) > 1 else {}),
                                             "own_shot": bool(sh.get("interaction")) and not speaking}
                interaction_rows.append({"shot_id": shot_id, "participants": participants,
                                      "own_shot": action["interaction"]["own_shot"]})
            timeline = None
            authored_en: dict[str, str] = {}
            if authored:
                for key in ("want", "hide", "leak", "crack", "visible", "end"):
                    zh = _ptl.strip_anchor(authored[key]) if key == "crack" and authored.get(key) else \
                        authored.get(key, "")
                    value = tr.get("perf", zh, shot_id, PERF_EN_NONE) if zh else ""
                    if value and value != PERF_EN_NONE:
                        authored_en[key] = value
            arc = arc_by_id.get(speaker) or {}
            arc_en = {k: v for k, v in ((k, tr.get("arc", arc[k], shot_id, PERF_EN_NONE)) for k in ("entry", "exit")
                                        if arc.get(k)) if v and v != PERF_EN_NONE}
            if speaking and not offscreen_speaker and authored:
                timeline = _ptl.build_authored(
                    who=speaker, authored=authored, authored_en=authored_en, line=line, paren=paren,
                    emotion=emotion, emotion_en=EMOTION_EN.get(emotion, ""), listener_name=listener_name,
                    arc=arc, arc_en=arc_en, curve=curve, lead_in=bool(sh["lead_in"]))
                perf_counts["authored"] += 1
            elif speaking and not offscreen_speaker:
                others = [c for c in present if c != speaker]
                timeline = _ptl.build(
                    who=speaker, emotion=emotion, emotion_en=EMOTION_EN.get(emotion, ""), line=line, paren=paren,
                    listener_name=listener_name,
                    names=[n for c in others for n in (cast.name(c), cast.short(c))],
                    hardest=bool(is_turn), curve=curve, lead_in=bool(sh["lead_in"]))
                perf_counts["fallback"] += 1
                perf_counts["unauthored_shots"].append(shot_id)
            texture: dict[str, Any] = {}
            if speaking and texture_tag:
                gender = _clean((cast.rows.get(speaker) or {}).get("gender"))
                before = delivery_en
                if sources.get("delivery_en") == FALLBACK:  # a bare tag: the fixed sentence is the whole Delivery
                    before = ""
                    sources["delivery_en"] = "vocal_texture"
                delivery_en = _vt.delivery_en(texture_tag, before, gender)
                own_zh = [own_text, authored.get("visible"), authored.get("leak"), authored.get("end"), paren]
                texture = _vt.record(texture_tag, gender=gender, delivery_before=before, delivery_after=delivery_en,
                                     action=_vt.action_needed(texture_tag, *own_zh, business_en,
                                                              *authored_en.values()))
                perf_counts["vocal_texture"].setdefault(texture_tag, []).append(shot_id)
            stress: dict[str, Any] = {}
            if speaking and _clean(authored.get("stress")):
                # 重= (2026-12-07): the one word the line lands on; on an English line it also reaches the Delivery
                word, _at = _ptl.marked_stress(authored["stress"], line)
                if word:
                    stress = {"word": word, "source": "writer_mark"}
                    if _english(language) and STRESS_IN_DELIVERY_EN:
                        delivery_en = stress_delivery_en(delivery_en, word)
                        stress["in_delivery_en"] = True
                else:
                    warnings.append(f"STRESS_WORD_NOT_IN_LINE:{shot_id}")
            if speaking and _english(language) and not offscreen_speaker:
                perf_counts["en_lines"] += 1
                if not stress:
                    perf_counts["stress_missing"].append(shot_id)
            if speaking:
                action["performance"] = {"emotion": emotion, "emotion_basis": emotion_basis,
                                         "source": "writer" if authored else "lexicon_fallback",
                                         "body_action": body_action, "delivery": delivery,
                                         **({"delivery_en": delivery_en} if delivery_en else {}),
                                         **({"business_en": business_en} if business_en else {}),
                                         **({"authored": authored} if authored else {}),
                                         **({"authored_en": authored_en} if authored_en else {}),
                                         **({"arc": arc} if arc and authored else {}),
                                         **({"arc_en": arc_en} if arc_en and authored else {}),
                                         **({"timeline": timeline} if timeline else {}),
                                         **({"vocal_texture": texture} if texture else {}),
                                         **({"stress": stress} if stress else {})}
            if reaction_zh:
                action["listener_reaction"] = reaction_zh
                reactors_here = list(dict.fromkeys(r["who_id"] for r in sh["reactions"]))
                if reaction_en and len(reactors_here) == 1 and \
                        len([v for v in visible if v[1] != "BACK_AND_SHOULDERS_ONLY"]) > 2:
                    # one reacting listener among several people: the reaction is theirs only (E28 review -- a plain
                    # string is applied to every listener in frame)
                    reaction_en = {reactors_here[0]: reaction_en}
                if reaction_en:
                    action["listener_reaction_en"] = reaction_en
            if lead_zh:
                action["lead_in_reaction"] = lead_zh
                if lead_en:
                    action["lead_in_reaction_en"] = lead_en
            if action_en:
                action["action_en"] = action_en
                action["business_en"] = action_en  # WP4: primary_action's English twin
            for key, rows in (("listener_reaction_by", sh["reactions"]), ("lead_in_reaction_by", sh["lead_in"])):
                if rows:
                    action[key] = list(dict.fromkeys(r["who_id"] for r in rows))
            if touch_partner:
                action["contact_point"] = next((a["text"] for a in sh["actions"] if _contact(a["text"])), "")
            if sh.get("folded"):
                # a silent procedure step folded into this line (E27 silent policy): it plays while the line is
                # spoken -- S7 cuts a dialogue unit to the words, so nothing may wait for before / after the line
                action["folded_silent"] = [dict(row) for row in sh["folded"]]
            # one source of truth per shot (E28 review): a character's own action line (or the speaker's @演 做) is
            # what they do in THIS shot; the scene-wide @see business is used only for the others
            acting = {a.get("subject") for a in sh["actions"] if a.get("subject")} | \
                ({speaker} if authored.get("visible") else set())
            business_here = {cid: text for cid, text in business_by_id.items() if cid not in acting}
            visual = _visual_block(sh, shot_id, visible, env_zh, business_here, tr)
            superseded = sorted(cid for cid in business_by_id if cid in acting and cid in [v[0] for v in visible])
            if superseded:
                visual["business_superseded"] = superseded
            tag_heads = [t.partition(":")[0] for t in tags]
            wp6: dict[str, Any] = {}
            if "招牌" in tag_heads:
                wp6["signature_business"] = actor or speaker
            if "双关" in tag_heads:
                wp6["double_meaning"] = True
            for tag in tags:
                head, _, rest = tag.partition(":")
                if head == "先物":  # #先物:PROP:战神令:TILT_UP -- object-first entrance (WP6 / WP3 director pass)
                    bits = rest.split(":")
                    wp6["object_first"] = {"subject": (bits[0] or "PROP").upper(),
                                           **({"of": bits[1]} if len(bits) > 1 and bits[1] else {}),
                                           "then": (bits[2] if len(bits) > 2 and bits[2] else "TILT_UP").upper()}
            if push:
                turn_shots.setdefault(sid, (shot_id, actor or speaker))
            spec: dict[str, Any] = {
                "space": {"location": loc_id, "subspace": piece,
                          **({"location_name": loc_desc or loc_name} if (loc_desc or loc_name) != loc_id else {}),
                          **({"location_en": loc_words_en} if loc_words_en else {})},
                "scene_state": {"time": time_of_day, "weather": weather, "light": light},
                "cast": cast_rows,
                "dialogue": dialogue,
                "dialogue_delivery": {"chinese_characters_per_second": cps},
                "action": action,
                "camera_plan": {"shot_scale": scale, "scale_source": "screenplay_compile", "camera_height": "EYE_LEVEL",
                                "camera_side": "AXIS_A", **motion,
                                "lens_intent": f"{'过肩' if ots else '单人'}{'推近' if push else '固定'}：{(card.get('turn') if push else card.get('goal')) or line[:10] or primary[:10]}",
                                "axis_relation": "SAME_SIDE",
                                "start_framing": framing,
                                "end_framing": framing + ("（推近后略紧）" if push else ""),
                                "motivation": ("动机：本场转折——" + (card.get("turn") or line[:12])) if push else
                                              f"固定看清{cast.name(actor) if actor else loc_name}这一拍"},
                "role_semantic_disambiguation": role,
                "props": shot_props,
                "sound": {"ambience": ambience, "sfx": [], "music": "SELECTIVE_BGM"},
                "beat_role": beat_role,
                **({"visual": visual} if visual else {}),
                "internal_transition_authoring": {"transition_mode": "CONTINUOUS_ACTION",
                                                  "reason": f"{scene['num']}第{index}拍接上一拍"},
                **({"offscreen_character_ids": [speaker]} if offscreen_speaker else {}),
                **wp6,
                # STEADY_TAKE_V1 (#同镜): the picture above goes on.  A close-up of a thing, or the shot after one, is a cut.
                **({_cont._take.FIELD: True} if sh.get("same_take") and beat_role != "INSERT" and len(scene_shot_ids) > 1
                   and (shots_out[-1]["prompt_spec"].get("beat_role") != "INSERT") else {}),
            }
            shot = {
                "shot_id": shot_id, "scene_id": sid, "location_id": loc_id, "target_seconds": target,
                "shot_size": scale, "camera": camera_text, "subspace_id": piece,
                "frame_content": primary or framing, "blocking": primary or framing,
                "entry_state": entry, "completion_state": completion,
                "first_frame_motion_state": entry,
                "state_delta_dimensions": dims,
                "state_delta_evidence": {d: {"entry": entry, "exit": completion} for d in dims},
                "dialogue_delivery": {"chinese_characters_per_second": cps},
                **({"dialogue": dialogue} if dialogue else {}),
                "prompt_spec": spec,
                "internal_transition_authoring": dict(spec["internal_transition_authoring"]),
                "incoming_transition_mode": "CONTINUOUS_ACTION",
                "axis": _clean(loc.get("axis")) or f"{loc_name}：{'—'.join(set_pieces[:2]) or loc_name}一线",
                "screenplay_ref": {"line_no": sh.get("line_no"), "kind": sh["kind"]},
            }
            shots_out.append(shot)
            continuity_pairs.append((sh, shot))
            for cid, _ in visible:
                first_shot.setdefault(cid, shot_id)
            if speaking:
                dialogue_units.append({"shot_id": shot_id, "speaker_id": speaker, "listener_id": addressee or None,
                                       "text": line, "emotion": emotion, "language": "zh-CN" if language == "zh"
                                       else language,
                                       **({"offscreen": True} if offscreen_speaker else {})})
                if dialogue_units[-1]["listener_id"] is None:
                    dialogue_units[-1].pop("listener_id")
                prev_speaker = speaker
            if len(scene_shot_ids) > 1:
                transitions.append({"from_shot_id": scene_shot_ids[-2], "to_shot_id": shot_id,
                                    "transition_mode": "CONTINUOUS_ACTION",
                                    "reason": f"{scene['num']}第{index - 1}拍到第{index}拍：同场连续"})
            # the screenplay block row (what the anti-template checks read)
            for a in sh["actions"]:
                block_lines.append({"kind": "action", "text": a["text"], "subject": a.get("subject") or "",
                                    "named": cast.mentions(a["text"]), "shot_id": shot_id})
            for r in sh["lead_in"]:
                block_lines.append({"kind": "reaction", "who": r["who_id"], "text": r["text"], "shot_id": shot_id,
                                    "placement": "lead_in"})
            if speaking:
                block_lines.append({"kind": "dialogue", "speaker": speaker, "listener": addressee, "text": line,
                                    "paren": paren, "emotion": emotion, "shot_id": shot_id,
                                    **({"perf": dict(sh.get("perf") or {})} if sh.get("perf") else {}),
                                    **({"line_kind": "report"} if "交代" in tags or "交代" in paren else {}),
                                    **({"offscreen": True} if offscreen_speaker else {})})
            for r in sh["reactions"]:
                block_lines.append({"kind": "reaction", "who": r["who_id"], "text": r["text"], "shot_id": shot_id,
                                    "placement": "after"})
            # narrative / directing prose
            for a in sh["actions"]:
                narrative.append(_sentence(a["text"]))
            for r in sh["lead_in"]:
                narrative.append(f"（{cast.name(r['who_id'])}：{r['text']}）")
            if speaking:
                narrative.append(dialogue)
            for r in sh["reactions"]:
                narrative.append(f"（{cast.name(r['who_id'])}：{r['text']}）")
            directing.append(f"### {shot_id}｜{target:g}秒｜{scale}｜{'缓推' if push else '固定'}")
            directing.append(f"画内：{'、'.join(cast.name(c) + ('（过肩）' if f == 'BACK_AND_SHOULDERS_ONLY' else '') for c, f in visible)}")
            if primary:
                directing.append(f"动作：{primary}")
            if lead_zh:
                directing.append(f"先反应：{lead_zh}")
            if dialogue:
                directing.append(f"对白：{dialogue}（{emotion}；{delivery}）")
                if authored:
                    labels_zh = {"want": "要", "hide": "压", "leak": "漏", "crack": "裂", "visible": "做", "end": "收",
                                 "listener": "听", "voice": "声"}
                    directing.append("表演（写手）：" + "｜".join(f"{labels_zh[k]}={authored[k]}" for k in
                                                              labels_zh if authored.get(k)))
                if timeline:
                    directing.append(f"表演分拍：{'' if authored else '（词表兜底）'}{_ptl.zh_summary(timeline)}")
            if reaction_zh:
                directing.append(f"反应：{reaction_zh}")
            if sh.get("folded"):
                directing.append("并入的无声动作（边说边做）：" + "".join(r["text"] for r in sh["folded"]))
            for key, head in (("stakes", "看得见的处境"), ("detail", "画面"), ("environment", "环境")):
                if visual.get(key):
                    directing.append(f"{head}：{visual[key]}")
            for cid, text in (visual.get("business") or {}).items():
                directing.append(f"{cast.name(cid)}的小动作：{text}")
            if shot_props:
                directing.append("道具：" + "、".join(f"{p['prop']}@{p.get('owner_name') or '—'}.{p.get('hand') or '—'}"
                                                   for p in shot_props))
            directing.append("")
        narrative.append("")
        # CONTINUITY_V1: blocking state, cut-on-action entry / exit, props, entrances, master, bridge
        cont_ctx = _cont.Ctx(
            resolve=_resolve, name=cast.name, en_name=lambda cid: _en_name(cast, cid),
            translate=lambda field, zh, where: tr.get(field, zh, where, ""), prop_rows=prop_rows, carry=prop_carry)
        cont_ctx.alias_of = lambda cid: [label for label, owner in cast.labels if owner == cid]  # CARRIED_BODY_MARKS_V1
        cont = _cont.apply_scene(scene, continuity_pairs, cont_ctx, scene_index=scene_index)
        continuity_warnings.extend(cont["warnings"])
        continuity_codes.extend(c for c in cont["codes"] if c not in continuity_codes)
        continuity_stats.append({"scene": scene["num"], **cont["stats"]})
        prop_jumps.extend(cont.get("prop_jumps") or [])
        if cont["stats"].get("authored"):
            directing.append(f"### {sid} 连贯（CONTINUITY_V1）")
            for _sh, shot in continuity_pairs:
                block = (shot.get("prompt_spec") or {}).get("continuity") or {}
                bits = [f"入={block['entry']}" if block.get("entry") else "",
                        f"出={block['exit']}" if block.get("exit") else "",
                        "站位=" + "、".join(f"{cast.name(c)}{v.get('where') or ''}" for c, v in
                                           (block.get("people") or {}).items()) if block.get("people") else "",
                        "道具=" + "、".join(p["name"] + "@" + (cast.name(p["start"].get("holder", "")) + {
                            "left": "左手", "right": "右手", "both": "双手"}.get(p["start"].get("hand") or "", "")
                                                             if p["start"].get("holder")
                                                             else p["start"].get("place", "")) for p in
                                          block.get("props") or []) if block.get("props") else "",
                        "母镜头" if block.get("master") else "", f"过场={block['bridge']}" if block.get("bridge") else "",
                        f"关键={block['key_moment'].get('role')}" if block.get("key_moment") else "",
                        "入场=" + "、".join(cast.name(c) for c in block.get("entrance") or []) if block.get("entrance")
                        else ""]
                directing.append(f"- {shot['shot_id']}：" + "｜".join(b for b in bits if b))
            directing.append("")
        warnings.extend(f"EMOTION_CURVE_JUMP:{sid}:{j}" for j in curve.jumps)
        scene_seconds = round(sum(s["target_seconds"] for s in shots_out if s["scene_id"] == sid), 3)
        ambient_life = loc.get("ambient_life") if isinstance(loc.get("ambient_life"), dict) else {}
        scene_states.append({
            "scene_id": sid, "location_id": loc_id, "time_id": time_of_day or "DAY",
            "time_of_day_state": time_of_day, "weather": weather, "weather_state": weather, "lighting": light,
            "target_seconds": scene_seconds,
            "ambient_life": {"grade": _clean(ambient_life.get("grade")) or "B",
                             "motion_trend": _clean(ambient_life.get("motion_trend")) or f"{loc_name}：{light or weather}下的细微流动",
                             "first_frame_state": _clean(ambient_life.get("first_frame_state")) or f"首帧{loc_name}已在{light or weather}之中",
                             "reaction_progression": _clean(ambient_life.get("reaction_progression")) or f"{scene_type or '冲突'}推进时{loc_name}的光影随人物走动变化"},
            "weather_provenance": {"source_type": "SCREENPLAY", "source_ref": f"{episode}_CAST_PROPS.yaml:{loc_id}",
                                   "visibility_mode": "VISIBLE"},
        })
        ambient_by_scene[sid] = {"ambience": ambience}
        # scene card cost / result_shot (2026-12-07, intern's English short-drama report: every scene card carries
        # goal / obstacle / cost / result shot): the result image goes on the scene's last shot so the shot -- and the
        # scene -- ends on it (director_pass keeps that shot's framing); never a gate
        result_zh = _clean(card.get("result_shot"))
        result_en = ""
        scene_last = next((s for s in reversed(shots_out) if s["scene_id"] == sid), None)
        if result_zh and scene_last is not None:
            result_en = tr.get("key", result_zh, scene_last["shot_id"], VISUAL_EN_NONE)
            result_en = "" if result_en == VISUAL_EN_NONE else result_en
            last_spec = scene_last.setdefault("prompt_spec", {})
            last_spec["scene_result"] = {"zh": result_zh, **({"en": result_en} if result_en else {}),
                                         "source": "scene_card.result_shot"}
            last_visual = last_spec.setdefault("visual", {})
            last_visual["result"] = result_zh
            if result_en:
                last_visual["result_en"] = result_en
        plan_row = {"scene_id": sid,
                    "objective": card.get("goal") or "",
                    "objective_owner": cast.resolve(card.get("goal_owner") or "") or card.get("goal_owner") or "",
                    "conflict": card.get("obstacle") or "",
                    "physical_action": card.get("turn") or "",
                    "turn": card.get("turn") or "",
                    "scene_type": scene_type,
                    "source_detail_ids": list(card.get("source_detail_ids") or []),
                    **({"source_lines": list(card.get("source_lines") or [])} if card.get("source_lines") else {}),
                    "mirror_of": (_scene_id(episode, card["mirror_of"]) if re.fullmatch(r"S\d+", _clean(
                        card.get("mirror_of"))) else card.get("mirror_of")) or None,
                    # WP6 time / place / turn, WP5-C mood cue + hard stop
                    "time_of_day": time_of_day, "light": light, "weather": weather, "set_pieces": set_pieces,
                    **({"turn_shot_id": turn_shots[sid][0], "turn_owner": turn_shots[sid][1]}
                       if sid in turn_shots else {}),
                    **({"cost": card["cost"]} if _clean(card.get("cost")) else {}),
                    **({"result_shot": result_zh} if result_zh else {}),
                    **({"result_shot_en": result_en} if result_en else {}),
                    **({"mood": card["mood"]} if card.get("mood") else {}),
                    **({"music_stop": _music_stop(card["music_stop"], episode)} if card.get("music_stop") else {}),
                    "goals": [{"who": cast.resolve(g["who"]) or g["who"], "goal": g["goal"]}
                              for g in card.get("goals") or []]}
        for key in ("goal", "obstacle", "turn"):
            if not _clean(card.get(key)):
                errors.append(f"SCENE_CARD_FIELD_MISSING:{scene['num']}:{key}")
        scene_plan.append(plan_row)
        block_scenes.append({"scene_id": sid, "heading": scene["heading"], "location_id": loc_id,
                             "location_name": loc_name, "location_description": loc_desc,
                             **({"location_en": loc_words_en} if loc_words_en else {}),
                             "time_of_day": time_of_day, "light": light, "weather": weather,
                             "set_pieces": set_pieces, "present": present, "card": {k: v for k, v in plan_row.items()
                                                                                       if k != "scene_id"},
                             "lines": block_lines, "shot_ids": scene_shot_ids})
        has_lines = any(s.get("kind") == "dialogue" for s in shots)
        structure.append({"beat_id": f"B{len(structure) + 1:02d}", "scene_id": sid, "target_seconds": scene_seconds,
                          "thread": "A", "location_id": loc_id,
                          # the structure gate's beat kinds; an "action" beat would owe an outcome row
                          "type": ("reveal" if "揭示" in scene_type else "dialogue") if has_lines else "transition",
                          **({"scene_type": scene_type} if scene_type else {}),
                          "shot_ids": scene_shot_ids})

    # ---- props
    # Visible beings (kind CREATURE / ANIMAL, or a creature_card) declared in CAST_PROPS
    # non_character_entities or props: their kind and card must reach the contract so the
    # S3 card library and the Q2 creature checks treat them as creatures, not plain props.
    declared_beings: dict[str, dict[str, Any]] = {}
    for row in cast_props.get("non_character_entities") or []:
        bid = _clean(row.get("entity_id") or row.get("id")) if isinstance(row, dict) else ""
        if bid:
            declared_beings[bid] = dict(row)

    def _being_fields(pid: str, row: dict[str, Any]) -> dict[str, Any]:
        decl = declared_beings.get(pid) or {}
        kind = _clean(row.get("kind") or decl.get("kind")).upper()
        card = row.get("creature_card") if isinstance(row.get("creature_card"), dict) else decl.get("creature_card")
        if kind not in {"CREATURE", "ANIMAL"} and not isinstance(card, dict):
            return {}
        return {"kind": kind or "CREATURE", **({"creature_card": card} if isinstance(card, dict) else {})}

    def _first_shot_of(owner: str) -> str:
        """A prop no shot's text names (a mask worn the whole episode, Mac line L02 E04) is acquired in its owner's
        first shot, else the episode's first shot -- an empty shot id failed S1 with SCHEMA_INVALID."""
        for s_ in shots_out:
            people = [str(m.get("character_id") or "") for m in ((s_.get("prompt_spec") or {}).get("cast") or [])
                      if isinstance(m, dict)]
            if owner and owner in people:
                return str(s_.get("shot_id") or "")
        return str(shots_out[0].get("shot_id") or "") if shots_out else ""

    reference_cards = []
    for pid, row in prop_rows.items():
        owner = cast.resolve(_clean(row.get("owner"))) or _clean(row.get("owner"))
        desc_en = _clean(row.get("description_en")) or tr.get(
            "prop", _clean(row.get("description") or row.get("name")), pid,
            f"the hand prop of {_en_name(cast, owner)}" if owner else "a hand prop")
        reference_cards.append({"entity_id": pid, "name": _clean(row.get("name")),
                                **({"aliases": [_clean(a) for a in row.get("aliases") or [] if _clean(a)]}
                                   if row.get("aliases") else {}),
                                "owner_id": owner,
                                "hand": _clean(row.get("hand")), "description": _clean(row.get("description")),
                                **({"description_en": desc_en} if desc_en else {}),
                                **_being_fields(pid, row),
                                "acquired": {"episode": episode,
                                             "shot_id": (prop_uses.get(pid) or [_first_shot_of(owner)])[0]},
                                "used_in_shot_ids": prop_uses.get(pid) or [],
                                "payoff_shot_ids": (prop_uses.get(pid) or [])[-1:]})
    def _being_note(row: dict[str, Any], fallback: str) -> str:
        # build_episode_asset_requirements reads row["note"] (physical function)
        return (_clean(row.get("note")) or _clean(row.get("description"))
                or _clean(row.get("description_en")) or fallback)

    non_character_entities = [
        {**dict(c), "note": _being_note({**(declared_beings.get(c["entity_id"]) or {}),
                                         **(prop_rows.get(c["entity_id"]) or {})},
                                        c.get("name") or c["entity_id"])}
        for c in reference_cards if c.get("kind")]
    carried = {c["entity_id"] for c in non_character_entities}
    for bid, row in declared_beings.items():
        fields = _being_fields(bid, row)
        if bid in carried or not fields:
            continue
        non_character_entities.append({"entity_id": bid, "name": _clean(row.get("name")) or bid,
                                       **({"description": _clean(row.get("description"))}
                                          if _clean(row.get("description")) else {}),
                                       **({"description_en": _clean(row.get("description_en"))}
                                          if _clean(row.get("description_en")) else {}),
                                       "note": _being_note(row, _clean(row.get("name")) or bid),
                                       **fields})
    # ---- characters
    entities = []
    for cid, row in cast.rows.items():
        if cid not in first_shot and not row.get("always_declare"):
            continue
        entities.append(_character_entity(cid, row, series_card))
    persona_en(entities, tr)
    shot_ids = [s["shot_id"] for s in shots_out]
    if not shots_out:
        errors.append("SCREENPLAY_NO_SHOTS")
    if language.lower()[:2] != "zh":  # a non-zh series speaks its own language (speaker names may stay Chinese)
        # a Latin-script line (en / es) carries no CJK script at all: Hangul / kana from a Korean / Japanese source
        # novel is a leak as much as Han (2026-12-14, a Korean novel dramatised in Spanish)
        leak = (r"[㐀-鿿\u3040-\u30ff\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]"
                if language.lower()[:2] in ("en", "es") else r"[㐀-鿿]")
        for s in shots_out:
            line = str((s.get("prompt_spec") or {}).get("dialogue") or "")
            head = re.match(r"^[^:：]{1,24}[:：]", line)
            if re.search(leak, line[head.end():] if head else line):
                errors.append(f"DIALOGUE_NOT_IN_SERIES_LANGUAGE:{s['shot_id']}:{language}")
    hook = outline.get("hook") if isinstance(outline.get("hook"), dict) else {}
    end_hook = outline.get("end_hook") if isinstance(outline.get("end_hook"), dict) else {}
    ending_shot = next((s["shot_id"] for s in reversed(shots_out)
                        if (s["prompt_spec"].get("beat_role") == "ENDING")), shot_ids[-1] if shot_ids else "")
    hook_at, hook_shot, hook_type = opening_hook(shots_out)
    pacing = {
        "hook": {"at_seconds": hook_at, "shot_id": hook_shot, "type": hook_type,
                 **({"line_or_shot_id": hook_shot} if hook_shot else {}),
                 **({"note": _clean(hook.get("text"))} if hook.get("text") else {}),
                 **({"authored_type": _clean(hook.get("type"))} if hook.get("type") else {})},
        "beat_sheet": beat_sheet,
        "cliffhanger": {"shot_id": ending_shot, "open_question": _clean(end_hook.get("open_question")
                                                                       or outline.get("end_hook_question"))},
        "scene_plan": scene_plan,
        # a fight brief is mostly silent fight beats: the dialogue-density check is advisory there (Mac line L02
        # E02 2026-12-08: a 45 s duel piece, owner asks >= 70 % action and <= 3 lines, failed 35 % speech coverage)
        **({"dialogue_density": {"verdict": "WARN"}} if _ab.action_heavy(brief) else {}),
    }
    apply_wardrobe_now(shots_out, cast_props.get("cast") or [])
    source = cast_props.get("source") if isinstance(cast_props.get("source"), dict) else {}
    sheet_switch = _clean(cast_props.get("character_reference_sheet")
                          or (brief.get("character_reference_sheet") if isinstance(brief, dict) else "")).upper()
    sheet_switch = sheet_switch if sheet_switch in ("NONE", "OFF", "DISABLED") else ""
    chapters = [c for c in (outline.get("source_chapters") or source.get("chapters") or [])]
    plot_events = [e for e in outline.get("plot_events") or [] if isinstance(e, dict)]
    contract: dict[str, Any] = {
        "schema": "qingshan.generation_contract.v3",
        "episode": episode,
        "version": "v1",
        "craft_profile": "BILI_V1",
        "writer_format": "SCREENPLAY_V1",
        **({"project_id": cast_props["project_id"]} if cast_props.get("project_id") else {}),
        "episode_title": _clean(outline.get("title") or cast_props.get("title") or parsed.get("title")),
        "camera_grammar_policy": "CAMERA_GRAMMAR_V1",
        "h3_prompt_style": "DIRECTOR_PROMPT_V2",
        "dialogue_language": language,
        "pacing_policy": "SHORT_DRAMA_PACING_V1",
        "writer_selfcheck_seq29": {"enforced": True},
        "visual_culture_contract": _visual_culture(series_card, cast_props, language, warnings),
        "character_entities": entities,
        "protagonist_ids": [cid for cid in (series_card.get("protagonist_ids") or cast_props.get("protagonist_ids")
                                            or []) if cid in cast.rows] or ([entities[0]["character_id"]]
                                                                           if entities else []),
        "non_character_entities": non_character_entities,
        "scene_states": scene_states,
        "shots": shots_out,
        "internal_transition_authoring": transitions,
        "audio_contract": {"dialogue_units": dialogue_units, "ambient_by_scene": ambient_by_scene,
                           "bgm": cast_props.get("bgm") or series_card.get("bgm") or "NO_BGM"},
        "props": {"reference_cards": reference_cards},
        "entity_introductions": [{"entity_id": cid, "first_shot_id": sh, "setup": {"kind": "shot", "ref": sh},
                                  "payoff_shot_id": shot_ids[-1]} for cid, sh in first_shot.items()
                                 if cid in [e["character_id"] for e in entities]],
        "pacing": pacing,
        "adaptation_plan": {"source_chapters": chapters,
                            "plot_events": [{"event": _clean(e.get("event")), "chapter": e.get("chapter"),
                                             "role": _clean(e.get("role")).upper() or "MAIN",
                                             **({"shot_id": e["shot_id"]} if e.get("shot_id") else {})}
                                            for e in plot_events],
                            "cut": [c for c in outline.get("cut") or [] if c]},
        "source_binding": _source_binding(source, chapters),
        "arc_ledger": {"episode": episode, "carry_in": _clean(outline.get("carry_in")),
                       "ending_hook": _clean(end_hook.get("open_question") or outline.get("end_hook_question"))},
        **({"series_card": _series_card_block(series_card)} if _series_card_block(series_card) else {}),
        "screenplay_v1": {"schema": BLOCK_SCHEMA, "scenes": block_scenes,
                          "props": [{"id": c["entity_id"], "name": c["name"], "aliases": c.get("aliases") or [],
                                     "owner": c["owner_id"],
                                     "hand": c["hand"], "used_in": c["used_in_shot_ids"]} for c in reference_cards]},
        "pacing_scene_plan": scene_plan,
        # a reuse-only episode (Mac line L03 E02 2026-12-08: owner forbade new character images, S3 still planned
        # multi-view sheets for two locked faces): CAST_PROPS / the brief may switch the supplementary sheets off
        **({"character_reference_sheet": sheet_switch} if sheet_switch else {}),
    }
    contract = _apply_wp6(contract, cast_props, outline, series_card, language)
    manifest = {
        "schema": "qingshan.writer.manifest.v2", "episode": episode, "version": "v1",
        "writer_format": "SCREENPLAY_V1",
        "canonical_script": f"{episode}_NARRATIVE_CANONICAL_v1.md",
        "source_binding": {k: v for k, v in contract["source_binding"].items() if k != "source_files"},
        "beat_disposition": [{"event_id": f"EV-{i + 1:02d}", "disposition": "LANDED",
                              "landed_at": e.get("shot_id") or _scene_for_event(e, scene_plan, block_scenes),
                              "source_event": _clean(e.get("event"))}
                             for i, e in enumerate(plot_events)] or
                            [{"event_id": f"SC-{i + 1:02d}", "disposition": "LANDED", "landed_at": row["scene_id"],
                              "source_event": row["objective"]} for i, row in enumerate(scene_plan)],
        "structure": structure,
        "scene_breakdown_seconds": {r["scene_id"]: r["target_seconds"] for r in structure},
        "total_seconds": round(sum(s["target_seconds"] for s in shots_out), 3),
    }
    inserted = [row["scene_id"] for row in scene_plan if not row["source_detail_ids"]]
    if inserted:
        manifest["authorized_insertions"] = [{"scene_id": sid, "reason": "screenplay scene without source details"}
                                             for sid in inserted]
    header = [f"# {contract['episode_title'] or episode} {episode} 叙事正典（由 {episode}_SCREENPLAY.md 编译）", "",
              f"集号 {episode}｜writer_format SCREENPLAY_V1｜本文件由 screenplay_compile.py 生成，改剧本请改 SCREENPLAY.md 后重编译。",
              ""]
    narrative_md = "\n".join(header + narrative).rstrip() + "\n"
    directing_md = "\n".join([f"# {episode} 导演稿（由 SCREENPLAY.md 编译；L4 导演 pass 可改景别/机位，不改内容）", ""]
                             + directing).rstrip() + "\n"
    manifest["script_sha256"] = hashlib.sha256(narrative_md.encode("utf-8")).hexdigest()
    en_request = {"schema": EN_REQUEST_SCHEMA, "episode": episode,
                  "instruction": ("translate each zh text literally into one English sentence for the H3 prompt: keep "
                                  "the object, the hand, the verb and who acts on whom; no paraphrase into mood words; "
                                  "write the answers to <EP>_SCREENPLAY_EN.json as {schema, rows: {key: english}}"),
                  # E28 review: the acting rows reach H3 as the performance block -- visible behaviour and intent
                  # only, never the spoken words (#352: a quoted / time-coded word is burned in as text)
                  "instruction_by_field": {
                      "perf": ("the character's acting: translate the meaning as plain visible behaviour or intent "
                               "(face, eyes, hands, breath, posture, what they want from the other person); never "
                               "quote, name or point at the spoken words, the line, a word, a syllable, the voice or "
                               "a time; no Chinese; one short clause"),
                      "arc": "the character's emotional state at the start / end of the scene, in plain visible words",
                      # CONTINUITY_V1: entry / exit actions in progress, positions, places, the bridge, the key sight
                      "flow": ("an action already in progress, present tense, who moves which hand / object where "
                               "(\"the old man is dropping the cloth onto the table\"); never a feeling, never the "
                               "spoken words"),
                      "blocking": "where the person is and their posture, as a place phrase (\"seated on the low "
                                  "stool at the left end of the long table\")",
                      "place": "a place phrase for an object (\"face down on the table\")",
                      "bridge": "what visibly shows the passage of time / place at the new scene's first frame",
                      "key": "exactly what is seen, as a picture (\"the bronze mirror shows Ashi's own new face: an "
                             "ordinary face with a small mole at the temple\")",
                      "delivery": ("a director's note to the actor about the VOICE only, in natural English: the "
                                   "emotion plus how pitch, volume, pace and breath move and where the voice shifts "
                                   "(\"speaks low and tight, the voice cracking at the end\"); never quote, "
                                   "paraphrase or name the spoken words, a word or a part of the line (a Delivery that "
                                   "names the stressed words makes H3 burn the line in as subtitles); say where by "
                                   "time instead: \"at the end\", \"toward the end\", \"then\""),
                      # owner 2026-12-04 (焚骨宴 E01): the character's voice persona, named in every H3 chunk
                      "voice_persona": ("what this character's voice sounds like, as casting words for the actor's "
                                        "voice: timbre, pitch, texture, age and typical attitude, comma-separated "
                                        "(\"low, hoarse and rasping, slow and cold, a sneer under every word\"); no "
                                        "name, no gender or age numbers (the prompt says them), no Chinese")},
                  # character names as the H3 prompt labels them (Mac line L01 E01-VU-028: 瘦面魔修 translated as
                  # "the thin-faced demon cultivator" while the prompt calls him Shoumian Moxiu)
                  "names": _en_name_glossary(cast),
                  "answer_schema": EN_SCHEMA, "rows": list(tr.requests.values())}
    fallback_fields = sum(1 for s in shots_out for v in s["prompt_spec"]["action"]["field_sources"].values()
                          if v == FALLBACK)
    all_fields = sum(len(s["prompt_spec"]["action"]["field_sources"]) for s in shots_out) or 1
    opening = opening_check(shots_out, block_scenes, language=language)
    warnings.extend(opening["warnings"])
    runtime = cut_runtime_estimate(shots_out, language=language,
                                   target=brief.get("target_seconds") or outline.get("target_seconds"),
                                   render_style=_clean((brief or {}).get("render_style")))
    if runtime["warning"]:
        warnings.append(runtime["warning"])
        runtime["fix"] = runtime_long_fix(runtime) if runtime["warning"].startswith("RUNTIME_ESTIMATE_LONG") else \
            runtime_short_fix(brief)
    # one-time writer feedback (E28 review; S1 sends it back once, then records it -- never a hard stop)
    craft: list[str] = []
    on_screen_lines = perf_counts["authored"] + perf_counts["fallback"]
    if perf_counts["voice_missing"]:  # owner 2026-12-03: a line without 声= / a vocal paren plays a stock voice
        warnings.append(f"VOICE_DIRECTION_MISSING:{len(perf_counts['voice_missing'])}/{perf_counts['spoken']}")
    if perf_counts["fallback"]:
        warnings.append(f"PERFORMANCE_LEXICON_FALLBACK:{perf_counts['fallback']}/{on_screen_lines}")
        if on_screen_lines >= 3 and perf_counts["fallback"] > on_screen_lines * PERF_UNAUTHORED_SHARE:
            craft.append(f"{CRAFT_FEEDBACK_PREFIX}:PERFORMANCE_UNAUTHORED:{perf_counts['fallback']}/{on_screen_lines}")
    warnings.extend(f"SCRIPT_RULE_TALK:{hit}" for hit in rule_talk_hits[:8])
    if rule_talk_hits:
        craft.append(f"{CRAFT_FEEDBACK_PREFIX}:RULE_TALK:{len(rule_talk_hits)}")
    warnings.extend(continuity_warnings)
    if self_contradictions:
        continuity_codes.append("AUTHORED_SELF_CONTRADICTION@" + "+".join(x.split("-", 1)[-1] for x in
                                                                          self_contradictions[:8]))
    if continuity_codes:
        craft.append(f"{CRAFT_FEEDBACK_PREFIX}:{_cont.CRAFT_CODE}:" + ",".join(continuity_codes))
    voiceless = series_card_voice_missing(series_card, cast, dialogue_units)
    if voiceless:
        warnings.append("SERIES_CARD_VOICE_MISSING:" + ",".join(voiceless))
        craft.append(f"{CRAFT_FEEDBACK_PREFIX}:SERIES_CARD_VOICE_MISSING:" + ",".join(voiceless))
    # owner review 2026-12-05 (焚骨宴 E03 「被褥」): low-frequency characters in spoken lines -- recorded and sent to the
    # writer with the next revision request (never a round of its own, never a gate); cast names are only noted
    # English lines (2026-12-07, intern's report): the longest dead gap between story beats, sent once; the share
    # of English lines carrying a 重= stressed word (recorded)
    # ACTION_BEATS_V1 (Mac line L02 owner review 2026-12-08): the seconds of fighting; on a fight brief a core run
    # under 25 s is recorded and rides along with the next writer revision (free, never a round, never a gate)
    action_rep = _ab.action_share(shots_out, _shot_seconds_fn(language), _ab.action_heavy(brief))
    action_rep["beat_split"] = beat_split
    if action_rep["warning"]:
        warnings.append(action_rep["warning"])
        action_rep["fix"] = _ab.ACTION_SHARE_FIX
    # Mac line L02 E02 2026-12-08: fight lines the engine could not split (its extra-seconds budget was spent) play
    # several moves in one 2-3 s shot; on a fight brief the writer is asked, with the next revision, to split them
    # LITERAL_FIGHT_PROSE_V1 (owner 2026-12-09): literary fight prose / a fight beat with no concrete contact --
    # recorded and sent with the next revision (free, never a round, never a gate)
    abstract = _ab.abstract_note(shots_out, bool(action_rep.get("heavy")))
    if abstract:
        warnings.append(abstract["warning"])
        action_rep["abstract"] = abstract
    unsplit = _ab.unsplit_note(beat_split, action_rep.get("heavy"))
    if unsplit:
        warnings.append(unsplit["warning"])
        action_rep["unsplit"] = unsplit
    gaps = beat_gaps(shots_out, language) if _english(language) else None
    if gaps and gaps["longest"] and gaps["longest"]["seconds"] > DEAD_GAP_MAX_SECONDS_EN:
        span = f"{gaps['longest']['from']}..{gaps['longest']['to']}:{gaps['longest']['seconds']:g}s"
        warnings.append(f"BEAT_GAP_LONG:{span}")
        craft.append(f"{CRAFT_FEEDBACK_PREFIX}:DEAD_GAP:{span}")
    if _english(language) and perf_counts["stress_missing"]:
        warnings.append(f"STRESS_WORD_MISSING:{len(perf_counts['stress_missing'])}/{perf_counts['en_lines']}")
    rare_report = _rare.scan_lines(dialogue_units, [label for label, _cid in cast.labels], language=language)
    if _rare.warning(rare_report):
        warnings.append(_rare.warning(rare_report))
    fallback_keys = {k for _, _, k in tr.fallback_log}
    unanswered = set(tr.requests) - fallback_keys
    report = {"schema": SCHEMA, "episode": episode, "status": "FAIL" if errors else
              ("NEEDS_EN" if unanswered else "PASS"),
              "en_fallback_used": len(fallback_keys),
              "errors": errors, "warnings": warnings, "shots": len(shots_out), "scenes": len(scene_plan),
              "seconds": manifest["total_seconds"], "en_missing": len(unanswered),
              "fallback_field_share": round(fallback_fields / all_fields, 3),
              "en_stale": len(set(tr.rows) - tr.used),
              "authored_action_shots": sum(1 for s in shots_out if s["prompt_spec"]["action"]["source"] == AUTHORED),
              "props": len(reference_cards),
              "silent_policy": {"applied": silent_applied, "scenes": silent_counts,
                                "runtime_budget": {k: v for k, v in budget.items() if k != "allowed"},
                                "silent_shots": sum(1 for s in shots_out if not s.get("dialogue"))},
              # actions of one character on another and the shot that frames actor + target (no gate)
              "interactions": interaction_rows, "presence_changes": presence_rows,
              # objects a shot's action text needs that no prop / set piece / place names (rule a, advisory)
              "objects_unregistered": objects_unregistered,
              "opening": {k: v for k, v in opening.items() if k != "warnings"},
              **({"beat_gaps": gaps} if gaps else {}),
              **({"stress": {"lines": perf_counts["en_lines"], "marked": perf_counts["en_lines"]
                                       - len(perf_counts["stress_missing"]),
                             "unmarked_shots": perf_counts["stress_missing"][:24]}} if _english(language) else {}),
              "performance": {"authored": perf_counts["authored"], "lexicon_fallback": perf_counts["fallback"],
                              "unauthored_shots": perf_counts["unauthored_shots"][:24],
                              # vocal texture tags used (recorded only, never a gate; lab 2026-12-04)
                              "vocal_texture": {tag: {"count": len(ids), "shots": ids[:24]}
                                                for tag, ids in sorted(perf_counts["vocal_texture"].items())}},
              "craft_feedback": craft,
              "rare_chars": rare_report,
              "action_share": action_rep,
              "continuity": {"scenes": continuity_stats, "codes": continuity_codes},
              **({"prop_holder": {"jumps": prop_jumps, "fix": PROP_HOLDER_FIX}} if prop_jumps else {}),
              "craft_feedback_fix": {code.split(":")[1]: CRAFT_FIX[code.split(":")[1]] for code in craft},
              "runtime_estimate": runtime}
    return {"contract": contract, "narrative_md": narrative_md, "directing_md": directing_md, "manifest": manifest,
            "en_request": en_request, "report": report}


def _scene_for_event(event: dict[str, Any], plan: list[dict[str, Any]], scenes: list[dict[str, Any]]) -> str:
    want = _clean(event.get("scene"))
    for row in plan:
        if want and row["scene_id"].endswith(want):
            return row["scene_id"]
    return plan[0]["scene_id"] if plan else ""


def _wardrobe(row: dict[str, Any]) -> dict[str, Any]:
    value = row.get("wardrobe")
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if _clean(v)}
    if _clean(value):
        return {"outer_layer": _clean(value)}
    return {}


def apply_wardrobe_now(shots: list[dict[str, Any]], cast_rows: list[dict[str, Any]]) -> list[str]:
    """WARDROBE_NOW_V1 (ROAN "Everyday finds" E02, 2026-12-16): the lead's locked cards all wear the raincoat she took
    off in E01.  A CAST_PROPS cast row says what is worn instead in ``wardrobe_now``; it becomes every shot's
    ``wardrobe_state_overrides``, the state the keyframe, its review and the H3 prompt already follow (the card then
    gives face, age, hair and body only).  Returns the character ids."""
    now = {_clean(r.get("id") or r.get("character_id")): _clean(r.get("wardrobe_now")) for r in cast_rows
           if isinstance(r, dict) and _clean(r.get("wardrobe_now"))}
    for shot in shots if now else []:
        spec = shot["prompt_spec"]
        spec["wardrobe_state_overrides"] = {**now, **(spec.get("wardrobe_state_overrides") or {})}
    return sorted(now)


def _prop_ref(row: dict[str, Any], cast: Cast) -> dict[str, Any]:
    owner = cast.resolve(_clean(row.get("owner"))) or _clean(row.get("owner"))
    return {"prop": _clean(row.get("name")), "prop_id": _clean(row.get("id")), "entity_id": _clean(row.get("id")),
            **({"owner_id": owner, "owner_name": cast.name(owner)} if owner else {}),
            **({"hand": _clean(row.get("hand"))} if _clean(row.get("hand")) else {}),
            # SELL-DRAMA-2: a CAST_PROPS prop flagged video_reference_card (a ROAN order's product, whose image is
            # its reference card) joins the H3 references of every unit that shows it (append_h3_prop_plates)
            **({"video_reference_card": True} if row.get("video_reference_card") is True else {})}


def _card_row(series_card: dict[str, Any], cid: str, name: str = "") -> dict[str, Any]:
    for c in series_card.get("characters") or []:
        if isinstance(c, dict) and (_clean(c.get("id") or c.get("character_id")) == cid
                                    or (name and _clean(c.get("name")) == name)):
            return c
    return {}


#: a speaker with at least this many lines in the episode needs a voice on the series card (E28 review)
VOICE_CARD_MIN_LINES = 2


def series_card_voice_missing(series_card: dict[str, Any], cast: "Cast", dialogue_units: list[dict[str, Any]]
                              ) -> list[str]:
    """Names of the episode's speakers (>= VOICE_CARD_MIN_LINES lines) whose series-card row has no ``voice`` or no
    ``verbal_habit`` -- an existing series that switched engines mid-run never got them (E28).  A one-time writer
    step backfills them (free)."""
    counts: dict[str, int] = {}
    for row in dialogue_units:
        counts[row["speaker_id"]] = counts.get(row["speaker_id"], 0) + 1
    out = []
    for cid, n in counts.items():
        if n < VOICE_CARD_MIN_LINES:
            continue
        card = _card_row(series_card or {}, cid, cast.name(cid))
        if not (_clean(card.get("voice")) and _clean(card.get("verbal_habit"))):
            out.append(cast.name(cid))
    return out


def _character_entity(cid: str, row: dict[str, Any], series_card: dict[str, Any]) -> dict[str, Any]:
    name0 = _clean(row.get("name") or row.get("canonical_name"))
    card = _card_row(series_card, cid, name0)
    name = _clean(row.get("name") or row.get("canonical_name"))
    out = {"character_id": cid, "canonical_name": name,
           "aliases": [_clean(a) for a in row.get("aliases") or [] if _clean(a) and _clean(a) != name],
           "voice_entity_id": _clean(row.get("voice") or row.get("voice_entity_id")) or name,
           "identity_reference_entity_id": cid,
           "appearance_ch1": _clean(row.get("appearance")) or f"{name}，面部结构与年龄感见生产简报",
           "apparent_age_range": _clean(row.get("age") or row.get("apparent_age_range")) or "25-32",
           "gender": _clean(row.get("gender")) or "未定",
           "wardrobe_garments": _wardrobe(row) or {"outer_layer": "见生产简报"},
           "identity_source": {"mode": _clean(row.get("identity_mode")) or "TEXT_DESIGN"}}
    if _clean(row.get("english_name")):
        out["english_name"] = _clean(row["english_name"])
    for key in ("signature_business", "signature_prop", "want", "fear", "voice_note"):
        value = card.get(key) if key in card else row.get(key)
        if _clean(value):
            out[key] = _clean(value)
    # the character's speech (series card ``voice`` = diction + rhythm; CAST_PROPS ``voice`` is the voice-reference
    # id, hence ``voice_style``) and verbal habit reach the contract (E28: both were missing)
    if _clean(card.get("voice")):
        out["voice_style"] = _clean(card["voice"])
    if _clean(card.get("verbal_habit")):
        out["verbal_habit"] = _clean(card["verbal_habit"])
    # the character's voice persona (owner 2026-12-04, 焚骨宴 E01: "the vicious matron should sound more venomous, the
    # girl start tearful"): what the voice SOUNDS like -- timbre, age, texture, attitude.  The series card is the bible;
    # the episode's CAST_PROPS row may refine it.  voice_persona.py casts from it and the H3 prompt names it.
    for key in ("voice_persona", "voice_persona_en"):
        value = row.get(key) if row.get(key) not in (None, "", [], {}) else card.get(key)
        text = (_vp().persona_text_en(value) if key.endswith("_en") else _vp().persona_text(value)) if value else ""
        if text:
            out[key] = text
    for key in ("accent_en", "accent"):  # VOICE_ACCENT_V1: the accent the series card or the episode's cast row gives
        value = _clean(row.get(key)) or _clean(card.get(key))
        if value:
            out[key] = value
    mannerisms = [m for m in (row.get("mannerisms") or []) if _clean(m)]
    if mannerisms:
        out["mannerisms"] = mannerisms
    return out


def _vp():
    import voice_persona  # noqa: PLC0415 -- same directory
    return voice_persona


def persona_en(entities: list[dict[str, Any]], tr: "Translations") -> None:
    """English twin of every speaking character's voice persona: the writer's own ``voice_persona_en``, else the
    translator's row (field ``voice_persona``), else the trait words of :func:`voice_persona.fallback_en`."""
    for e in entities:
        zh = _clean(e.get("voice_persona"))
        if not zh or _clean(e.get("voice_persona_en")):
            continue
        en = tr.get("voice_persona", zh, e["character_id"], _vp().fallback_en(zh))
        if not en and tr.fallback:
            en = _vp().fallback_en(zh)
        if en:
            e["voice_persona_en"] = en


def _visual_culture(series_card: dict[str, Any], cast_props: dict[str, Any], language: str = "",
                    warnings: list[str] | None = None) -> dict[str, Any]:
    given = cast_props.get("visual_culture_contract") or series_card.get("visual_culture_contract")
    if isinstance(given, dict) and given:
        out = {"schema": "qingshan.visual_culture_contract.v1", "status": "LOCKED", **given}
    else:
        out = {"schema": "qingshan.visual_culture_contract.v1", "status": "LOCKED",
               "profile_id": _clean(series_card.get("profile_id")) or "SCREENPLAY_V1",
               "decision_owner": "WRITER_DIRECTOR",
               "decision_basis": _clean(series_card.get("premise")) or "series card",
               "source_ref": "SERIES_CARD.yaml"}
    # 2026-12-08 (Mac lines L02 / L03 S2 KeyError 'palette_system'): S2 reads palette_system / lighting_language /
    # forbidden_influences / armor_tradition verbatim; a new series' card often names only the world.  Fill the blanks
    # from the world's defaults (recorded on the contract as engine_defaults), never a gate.
    try:
        import visual_culture_defaults as _vcd  # noqa: PLC0415 -- same directory
        extra = " ".join(_clean(series_card.get(k)) for k in ("premise", "engine", "genre", "setting", "era"))
        out, filled = _vcd.normalise(out, dialogue_language=language, extra_text=extra)
        if filled and warnings is not None:
            warnings.append("VISUAL_CULTURE_DEFAULTS_FILLED:" + ",".join(filled))
    except Exception:  # noqa: BLE001 -- the builder normalises again at S2
        pass
    return out


def _source_binding(source: dict[str, Any], chapters: list[Any]) -> dict[str, Any]:
    out: dict[str, Any] = {k: source[k] for k in ("work", "author", "source_file", "source_sha256") if source.get(k)}
    # 2026-12-08 (Mac line L03): the writer's source block names the file but not its hash; S2 hashes it
    if out.get("source_file") and not out.get("source_sha256"):
        try:
            out["source_sha256"] = hashlib.sha256(Path(str(out["source_file"])).read_bytes()).hexdigest()
        except OSError:
            pass
    if chapters:
        out["primary_source_chapter"] = str(chapters[0])
        out["source_chapters"] = [str(c) for c in chapters]
    files = [f for f in source.get("files") or [] if isinstance(f, dict)]
    if out.get("source_file") and not out.get("source_sha256"):
        # SOURCE_FILE_BARE_NAME_V1 (ROAN "Everyday finds" E02, 2026-12-16): ``source_file: script.txt`` beside the full
        # path of the chapter: the reference row had no hash and S3 refused the requirements.  Bind the chapter file.
        for row in files:
            path = Path(_clean(row.get("path")))
            if path.is_absolute() and path.is_file():
                out.update(source_file=str(path), source_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
                break
    if files:
        out["source_files"] = files
    return out


def _series_card_block(card: dict[str, Any]) -> dict[str, Any]:
    """The WP6 ``series_card`` shape: {characters: [{character_id, name, signature_business, signature_prop, ...}]}
    (+ premise / engine).  WP6's normaliser when present."""
    if not card:
        return {}
    cl = _craft_ledger()
    rows = []
    for c in card.get("characters") or []:
        if isinstance(c, dict):
            row = {k: c[k] for k in ("name", "want", "fear", "voice", "verbal_habit", "voice_persona",
                                     "signature_business", "signature_prop", "palette", "cues", "main")
                   if c.get(k) not in (None, "", [])}
            row["character_id"] = _clean(c.get("character_id") or c.get("id"))
            rows.append(row)
    out = {"characters": rows} if rows else {}
    if cl is not None and rows:
        try:
            out = cl.normalise_series_card({"characters": rows}) or out
        except Exception:  # noqa: BLE001
            pass
        # the voice fields the script doctor reads (E27: one distinct voice per main character) survive normalising
        voices = {r["character_id"]: {k: r[k] for k in ("voice", "verbal_habit", "voice_persona") if r.get(k)}
                  for r in rows}
        for row in out.get("characters") or []:
            if isinstance(row, dict):
                row.update(voices.get(_clean(row.get("character_id")), {}))
    out.update({k: card[k] for k in ("premise", "engine", "series_id") if card.get(k)})
    return out if out.get("characters") else {}


EMOTION_EN = {"急": "urgent", "怒": "angry", "惧": "afraid", "喜": "glad", "疑": "doubtful", "讥": "mocking",
              "慌": "flustered", "狠": "menacing", "哀": "sad", "羞": "shy", "傲": "haughty", "怯": "timid",
              "冷": "cold", "厌": "disgusted", "悔": "regretful", "惊": "startled", "怜": "tender", "嫉": "jealous",
              "贪": "greedy", "倦": "weary", "戏": "teasing", "愧": "ashamed", "盼": "hopeful", "坚": "firm"}


def _en_action_fallback(cast: "Cast", text: str) -> str:
    names = [_en_name(cast, c) for c in cast.mentions(text)]
    who = ", ".join(names[:3]) if names else "The character"
    return f"{who} perform the scripted action of this beat" if len(names) > 1 else \
        f"{who} performs the scripted action of this beat"


def _en_reaction_fallback(cast: "Cast", rows: list[dict[str, Any]]) -> str:
    who = ", ".join(dict.fromkeys(_en_name(cast, r["who_id"]) for r in rows)) or "The listener"
    return f"{who} reacts visibly without speaking"


def _en_name_glossary(cast: "Cast") -> dict[str, str]:
    """Every label the Chinese text may use for a character (name + short_names) -> the English name the H3 prompt
    labels it with.  NAME_ALIAS_GLOSSARY_V1 (ROAN order E01, 2026-12-23): an English series whose names are already
    English (name == english_name) sent no glossary at all, and its Chinese action text says 布拉姆 / 艾尔 / 领班 -- the
    translator wrote "Bulamu", "Aier", "the supervisor", names nobody in the prompt carries."""
    out: dict[str, str] = {}
    for cid, row in cast.rows.items():
        english = _en_name(cast, cid)
        if not english:
            continue
        for label in [cast.name(cid), *((row or {}).get("aliases") or []), *((row or {}).get("short_names") or [])]:
            label = _clean(label)
            if label and label != english:
                out.setdefault(label, english)
    return out


def _en_name(cast: "Cast", cid: str) -> str:
    row = cast.rows.get(cid) or {}
    return _clean(row.get("english_name")) or ("the other person" if not cid else cid)


def _music_stop(value: Any, episode: str) -> Any:
    """WP5-C ``music_stop``: true (the scene's PUNCHLINE / last shot) or a shot id (``S01-07`` -> ``E25-S01-07``)."""
    if isinstance(value, bool):
        return value
    text = _clean(value)
    if text.lower() in ("true", "yes", "1", "是"):
        return True
    if re.fullmatch(r"S\d+-\d+", text):
        return f"{episode}-{text}"
    return text or True


def _apply_wp6(contract: dict[str, Any], cast_props: dict[str, Any], outline: dict[str, Any],
               series_card: dict[str, Any], language: str) -> dict[str, Any]:
    """ledger (CAST_PROPS), knowledge (OUTLINE) and the series card through WP6's ``screenplay_fields`` /
    ``apply_fields`` (anchors resolved to shot ids); a plain copy on an engine without craft_ledger."""
    ledger = [r for r in cast_props.get("ledger") or [] if isinstance(r, dict)]
    knowledge = [r for r in outline.get("knowledge") or [] if isinstance(r, dict)]
    cl = _craft_ledger()
    if cl is not None:
        try:
            fields = cl.screenplay_fields({"ledger": ledger} if ledger else {},
                                          {"knowledge": knowledge} if knowledge else {},
                                          {"series_card": contract["series_card"]} if contract.get("series_card")
                                          else {})
            return cl.apply_fields(contract, fields, language=language)
        except Exception:  # noqa: BLE001 -- the copy below is the same data, unresolved
            pass
    out = dict(contract)
    if ledger:
        out["ledger"] = ledger
    if knowledge:
        out["knowledge"] = knowledge
    return out


# =========================================================================== files / CLI
def paths(scripts: Path, episode: str) -> dict[str, Path]:
    scripts = Path(scripts)
    return {
        "series_card": scripts / "SERIES_CARD.yaml",
        "outline": scripts / f"{episode}_OUTLINE.md",
        "screenplay": scripts / f"{episode}_SCREENPLAY.md",
        "cast_props": scripts / f"{episode}_CAST_PROPS.yaml",
        "en_answers": scripts / f"{episode}_SCREENPLAY_EN.json",
        "en_request": scripts / f"{episode}_SCREENPLAY_EN_REQUEST.json",
        # written by the Codex tick when the request stayed unanswered past its resumes (never stall the line)
        "en_fallback": scripts / f"{episode}_SCREENPLAY_EN_FALLBACK.json",
        "report": scripts / f"{episode}_SCREENPLAY_COMPILE.json",
        "narrative": scripts / f"{episode}_NARRATIVE_CANONICAL_v1.md",
        "directing": scripts / f"{episode}_DIRECTING_SCRIPT_v1.md",
        "contract": scripts / f"{episode}_GENERATION_CONTRACT_v1.json",
        "manifest": scripts / f"{episode}_manifest_v1.json",
        "generator": _HERE / f"build_{episode.lower()}_layers.py",
    }


def input_paths(scripts: Path, episode: str) -> list[Path]:
    p = paths(scripts, episode)
    return [p[k] for k in ("series_card", "outline", "screenplay", "cast_props", "en_answers")]


def _read_text(path: Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return ""


def _read_yaml(path: Path) -> Any:
    text = _read_text(path)
    return read_light_yaml(text) if text.strip() else None


def compile_files(scripts: Path, episode: str, *, brief: dict[str, Any] | None = None,
                  en_fallback: bool = False) -> dict[str, Any]:
    p = paths(scripts, episode)
    if not p["screenplay"].is_file():
        return {"report": {"schema": SCHEMA, "episode": episode, "status": "FAIL",
                           "errors": [f"SCREENPLAY_MISSING:{p['screenplay']}"]}}
    try:
        cast_props = _read_yaml(p["cast_props"]) or {}
        series_card = _read_yaml(p["series_card"]) or {}
        outline = yaml_blocks_in_markdown(_read_text(p["outline"])) or {}
    except YamlError as exc:
        return {"report": {"schema": SCHEMA, "episode": episode, "status": "FAIL", "errors": [f"YAML_ERROR:{exc}"]}}
    answers = None
    if p["en_answers"].is_file():
        try:
            answers = json.loads(_read_text(p["en_answers"]))
        except ValueError:
            answers = None
    out = compile_screenplay(parse(_read_text(p["screenplay"])), cast_props, series_card, outline,
                             episode=episode, translations=answers, brief=brief, en_fallback=en_fallback)
    out["report"]["inputs"] = {k: hashlib.sha256(Path(v).read_bytes()).hexdigest()
                               for k, v in p.items() if k in ("series_card", "outline", "screenplay", "cast_props",
                                                              "en_answers") and Path(v).is_file()}
    if p["generator"].is_file():
        out["report"]["generator_script_present"] = str(p["generator"])
    return out


def write_outputs(scripts: Path, episode: str, out: dict[str, Any], *, backup: bool = True) -> list[str]:
    """Write the four layers (+ request + report).  Existing layers are kept once as ``*.pre_compile``."""
    p = paths(scripts, episode)
    written: list[str] = []
    if out.get("contract") is None:
        p["report"].write_text(json.dumps(out["report"], ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return [str(p["report"])]
    payloads = {"narrative": out["narrative_md"], "directing": out["directing_md"],
                "contract": json.dumps(out["contract"], ensure_ascii=False, indent=1) + "\n",
                "manifest": json.dumps(out["manifest"], ensure_ascii=False, indent=1) + "\n"}
    for key, text in payloads.items():
        target = p[key]
        if backup and target.is_file():
            keep = target.with_name(target.name + ".pre_compile")
            if not keep.exists():
                keep.write_bytes(target.read_bytes())
        target.write_text(text, encoding="utf-8")
        written.append(str(target))
    if out["en_request"]["rows"]:
        p["en_request"].write_text(json.dumps(out["en_request"], ensure_ascii=False, indent=1) + "\n",
                                   encoding="utf-8")
        written.append(str(p["en_request"]))
    elif p["en_request"].is_file():
        p["en_request"].unlink()
    p["report"].write_text(json.dumps(out["report"], ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    written.append(str(p["report"]))
    return written


def needs_compile(scripts: Path, episode: str) -> bool:
    """A screenplay input is newer than the contract (or the contract is missing)."""
    p = paths(scripts, episode)
    if not p["screenplay"].is_file():
        return False
    if not p["contract"].is_file():
        return True
    built = p["contract"].stat().st_mtime
    return any(f.is_file() and f.stat().st_mtime > built for f in input_paths(scripts, episode))


def default_scripts_dir() -> Path:
    return _HERE.parents[3] / "workflow" / "claude_writer_agent" / "scripts"


def default_brief(episode: str, path: Path | None = None) -> dict[str, Any] | None:
    """The episode's production brief, as S1's compile reads it: ``path``, else
    ``$NALU_RUNTIME_ROOT/briefs/<ep>_PRODUCTION_BRIEF.json``; None when there is none.  Mac line L02 E02 2026-12-08:
    the CLI compiled without the brief, so a fight brief's split budget, density switch and runtime fix were lost
    and the newer contract kept S1 from recompiling."""
    import os  # noqa: PLC0415
    if path is None:
        root = os.environ.get("NALU_RUNTIME_ROOT")
        if not root:
            return None
        path = Path(root) / "briefs" / f"{episode}_PRODUCTION_BRIEF.json"
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("episode")
    ap.add_argument("--scripts-dir", type=Path, default=None)
    ap.add_argument("--brief", type=Path, default=None,
                    help="production brief JSON (default: $NALU_RUNTIME_ROOT/briefs/<ep>_PRODUCTION_BRIEF.json)")
    ap.add_argument("--check", action="store_true", help="compile in memory and print the report only")
    ap.add_argument("--en-fallback", action="store_true",
                    help="fill unanswered English twins with compiler English (marked fallback)")
    args = ap.parse_args(argv)
    episode = args.episode.strip().upper()
    scripts = args.scripts_dir or default_scripts_dir()
    out = compile_files(scripts, episode, brief=default_brief(episode, args.brief), en_fallback=args.en_fallback)
    report = out["report"]
    if not args.check and out.get("contract") is not None:
        report["written"] = write_outputs(scripts, episode, out)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    if report.get("status") == "FAIL":
        return 2
    return 3 if report.get("status") == "NEEDS_EN" else 0


if __name__ == "__main__":
    sys.exit(main())
