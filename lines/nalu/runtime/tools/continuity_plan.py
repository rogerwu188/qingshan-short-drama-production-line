#!/usr/bin/env python3
"""CONTINUITY_V1: continuity-first storyboard for SCREENPLAY_V1 (0899 E20 S03-S04 review, 2026-11-30).

Owner on 0899 E20 (「剧本分镜有点问题，还是有点不连贯」).  Start / end frames of every unit showed:

1. every 4 s unit was a static tableau (first frame ~= last frame), one person saying one line -- the cuts were slide
   changes, not cut-on-action;
2. the scene's key moment (阿拾 sees her new face) was never shown: the mirror held the OLD MAN's face, no
   point-of-view insert of her face, no reaction;
3. space / props / blocking drifted: a different room per shot, seated <-> standing flips, the scroll became a book,
   the prayer beads named in the first line were nowhere, 陈七 appeared without an entrance;
4. the lines were standalone statements, not answers; nobody reacted; nothing bridged S03 (face) to S04 (papers).

The writer now declares, in the screenplay (``docs/knowledge/SCREENPLAY_FORMAT_V1.md`` *Continuity*):

* ``@站位 阿拾=坐·案左矮凳 | 缺耳老叟=站·案右 | 物=铜镜@案上;佛珠@阿拾.右手 | 门=后方石阶``: the scene's
  geography at its first frame (who sits / stands where, the set, where every key prop is);
* ``@接 应=… | 入=… | 出=… | 物=… | 姿=…`` under a line (or a silent shot): what in the previous line this one
  answers (directing only), the action already in progress at the first frame, the action still in progress at the
  last frame, where props are at the end (``铜镜@阿拾.左手``), an explicit posture change (``阿拾=站``);
* ``@关键 看见=… | 谁=… | 反应=… | 物=…`` after the line on which a character looks: the scene's key visual moment;
* ``@过场 …`` (scenes after the first): the passage of time / space the next scene opens on.

This module (pure, stdlib) turns them into data the director pass, the keyframe and the H3 renderers use:

* :func:`ensure_key_moment` (before the shot loop): the key moment gets a point-of-view INSERT of the thing seen
  (``#插入``) right after the look and a reaction -- the seer's lead-in reaction on their next line (cheap), else a
  dedicated ``#反应`` close-up (<= 3 per episode, the owner's reaction policy); shots the writer already wrote are kept;
* :func:`apply_scene` (after the shot loop): a per-scene blocking state walked shot by shot -- positions and posture
  are inherited (seated stays seated unless an action changes it), props keep their identity and holder (a prop named
  in a line or action is staged and visible), entrances are shown, each shot's entry is the previous shot's exit
  (matched action) and every exit is an action in progress (``prompt_spec.continuity``), the first shot of a
  multi-person scene is the master, the scene bridge rides on the first shot;
* warnings (never a gate) and one ``SCRIPT_CRAFT_REVISE:CONTINUITY`` code for the writer's existing one-revision loop.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any, Callable, Iterable

try:
    from tools import steady_take as _take
except ModuleNotFoundError:  # runtime tools dir only
    if str(Path(__file__).resolve().parents[4] / "tools") not in sys.path:
        sys.path.append(str(Path(__file__).resolve().parents[4] / "tools"))
    import steady_take as _take

SCHEMA = "nalu.continuity.v1"
CRAFT_CODE = "CONTINUITY"
#: a shot exit that is a held pose, not an action still in progress (cut-on-action needs motion at the cut)
HELD_POSE = re.compile(r"(?:停住|定住|不动|静止|凝住|僵住|站定|坐定|保持不动|一动不动|定格|停在原处|停下(?:来)?$)\s*[。.]?$")
#: action words that change posture (the subject's posture in the blocking state)
#: ENGLISH_LEDGER_V1 (ROAN "Everyday finds" E02, 2026-12-16): an English series writes its action lines, @站位 and @接 in
#: English and every posture word below was Chinese -- Len stayed "standing in the sunroom doorway" for 22 shots after he
#: had sat down at the table, and each start frame was asked for it.
POSTURE_CHANGE = (
    (re.compile(r"起身|站起|站了起来|立起|直起身|"
                r"(?i:\b(?:stands? up|standing up|gets? up|getting up|(?:gets?|getting|rises?|rising) to (?:his|her|their|its) "
                r"feet|rises? from (?:the|his|her|a)|rising from (?:the|his|her|a)|push(?:es|ing) up from)\b)"), "standing"),
    (re.compile(r"坐下|坐回|落座|坐到|"
                r"(?i:\b(?:sits? down|sitting down|takes? (?:a|the|his|her) seat|(?:lowers?|lowering) (?:him|her|them)self "
                r"(?:in|on)to|(?:bends?|bending|sinks?|sinking|settles?|settling|drops?|dropping) into (?:a|the|his|her) "
                r"(?:\w+ )?(?:chair|seat|sofa|armchair))\b)"), "seated"),
    # KNEEL_INTO_V1 (焚骨宴 E12-S01-02, 2026-12-14): 「膝盖落进草里」 / 「跪进草里」 never made 陈七 kneel
    (re.compile(r"跪下|跪倒|跪在|跪进|跪到|跪了下去|膝盖落[进在到地]|双膝着地|单膝着地|"
                r"(?i:\b(?:kneels? down|kneeling down|(?:drops?|dropping|sinks?|sinking|falls?) to (?:his|her|their|one) "
                r"knees?)\b)"), "kneeling"),
    (re.compile(r"躺下|倒下|倒在|(?i:\b(?:lies down|lying down|falls? to the (?:ground|floor))\b)"), "lying"),
    # ENTRY_POSTURE_V1 (焚骨宴 E10-S02-08): 「阿拾蹲到旧木柜前」 never changed her posture -- she stayed 「站在案前」
    (re.compile(r"蹲下|蹲到|蹲在|蹲身|下蹲|往下蹲|蹲了下去|(?i:\b(?:crouch(?:es|ing)? down|squats? down)\b)"), "crouching"),
)
#: 伏 / 趴 (伏在豁口上) are lying prone (Mac line L02 E04 S01-13, 2026-12-09: she stayed "kneeling" while 伏在豁口上 and
#: the prompt said "kneeling, Lying prone over the gap"); 起伏 / 埋伏 / 潜伏 are not a posture (:data:`NOT_PRONE`)
POSTURE_WORDS = (("坐", "seated"), ("站", "standing"), ("立", "standing"), ("跪", "kneeling"), ("躺", "lying"),
                 ("伏", "lying"), ("趴", "lying"), ("蹲", "crouching"), ("倚", "leaning"), ("靠", "leaning"))
NOT_PRONE = re.compile(r"[起埋潜]伏")
#: ENGLISH_LEDGER_V1: the posture a where / ``姿=`` value written in English states (its first clause)
POSTURE_WORD_EN = re.compile(r"\b(?:(?P<standing>standing|stands)|(?P<seated>seated|sitting|sits)|(?P<kneeling>kneeling|"
                             r"kneels?)|(?P<lying>lying|lies)|(?P<crouching>crouching|crouche?s?|squatting|squats?))\b", re.I)
#: ... and a value that also says where (standing at the counter / seated in the chair across from her)
PLACE_EN = re.compile(r"\b(?:at|in|on|by|beside|behind|across|near|next to|against|opposite|between|under)\b", re.I)
POSTURE_EN = {"seated": "seated", "standing": "standing", "kneeling": "kneeling", "lying": "lying down",
              "crouching": "crouching", "leaning": "leaning"}
POSTURE_STAY_EN = {"seated": "stays seated", "standing": "stays standing", "kneeling": "stays kneeling",
                   "lying": "stays lying down", "crouching": "stays crouching", "leaning": "keeps leaning"}
#: someone arriving on screen (the screenplay lexicon's entrance words + steps / doors)
ENTRANCE = re.compile(r"走进|进门|进来|闯进|赶到|走下|走入|下到|推门|掀帘|踏进|跨进|从[^，。；]{0,8}(?:走|下|进)|"
                      # ENGLISH_LEDGER_V1: "Miri walks in from the kitchen" was no entrance ("Everyday finds" E03)
                      r"(?i:\b(?:walks?|comes?|steps?|runs?|rushes|hurries|strides?|slips?|bursts?) (?:back )?(?:in|into|through)\b|\benters\b)")
HAND_ZH = {"左手": "left", "右手": "right", "双手": "both", "两手": "both", "左": "left", "右": "right"}
HAND_EN = {"left": "left hand", "right": "right hand", "both": "both hands"}
#: a hand without a side: 「@陈七.手」 / 「@陈七.掌心」 is held by that person, the hand is left to the ledger
ANY_HAND = {"手", "手里", "手中", "手上", "掌心", "掌中", "掌里", "手心"}
#: a scene with this many people needs @站位; the share of shots without @接 that triggers the writer feedback
FLOW_MISSING_SHARE = 1 / 3
RESPONSE_MISSING_SHARE = 1 / 3
SET_KEYS = {"门", "出口", "入口", "案", "案上", "桌", "桌上", "窗", "床", "set", "door"}
#: STATE_LEDGER (owner review of the E20 demo, 2026-11-30): a set item's state word after "·"
#: (``门=石阶顶上的木门·关``); a door / window without one is closed by default
SET_STATES = {"开": "open", "开着": "open", "敞开": "open", "关": "closed", "关着": "closed", "掩着": "closed",
              "半开": "half open", "虚掩": "half open", "敞着": "open", "大开": "open", "大敞": "open", "洞开": "open"}
SET_STATES_ZH = {"open": "开着", "closed": "关着", "half open": "半开"}
#: SET_STATE_WORD_V1 (焚骨宴 E11-S02, 2026-12-13): 「门=正院堂门·全开」 was not in :data:`SET_STATES`, fell through to the
#: default and the contract said the hall doors were closed while the description said fully open.  A ·-part that is
#: only a degree word + 开 / 关 / 闭 (全开 / 都开着 / 四敞 / 紧闭 / 关严了) is the state word too.
SET_STATE_WORD = (
    (re.compile(r"^(?:全|都|全都|已|已经|大|四|洞|两扇|门扇|整扇)?(?:半)(?:开|敞|掩)(?:着|了)?$"), "half open"),
    (re.compile(r"^(?:全|都|全都|已|已经|大|四|洞|两扇|门扇|整扇)?(?:敞|打)?(?:开|敞)(?:着|了|着的)?$"), "open"),
    (re.compile(r"^(?:全|都|全都|已|已经|紧|两扇|门扇|整扇)?(?:关|闭|合|掩|锁)(?:着|了|紧|死|严|上)?(?:了|着)?$"), "closed"),
)


def set_state_word(part: str) -> str:
    """The state a single ·-part names (开着 / 全开 / 紧闭), else ''."""
    part = str(part or "").strip()
    if part in SET_STATES:
        return SET_STATES[part]
    return next((state for pattern, state in SET_STATE_WORD if pattern.match(part)), "")
#: a door held ajar, said inside the description instead of ending a clause (Mac line L03 E03 2026-12-09:
#: 「服务门被砖头顶着，开着一条缝，门缝外透进夜里的冷光」 fell back to "closed" and every keyframe read "...冷光关着")
AJAR_CLAUSE = re.compile(r"(?:开|留|露|敞)\s*(?:着|了)?\s*一?\s*(?:条|道|丝)\s*(?:窄|细)?缝|半开|半掩|虚掩")
#: a door forced open in an action beat (Mac line L03 E02 2026-12-08: 「Crusher 用左肩撞开会议室的门」 kept the door
#: "closed" for the whole chunk while the shot opened it)
DOOR_OPEN = re.compile(r"(?:推|撞|踹|踢|拉|顶|撬|砸)开[^，。；]{0,6}门|推门|开门|破门|踹门|撞门|"
                       r"门被[^，。；]{0,4}(?:推|撞|踹|踢|拉|顶)开|门开了|门[^，。；]{0,3}打开")
DOOR_CLOSE = re.compile(r"关上[^，。；]{0,4}门|关门|带上门|门[^，。；]{0,3}关上|掩上门")
#: SET_STATE_FROM_ACTION_V1 (焚骨宴 E10-S01-07, 2026-12-12): 「出=门板合拢，木闩正被她往里推」 / 「做=她笑着关门」 /
#: 「收=闩落死」 left the gate "open" at START and END and the H3 prompt said "the door stays open" while she closed
#: and bolted it.  Every set item (门 / 窗 / 帘 / 盖 / 柜 / 箱 / 匣) takes its state from what the shot's own entry,
#: action, performance business (做 / 收) and exit do to it -- the last change wins, from the moment it happens.
SET_NOUNS = ("门", "窗", "帘", "盖", "柜", "箱", "匣")


def _set_change_patterns(noun: str) -> tuple[re.Pattern[str], re.Pattern[str]]:
    n = re.escape(noun)
    opened = (rf"(?:推|撞|踹|踢|拉|顶|撬|砸|掀|揭|打|敞)开[^，。；]{{0,6}}{n}|{n}[板扇页]?[^，。；]{{0,4}}(?:推开|拉开|打开|"
              rf"敞开|掀开|揭开|被[^，。；]{{0,4}}(?:推|撞|踹|踢|拉|顶|掀)开|开了)|开{n}|推{n}|破{n}|踹{n}|撞{n}|掀{n}")
    closed = (rf"(?:关|合|掩|带|阖|拉|锁|盖)上[^，。；]{{0,4}}{n}|关{n}|锁{n}|掩{n}|阖{n}|"
              rf"{n}[板扇页帘]?[^，。；]{{0,4}}(?:关上|合上|合拢|合死|关死|关紧|关严|阖上|掩上|掩死|锁上|锁死|盖上|拉上|落下|带上|带死)")
    if noun == "门":  # a bolt / latch is the door's: 落闩 / 闩落死 / 插上门闩 close it, 拔闩 / 拉开门闩 open it
        closed += r"|(?:落|上|插上|插好|推上)[^，。；]{0,2}闩|闩[^，。；]{0,3}(?:落|插|推)[死好上到]|木闩[^，。；]{0,6}推"
        opened += r"|(?:拔|抽|拉开|拉下|卸)[^，。；]{0,2}闩"
    return re.compile(opened), re.compile(closed)


_SET_CHANGE = {noun: _set_change_patterns(noun) for noun in SET_NOUNS}
#: doors that are not the room's door (a cabinet / cart / cage door is its own set item or prop)
OTHER_DOORS = "柜箱橱车笼轿"


def _ajar(noun: str) -> re.Pattern[str]:
    """The item left ajar (门半掩着 / 窗虚掩 / 门留了一道缝) -- the last thing said about it."""
    n = re.escape(noun)
    return re.compile(rf"{n}[板扇页]?[^，。；]{{0,3}}(?:半掩|虚掩|半开|留[^，。；]{{0,3}}缝|开着一[条道]缝)|"
                      rf"{n}[板扇页]?[^，。；]{{0,4}}(?:(?:推|拉|打)开|(?:带|掩|关|合)上?)了?(?:一半|半扇|一条缝|一道缝)")


def set_change(texts: Iterable[str], key: str) -> str:
    """SET_STATE_FROM_ACTION_V1: 'open' / 'closed' when ``texts`` (in story order) change the set item ``key`` (its
    noun: 门 / 窗 / 帘 / 盖 / 柜 / 箱 / 匣, or a door), the last change winning; '' when nothing touches it."""
    noun = next((n for n in SET_NOUNS if n in str(key or "")), "门" if "door" in str(key or "").lower() else "")
    if not noun:
        return ""
    opened, closed = _SET_CHANGE[noun]
    last, at = "", -1
    blob = "\n".join(str(t or "") for t in texts)
    if noun == "门" and not any(c in str(key or "") for c in OTHER_DOORS):
        blob = re.sub(f"[{OTHER_DOORS}]门", "\0\0", blob)  # 柜门 / 车门 are not the room's door
    for state, pattern in (("open", opened), ("closed", closed), ("half open", _ajar(noun))):
        for m in pattern.finditer(blob):
            if m.start() >= at:
                last, at = state, m.start()
    return last
#: an entry action that has the prop in the person's hands at the first frame (塞 / 握 / 举 …), not one reaching for it
HANDLING = re.compile(r"塞|握着|握住|拿着|拿起|举着|举起|攥|捧着|翻过|收进|夹着|抱着|揣|按着")
GAZE_SPLIT = re.compile(r"\s*[;；,，]\s*")
PROP_KEYS = {"物", "道具", "props"}
#: PRESENCE_V1 (Mac test line L01 E01 S02, 2026-12-08: 商余烬 collapsed into a small black dragon -- `姿=商余烬=倒地
#: （原形）` -- and the next three shots still framed the man, backfilled him as 凌瑶's over-the-shoulder listener and
#: kept him "walking away"; the keyframe drew the man AND the dragon).  A `姿=` value can end a character's presence
#: in the scene: from the NEXT shot on his human form is gone (exit / transformed) or present but inert (dead /
#: carried: in frame only when an action names him, never a listener).  The change shot itself still shows it.
#: Order matters: 恢复人形 is a return, 恢复原形 / 不再是人形 a transformation.
PRESENCE_BACK_FORM = re.compile(r"(?:恢复|化回|变回)(?:成)?人形")
PRESENCE_STATES = (
    ("transformed", re.compile(r"原形|兽形|本体|不再是人形|化形|化为|化成|化作|变成|变身|化身")),
    # 「已在画面左外」 / 「在画外」 (Mac line L01 E02 2026-12-09: the fled 白桃帝姬 was still the addressee of the last line)
    ("exit", re.compile(r"离场|退场|下场|出画|离开|走远|走出画|不在场|消失|画外|画面[左右上下]?外|镜头外")),
    ("dead", re.compile(r"^死$|死了|已死|死去|身亡|断气|咽气|毙命|尸体")),
    ("carried", re.compile(r"被[^，。；;]{0,4}(?:抱|背|扛|拎|提|抬|拖|收|揣)")),
    ("present", re.compile(r"入场|回来|回到|返回|重新出现|在场")),
)
#: a bare posture word (站 / 坐着 / 起身): it changes the posture, the @站位 position stays
BARE_POSTURE = re.compile(r"[站坐立跪躺蹲倚靠走跑][着立下起]?|起身|站起|坐下|跪下|躺下|"
                          r"(?i:stand(?:s|ing)?(?: up)?|sit(?:s|ting)?(?: down)?|seated|kneel(?:s|ing)?(?: down)?|"
                          r"crouch(?:es|ing)?|lying(?: down)?)")
#: a set value that says there is no such item (门=-（露天荒原） / 门=无)
NO_SET_ITEM = re.compile(r"^(?:[-—–－]|无|没有|none\b)", re.I)
#: the ground is never "empty" in the ledger (a creature moving from 地面 to 碎石地 left nothing behind)
GROUND = re.compile(r"地面|地上|地下|碎石地|泥地|草地")
#: a CAST_PROPS ``hand`` that is a place, not a hand (the creature lying on the ground, a box on the table)
PLACE_HAND = re.compile(r"地面|地上|桌上|案上|床上|架上|墙上|台上|水中|空中|[^手袖腰怀]{1,4}上")
#: states in which the character's human form is not in the scene (dropped from cast, presence, listeners)
PRESENCE_GONE = {"transformed", "exit"}
#: states in which the character is in the scene but never a listener / addressee (a body, someone being carried)
PRESENCE_INERT = {"dead", "carried"}
#: an addressee / listener that is not a person: speaking to oneself, to nobody
SELF_ADDRESS = re.compile(r"自己|自语|自言自语|独白|无人|没人|空气")


#: PROP_HANDOVER_V1 (Mac line L02 E01, owner review 2026-12-08 「道具连贯错误很多」): a ``物=`` that puts a prop in a
#: new person's hand with no hand-over in the action text made it teleport -- 洛鸣's 佩剑 ended in 苏然's left hand
#: (she raised "a sword" while he still held his), then in 陆惊野's right hand (he drew his own).  The walk now infers
#: the source: an explicit take / give in the text is a hand-over the prompt shows; the new holder's own prop of the
#: same kind is what the writer meant; a draw (抽剑 / 拔刀) is the drawer's own weapon; anything else is shown as a
#: hand-over and sent to the writer once (``PROP_HANDOVER_UNEXPLAINED``, the existing CONTINUITY revision).  A held
#: prop the action throws down lies on the ground; two props never share one hand.
TRANSFER = re.compile(r"递|交给|交到|交还|塞给|塞进[^，。；]{0,4}手|扔给|抛给|丢给|夺|抢过|抢下|接过|接住|拿过|拿走|"
                      r"捡起|拾起|抄起|抽走|缴|落在[^，。；]{0,4}手里|落到[^，。；]{0,4}手里|落进[^，。；]{0,4}手|"
                      r"(?i:\b(?:hands? (?:over|him|her)|pass(?:es)?|gives?|takes?|grabs?|snatch(?:es)?|catch(?:es)?|"
                      r"picks? up)\b)")
DRAW = re.compile(r"(?:抽|拔|亮出|掣)出?(?:腰间的?|身后的?|鞘中的?|背上的?)?(?P<head>匕首|短刀|剑|刀|枪|鞭)")
DROP_VERBS = "掷|扔|丢|抛|摔|弃|甩"
#: the noun a prop is called by in action text (长弓 -> 弓, 玉骨扇 -> 扇, 佩剑 -> 剑)
HEAD_NOUNS = ("匕首", "令牌", "短刀", "剑", "刀", "弓", "箭", "扇", "枪", "鞭", "杖", "棍", "盾", "镜", "印", "信",
              "杯", "碗", "包", "伞", "笛", "绳")
HEAD_EN = {"匕首": "dagger", "短刀": "short blade", "剑": "sword", "刀": "saber", "枪": "spear", "鞭": "whip"}
BLADE = re.compile(r"剑|刀|匕|刃")
#: hands a holder has (a "both" prop takes the two)
HANDS = ("right", "left")


def head_noun(name: str) -> str:
    name = _clean(name)
    return next((h for h in HEAD_NOUNS if h in name), name)


def prop_kind(row: dict[str, Any]) -> str:
    """'blade' for any sword / saber / dagger (one is what the writer means by another), else the head noun."""
    name = _clean(row.get("name"))
    return "blade" if BLADE.search(name) else head_noun(name)


# =========================================================================== parsing
def _clean(value: Any) -> str:
    return " ".join(str(value if value is not None else "").split())


def _pairs(body: str) -> list[tuple[str, str]]:
    out = []
    for part in re.split(r"\s*[|｜]\s*", str(body or "").strip()):
        key, sep, value = part.partition("=")
        if not sep:
            key, sep, value = part.partition("＝")
        if sep and key.strip() and value.strip():
            out.append((key.strip(), _clean(value)))
    return out


def parse_prop_states(text: str) -> list[dict[str, str]]:
    """``铜镜@阿拾.左手;户籍卷@案上`` -> [{name, holder (a label), hand, place}] (holder or place)."""
    rows = []
    for part in re.split(r"\s*[;；、，,]\s*", str(text or "").strip()):
        name, sep, where = part.partition("@")
        name, where = name.strip(), where.strip()
        if not name:
            continue
        row = {"name": name, "holder": "", "hand": "", "place": ""}
        if sep and where:
            who, dot, hand = where.partition(".")
            if dot and HAND_ZH.get(hand.strip()) is not None:
                row.update(holder=who.strip(), hand=HAND_ZH[hand.strip()])
            elif dot and who.strip() and hand.strip() in ANY_HAND:
                # PROP_IN_HAND_V1 (焚骨宴 E12-S02): 「暴病处置纸@陈七.手」 / 「药布@陈七.掌心」 is held (either hand), not
                # a place -- the prompt said "the paper in Chen Qi's hand" and "Chen Qi's hands are empty" at once
                row.update(holder=who.strip(), hand="")
            elif HAND_ZH.get(where[-2:]) and len(where) > 2 and not dot:
                row.update(holder=where[:-2], hand=HAND_ZH[where[-2:]])
            else:
                row["place"] = where
        rows.append(row)
    return rows


#: 靠 as a place word, not a lean: 靠门 / 靠窗 / 最靠里 / 靠近 = near the door, by the window, innermost (焚骨宴 E02
#: 2026-12-05: 「众人身后靠门」 became "Ashi stays leaning" for a chunk in which she walks to the bed)
NEAR_NOT_LEAN = re.compile(r"靠(?!着|在|墙|柱|椅背|枕|引枕|门框|榻背|床头)")


def posture_of(text: str) -> str:
    """The posture word that comes FIRST in the head of ``text`` (半跪转半立 is kneeling, not standing: the list order
    used to win, Mac line L01 E01 VU-007)."""
    text = str(text or "")
    head = NOT_PRONE.sub("\0\0", text[:6])
    best, at = "", len(head) + 1
    for word, posture in POSTURE_WORDS:
        if word in ("倚", "靠"):
            continue  # a lean qualifies the body posture (靠墙坐地 is seated); it is the posture only on its own
        i = head.find(word)
        if 0 <= i < at:
            best, at = posture, i
    if best:
        return best
    for word, posture in POSTURE_WORDS:
        if word == "靠" and not NEAR_NOT_LEAN.sub("", head).count("靠"):
            continue
        if word in ("倚", "靠") and word in head:
            return posture
    m = POSTURE_WORD_EN.search(re.split(r"[,;，；]", text)[0])
    return m.lastgroup if m else ""


#: 「半跪转半立」 / 「坐转站」: a posture-to-posture transition written with 转 (not 转身 / 转向)
_TURN_TRANSITION = re.compile(r"(?<=[坐站立跪躺蹲])转(?=半?[坐站立跪躺蹲起])")


def transition_parts(value: str) -> tuple[str, str] | None:
    """(first, last) of a ``姿=`` transition: A→B, or A转B between two posture words; None otherwise."""
    value = str(value or "")
    if "→" in value:
        parts = value.split("→")
        return parts[0].strip(), parts[-1].strip()
    m = _TURN_TRANSITION.search(value)
    if m:
        return value[:m.start()].strip(), value[m.end():].strip()
    return None


#: a where clause that says what a hand holds (手机在左手 / 左手拿杯 / 枪在右手朝下): the prop ledger (物=) owns it
HELD_CLAUSE = re.compile(r"在[左右双两]?手|[左右双两]手(?:里|中)?(?:拿|握|攥|端|提|拎|捏|抓)|"
                         # HELD_POSE_NOT_WHERE_V1 (焚骨宴 E12-S02-02): 「随即把纸攥紧」 became 陈七's where for the rest
                         # of the scene, after the paper had gone to 阿拾 -- gripping a thing is the prop ledger's
                         r"把[^，,；;]{1,8}(?:攥|捏|握|抓|拿|端|提|拎)[紧住着好起稳]")
POSTURE_ZH = {"seated": "坐", "standing": "站", "kneeling": "跪", "lying": "躺", "crouching": "蹲"}


def where_without_held(where: str) -> str:
    """POSTURE_START_V1 (Mac line L03 E01 S03): 「站在桌尾，手机在左手」 kept the phone in her hand for the whole scene
    after the ledger had put it on the floor -- what a hand holds is the prop ledger's, never the where's."""
    parts = [c.strip() for c in re.split(r"[，,；;]", str(where or "")) if c.strip()]
    kept = [c for c in parts if not HELD_CLAUSE.search(c)]
    return "，".join(kept) if kept and len(kept) < len(parts) else str(where or "")


def where_in_posture(where: str, posture: str, value: str) -> str:
    """The where restated in a new posture: the posture word that opens it (with its 单膝 / 双膝 / 半 modifier) is
    replaced by the writer's short posture value, else that posture's own word (站在桌尾 + 蹲 -> 蹲在桌尾; 单膝跪在
    碎石圈中央 + 半立 -> 半立在碎石圈中央); without one, the writer's value is the new where."""
    where = str(where or "")
    old = posture_of(where)
    en = POSTURE_WORD_EN.search(re.split(r"[,;，；]", where)[0])
    if en and not re.search(r"[\u4e00-\u9fff]", where):  # ENGLISH_LEDGER_V1: standing at the table -> seated at the table
        if len(str(value or "").split()) > 1 and posture_of(value) == posture:
            return str(value).strip()
        return f"{where[:en.start()]}{POSTURE_EN.get(posture, '')}{where[en.end():]}".strip()
    zh_old = POSTURE_ZH.get(old, "")
    head = re.split(r"[，,；;]", where)[0].strip()
    value = str(value or "").strip()
    word = value if value and len(value) <= 3 and posture_of(value) == posture else POSTURE_ZH.get(posture, "")
    if zh_old and word:
        m = re.search(r"(?:单膝|双膝|半)?" + zh_old, head[:8])
        if m:
            return head[:m.start()] + word + head[m.end():]
    return value

#: WHERE_FOLLOWS_MOVE_V1 (Mac line L03 E02, 2026-12-08: Crusher stayed "outside the door, stepping across the
#: threshold" after he had come in; Alessandro stayed "seated behind her chair" after he slid down the wall): a 姿=
#: value that itself puts the person somewhere new replaces the old position -- it is never glued onto it
RELOCATES = re.compile(r"走进|进门|进来|闯进|跨进|踏进|走到|走向|走出|退到|退开|退至|来到|回到|坐到|离开|出门|"
                       r"冲向|冲到|冲出|扑向|扑到|扑上|翻上|翻过|跃上|跳上|滚到|撞进|撞墙|撞上|撞在|贴着?墙|靠墙|墙根|"
                       r"滑坐|滑到|滑倒|倒在|倒地|摔在|摔到|跌坐|跌到|压在|趴在|伏在|到地|上到|下到|"
                       r"爬上|爬到|爬进|蜷在|蜷进|缩进|钻进|跨下|走下|迈下|跳下")


def relocation_clause(text: str, name: str, others: Iterable[str]) -> str:
    """WHERE_FOLLOWS_ACTION_V1: the last clause of an action sentence whose subject is ``name`` (the sentence opens
    with the name or 他 / 她) that puts the body somewhere new (她撑着车沿爬上板车，蜷在篮边 -> 蜷在篮边); '' when none
    does.  A clause that moves a thing (把…), names somebody else, or a sentence led by another subject (门缝里那只手…
    / 四个浓墨字压在纸的下半) never counts."""
    found = ""
    others = [o for o in others if o]
    for sentence in re.split(r"[。；;！!？?]", str(text or "")):
        sentence = sentence.strip()
        if not name or not (sentence.startswith(name) or re.match(r"(?:他|她)(?!们)", sentence)):
            continue
        for clause in re.split(r"[，,]", sentence):
            clause = clause.strip()
            if clause.startswith(name):
                clause = clause[len(name):]
            clause = re.sub(r"^(?:他|她|随即|又|再|便|就|然后|接着)+", "", clause).strip()
            if not clause or "把" in clause or any(o in clause for o in others):
                continue
            if RELOCATES.search(clause) and not REACTION_NOT_BODY.search(clause):
                found = clause
    return found


def places_en(value: str) -> bool:
    """ENGLISH_LEDGER_V1: a ``姿=`` value that says posture and place in English (standing at the counter)."""
    value = str(value or "")
    m = POSTURE_WORD_EN.search(re.split(r"[,;，；]", value)[0])
    return bool(m and PLACE_EN.search(value[m.end():]))


def relocates(value: str) -> bool:
    """The 姿= value names a new place (跨进门坎 / 撞墙滑坐 / 压在长桌面上), not only a posture."""
    return bool(RELOCATES.search(str(value or "")))


#: ATTRIBUTIVE_POSTURE_V1 (焚骨宴 E11-S02, 2026-12-13): 「刘嬷嬷……转过头来看着跪在堂心的阿拾」 made 刘嬷嬷 kneel -- the
#: posture verb there describes 阿拾 (a 的-clause in front of her name), not the action's subject
_ATTR_POSTURE = re.compile(r"(?:起身|站起|跪|坐|站|立|躺|倒|蹲)[下倒在到回着]?[^，。；;、的]{0,10}的")


#: steps away from the old place (起身往前走了两步 / 上前 / 迈步): the old where is gone, the action line says where
_STEPS = re.compile(r"走|迈|上前|跨|挪步|移步|过去|过来")


_CLAUSE_LEAD = re.compile(r"^(?:然后|随后|接着|于是|同时|这时|再|又|也)")


def posture_actor(text: str, pattern: "re.Pattern[str]", resolve: Callable[[str], Any], default: str) -> str:
    """POSTURE_NAMED_ACTOR_V1 (ROAN order E01-S02-01, 2026-12-23): who takes the posture ``pattern`` names -- the person a
    clause opens with (Chinese drops a repeated subject, so it carries to the next clause), else ``default`` (the
    shot's subject).  「领班抬手指向走廊左侧的长椅，尼拉走过去坐下」 seated The Lead, the subject, for the rest of the scene."""
    current = default
    for clause in re.split(r"[，,；;。！？!?]", str(text or "")):
        head = _CLAUSE_LEAD.sub("", clause.strip())
        for size in range(min(8, len(head)), 0, -1):
            try:
                cid = resolve(head[:size])
            except Exception:  # noqa: BLE001
                cid = None
            if cid:
                current = cid
                break
        if pattern.search(clause):
            return current
    return default


def own_posture_text(text: str, names: Iterable[str]) -> str:
    """``text`` without posture clauses that modify somebody else's name (「跪在堂心的阿拾」 -> 「阿拾」)."""
    text = str(text or "")
    names = sorted({n for n in names if n}, key=len, reverse=True)
    if not names or "的" not in text:
        return text
    alt = "|".join(re.escape(n) for n in names)
    return re.sub(rf"{_ATTR_POSTURE.pattern}(?=(?:{alt}))", "", text)


def declared_posture(value: str) -> str:
    """The posture a ``姿=`` value states: a posture word (站 / 坐着), else a posture-change verb (起身走到门边)."""
    found = posture_of(value)
    if found:
        return found
    return next((posture for pattern, posture in POSTURE_CHANGE if pattern.search(str(value or ""))), "")


def posture_verb(value: str) -> bool:
    """A 姿= value that itself narrates the change (起身走到门边 / 坐下 / 倒在地上)."""
    return any(pattern.search(str(value or "")) for pattern, _p in POSTURE_CHANGE)


#: REACTION_POSE_V1 (Mac line L02 E04 S01-12/13, 2026-12-09): a listener reaction 「[陆惊野 反应：剑尖垂下压住石阶上的
#: 玉骨扇，抬头盯住豁口上的她]」 never reached the ledger -- he stayed 「跃步下劈」 from three shots earlier into the
#: next unit and S5 semantic review blocked.  A reaction clause that moves the body (posture / place / what a hand
#: does with a prop) is that person's new carried pose, like an action line; a look, a feeling or a fidget is not.
REACTION_BODY = re.compile(r"后退|退[开到至回]|踉跄|转过身|侧过身|弯下腰|直起身|单膝跪|跪[地倒下在]|蹲[下在]|坐[下在到回倒]|"
                           r"躺[下在]|倒[下在地]|站起|起身|(?:压|按|抵|踩|踏|捂|扶|撑|护|抓|攥|握|搂|抱|拽|揪|夹|顶)[住着紧]|"
                           r"举起|垂下|收[剑刀扇枪]")
#: a clause that looks (眼睛没离开门口 / 目光追住鬼面) or negates (没坐) states no new pose; nor does one where an object or a
#: body part leaves / moves off something (Mac line L02 E01: 「箭尖终于离开墙根」 became 陆惊野's pose)
REACTION_NOT_BODY = re.compile(r"眼|目光|视线|盯|看|望|瞪|瞥|没|不|未|别|"
                               r"离开|离了|移开|挪开|抬离|移离|脱离|撤离|抽离|拿开|松离")


#: REACTION_PROP_SUBJECT_V1 (The Ransom of Red Chief E01 S01-07, 2026-12-15): 「[比尔 反应：把手从萨姆手腕上抽回，帽子从膝头
#: 滑到地上]」 -- the second clause's subject is the hat, yet it became Bill's place ("Bill Driscoll is standing, on
#: the ground after sliding from his knees").  A clause whose own subject is an object that moves by itself (滑 / 掉 /
#: 落 / 滚 / 飘 / 飞 / 摔 + 到 / 在 / 下 / 进 / 出 / 了) is that object's move, never the reactor's pose; a body subject
#: (整个人 / 身子 / 膝盖 ...) or a clause led by the reactor still is.
_PROP_MOVE = re.compile(r"^(?P<subj>[^，,；;。把将被]{1,10}?)(?:从[^，,；;。]{0,12})?(?:滑|掉|落|滚|飘|飞|摔|跌)"
                        r"(?:到|在|下|落|进|出|了|回)")
_BODY_SUBJECT = re.compile(r"^(?:他|她|自己|整个人|人|身子|身体|上身|身形|膝|腿|脚|屁股|后背|背|肩|头|手|胳膊|臂)")


def prop_moves_itself(clause: str) -> bool:
    """REACTION_PROP_SUBJECT_V1: 「帽子从膝头滑到地上」 / 「扇子掉在地上」 -> True; 「整个人从椅子上滑到地上」 -> False."""
    m = _PROP_MOVE.match(str(clause or "").strip())
    return bool(m) and not _BODY_SUBJECT.match(m.group("subj"))


def reaction_pose(text: str, names: Iterable[str] = ()) -> str:
    """REACTION_POSE_V1: the clauses of a reaction that move the body (``剑尖垂下压住石阶上的玉骨扇``), joined, the
    reactor's own name taken off; '' when it only looks / feels / fidgets (``眼睛追住她的扇骨``, ``右腕一麻``,
    ``把扇子在手心里转了半圈``) or is a sound note in brackets."""
    text = re.sub(r"[（(][^）)]*[）)]", "", str(text or ""))
    kept: list[str] = []
    heads = sorted({w for n in names if n for w in (n, n.split(" ")[0])}, key=len, reverse=True) + ["他", "她"]
    for clause in re.split(r"[，,；;。]", text):
        clause = clause.strip()
        led_by_reactor = False
        for name in heads:
            if clause.startswith(name):
                clause = clause[len(name):].lstrip(" 的")
                led_by_reactor = True
                break
        if clause and not led_by_reactor and prop_moves_itself(clause):
            continue  # REACTION_PROP_SUBJECT_V1: the hat slides, Bill does not
        if clause and not REACTION_NOT_BODY.search(clause) and not HELD_CLAUSE.search(clause) \
                and (REACTION_BODY.search(clause) or relocates(clause)):
            kept.append(clause)
    return "，".join(kept)


def reaction_where(old_where: str, value: str, posture: str) -> str:
    """REACTION_POSE_V1: the where after a reaction pose -- a new place replaces it; otherwise the position clause
    stays and the stale pose after it is replaced (画面右侧，跃步下劈 + 剑尖垂下压住扇 -> 画面右侧，剑尖垂下压住扇);
    a one-clause where that is itself a place (单膝跪在碎石圈中央) keeps it; a bare old pose (跃步下劈) is replaced."""
    clauses = [c.strip() for c in re.split(r"[，,；;]", str(old_where or "")) if c.strip()]
    if relocates(value) or not clauses:
        return value
    if posture and posture_of(clauses[0]) and posture_of(clauses[0]) != posture:
        clauses[0] = where_in_posture(clauses[0], posture, value) or clauses[0]  # 站在桌尾 + 单膝跪下 -> 跪在桌尾
    if len(clauses) >= 2 or "在" in clauses[0] or "画面" in clauses[0]:
        return f"{clauses[0]}，{value}"
    return value


def parse_blocking(body: str) -> dict[str, Any]:
    """``@站位`` body -> {people: {label: text}, props: [...], set: {key: text}}."""
    out: dict[str, Any] = {"people": {}, "props": [], "set": {}}
    for key, value in _pairs(body):
        if key in PROP_KEYS:
            out["props"].extend(parse_prop_states(value))
        elif key in _take.SIDE_KEYS:  # STEADY_TAKE_V1: 侧=Lead:左;Len:右
            out["sides"] = value
        elif key in SET_KEYS:
            # SEVERAL_SET_ITEMS_V1: 门=sunroom door·开;porch door·关 is two doors, each with its own state -- as one
            # item all of them were "closed"
            items = [x.strip() for x in re.split(r"[;；]", value) if x.strip()]
            if len(items) > 1 and all(re.search(r"[·•]", x) for x in items):
                out["set"].update({re.split(r"\s*[·•]\s*", x)[0]: x for x in items})
            else:
                out["set"][key] = value
        else:
            out["people"][key] = value
    return out


FLOW_KEYS = {"应": "answer", "答": "answer", "answer": "answer", "入": "in", "进": "in", "in": "in",
             "出": "out", "out": "out", "物": "props", "道具": "props", "props": "props",
             "姿": "posture", "posture": "posture", "看": "gaze", "视线": "gaze", "gaze": "gaze",
             "景": "set", "set": "set", **{k: "sides" for k in _take.SIDE_KEYS}}
KEY_KEYS = {"看见": "seen", "看到": "seen", "见": "seen", "seen": "seen", "谁": "who", "who": "who",
            "反应": "reaction", "reaction": "reaction", "物": "prop", "prop": "prop"}


def parse_flow(body: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in _pairs(body):
        field = FLOW_KEYS.get(key) or FLOW_KEYS.get(key.lower())
        if field:
            out[field] = "；".join(x for x in (out.get(field), value) if x)
    return out


def presence_of(value: str) -> str:
    """The presence state a ``姿=`` value declares (``transformed`` / ``exit`` / ``dead`` / ``carried`` /
    ``present``), else '' (an ordinary posture: 站 / 坐 / 弯腰)."""
    value = _clean(value)
    if not value:
        return ""
    if PRESENCE_BACK_FORM.search(value):
        return "present"
    for state, pattern in PRESENCE_STATES:
        if pattern.search(value):
            return state
    return ""


def posture_pairs(text: str, resolve: Callable[[str], str]) -> list[tuple[str, str]]:
    """``姿=凌瑶=侧身;商余烬=倒地（原形）`` (the flow's posture field) -> [(character id, value)]."""
    out: list[tuple[str, str]] = []
    # an English value keeps its own commas (standing at the table, across from her); "a=x, b=y" is still two people
    for part in re.split(r"\s*(?:[;；，]|,(?! [a-z][^=;；，,]*(?:[,;；，]|$)))\s*", str(text or "")):
        who, sep, value = part.partition("=")
        if not sep:
            who, sep, value = part.partition("：")
        cid = resolve(who.strip()) if sep else ""
        if cid and _clean(value):
            out.append((cid, _clean(value)))
    return out


def presence_timeline(shots: list[dict[str, Any]], resolve: Callable[[str], str],
                      offscreen: Callable[[str], bool] | None = None,
                      exit_action: Callable[[dict[str, Any]], bool] | None = None) -> list[dict[str, dict[str, str]]]:
    """PRESENCE_V1: for each shot, ``{character id: {state, value, since}}`` of everyone whose presence changed
    BEFORE that shot (a change written on shot i applies from shot i + 1; ``present`` clears it).  An on-screen
    line by a character who had exited brings him back (he walked in again).  ``exit_action`` (action row -> bool): an
    action line whose subject runs off (「抱着右肩往广场左侧外跑」, Mac line L01 E02 2026-12-09 -- 白桃 fled and was
    still framed in four later shots) is an exit too; a later action of his own brings him back."""
    states: dict[str, dict[str, str]] = {}
    out: list[dict[str, dict[str, str]]] = []
    for index, sh in enumerate(shots):
        speaker = sh.get("speaker") or ""
        if sh.get("kind") == "dialogue" and (states.get(speaker) or {}).get("state") == "exit" \
                and not (offscreen and offscreen(sh.get("paren") or "")):
            states.pop(speaker, None)
        actions = [a for a in sh.get("actions") or [] if isinstance(a, dict) and a.get("subject")]
        if exit_action is not None:
            for a in actions:  # his own new move (not another exit) is a return
                if (states.get(a["subject"]) or {}).get("value") == ACTION_EXIT_VALUE and \
                        not exit_action(a):
                    states.pop(a["subject"], None)
        out.append({cid: dict(row) for cid, row in states.items()})
        posed = set()
        for cid, value in posture_pairs((sh.get("flow") or {}).get("posture", ""), resolve):
            posed.add(cid)
            state = presence_of(value)
            if state == "present":
                states.pop(cid, None)
            elif state:
                states[cid] = {"state": state, "value": value, "since": str(index)}
        if exit_action is not None:
            for a in actions:
                if a["subject"] not in posed and a["subject"] not in states and exit_action(a):
                    states[a["subject"]] = {"state": "exit", "value": ACTION_EXIT_VALUE, "since": str(index)}
    return out


#: the ``value`` of an exit read from an action line (not from a ``姿=`` field)
ACTION_EXIT_VALUE = "离场（动作）"


def gone_ids(states: dict[str, dict[str, str]]) -> set[str]:
    return {cid for cid, row in (states or {}).items() if row.get("state") in PRESENCE_GONE}


def inert_ids(states: dict[str, dict[str, str]]) -> set[str]:
    return {cid for cid, row in (states or {}).items() if row.get("state") in PRESENCE_INERT}


def parse_key(body: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in _pairs(body):
        field = KEY_KEYS.get(key) or KEY_KEYS.get(key.lower())
        if field:
            out[field] = value
    return out


# =========================================================================== key moment (before the shot loop)
def _tag_heads(shot: dict[str, Any]) -> set[str]:
    return {str(t).partition(":")[0] for t in shot.get("tags") or []}


def _fight_beat_shot(shot: dict[str, Any]) -> bool:
    """A silent shot whose action is a fight move (ACTION_BEATS_V1 COMBAT words: blows, spells, beast attacks)."""
    if shot.get("kind") != "silent" or not shot.get("actions"):
        return False
    try:
        import action_beats as _ab  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return False
    return bool(_ab.is_combat(_clean((shot.get("actions") or [{}])[-1].get("text"))))


def ensure_key_moment(shots: list[dict[str, Any]], scene: dict[str, Any], resolve: Callable[[str], str],
                      warnings: list[str]) -> list[dict[str, Any]]:
    """Guarantee the coverage of the scene's ``@关键`` moment on the grouped shots (in place; returns them).

    After the look (the shot the ``@关键`` follows): a point-of-view INSERT of the thing seen, then the seer's
    reaction -- a lead-in reaction on the seer's next line when that line follows the insert, else a dedicated
    ``#反应`` close-up.  Shots the writer already wrote there (an ``#插入`` / ``#反应`` silent shot) are kept."""
    i = 0
    while i < len(shots):
        sh = shots[i]
        key = sh.get("key")
        if not key or sh.get("key_done"):
            i += 1
            continue
        sh["key_done"] = True
        seer = resolve(key.get("who") or "") or sh.get("speaker") or ""
        if not seer:
            warnings.append(f"KEY_MOMENT_WHO_UNKNOWN:{scene['num']}")
            i += 1
            continue
        seen = _clean(key.get("seen"))
        nxt = shots[i + 1] if i + 1 < len(shots) else None
        if _fight_beat_shot(sh) and not (nxt is not None and nxt["kind"] == "silent" and "插入" in _tag_heads(nxt)):
            # KEY_IN_ACTION_V1 (Mac line L01 E02, 2026-12-09): a @关键 under a silent fight beat (the sword snapping on
            # the beast's scales) is the beat's own impact -- a POV insert plus a reaction close-up put 7 s of stills
            # inside the first 10 s of a 40 s action clip.  The seen thing becomes the beat's end state; the fight
            # goes on (no insert, no reaction shot).  A writer-authored #插入 after it is kept as written.
            act = (sh.get("actions") or [{}])[-1]
            if seen and seen not in _clean(act.get("text")):
                act["text"] = _clean(act.get("text")).rstrip("。；;，, ") + "；" + seen.rstrip("。") + "。"
            sh["key_moment"] = {"role": "IN_ACTION", "seer": seer, "seen": seen}
            warnings.append(f"KEY_MOMENT_FOLDED_INTO_ACTION:{scene['num']}")
            i += 1
            continue
        sh.setdefault("key_moment", {"role": "LOOK", "seer": seer})
        if nxt is not None and nxt["kind"] == "silent" and "插入" in _tag_heads(nxt):
            insert = nxt
        else:
            if not seen:
                warnings.append(f"KEY_MOMENT_UNSEEN:{scene['num']}")
                i += 1
                continue
            insert = {"kind": "silent", "actions": [{"kind": "action", "text": seen, "subject": seer, "tags": [],
                                                     "line_no": sh.get("line_no"), "key_insert": True}],
                      "reactions": [], "lead_in": [], "props": [], "visual": [], "tags": ["插入", "关键"],
                      "line_no": sh.get("line_no"), "synth": "KEY_INSERT"}
            shots.insert(i + 1, insert)
            warnings.append(f"KEY_MOMENT_INSERT_ADDED:{scene['num']}")
        insert["key_moment"] = {"role": "POV_INSERT", "seer": seer, "seen": seen, "prop": _clean(key.get("prop"))}
        reaction = _clean(key.get("reaction"))
        after = shots[i + 2] if i + 2 < len(shots) else None
        if after is not None and after["kind"] == "silent" and "反应" in _tag_heads(after):
            after["key_moment"] = {"role": "REACTION", "seer": seer}
        elif after is not None and after["kind"] == "dialogue" and after.get("speaker") == seer:
            if reaction and not after.get("lead_in"):
                after["lead_in"] = [{"kind": "reaction", "who_id": seer, "text": reaction, "tags": [],
                                     "line_no": after.get("line_no"), "key_reaction": True}]
            after["key_moment"] = {"role": "REACTION", "seer": seer}
        elif reaction:
            shots.insert(i + 2, {"kind": "silent", "actions": [{"kind": "action", "text": reaction, "subject": seer,
                                                                "tags": [], "line_no": sh.get("line_no")}],
                                 "reactions": [], "lead_in": [], "props": [], "visual": [], "tags": ["反应", "关键"],
                                 "line_no": sh.get("line_no"), "synth": "KEY_REACTION",
                                 "key_moment": {"role": "REACTION", "seer": seer}})
            warnings.append(f"KEY_MOMENT_REACTION_CLOSEUP_ADDED:{scene['num']}")
        else:
            warnings.append(f"KEY_MOMENT_NO_REACTION:{scene['num']}")
        i += 2
    return shots


# =========================================================================== PROP_HANDOVER_V1
def _owner_of(ctx: "Ctx", pid: str) -> str:
    owner = _clean(ctx.row(pid).get("owner"))
    return ctx.resolve(owner) or owner


def _sentences(text: str) -> list[str]:
    return [x for x in re.split(r"(?<=[。；;！!？?])", _clean(text)) if x.strip()]


def _actor_before(sentence: str, end: int, ctx: "Ctx", candidates: list[str]) -> str:
    """The candidate whose name comes last before ``end`` in ``sentence`` (the subject of that verb)."""
    best, at = "", -1
    for cid in candidates:
        name = ctx.name(cid)
        pos = sentence.rfind(name, 0, end) if name else -1
        if pos > at:
            best, at = cid, pos
    return best


def drawn_prop(ctx: "Ctx", holder: str, head: str) -> str:
    """The id of ``holder``'s own drawn weapon (registered row of his of that kind, else a derived one)."""
    for pid, row in ctx.prop_rows.items():
        if _owner_of(ctx, pid) == holder and prop_kind(row) == prop_kind({"name": head}):
            return pid
    pid = f"{holder}~DRAWN-{HEAD_EN.get(head, 'weapon').upper().replace(' ', '-')}"
    if pid not in ctx.derived:
        noun = HEAD_EN.get(head, "weapon")
        ctx.derived[pid] = {"id": pid, "name": f"{ctx.name(holder)}的{head}", "owner": holder, "hand": "",
                            "description": f"{ctx.name(holder)}自己的{head}",
                            "name_en": f"{noun} that belongs to {ctx.en_name(holder)}",
                            "description_en": f"{noun} that belongs to {ctx.en_name(holder)}, kept in the scabbard at "
                                              f"{ctx.en_name(holder)}'s waist until drawn",
                            "declared_in": "continuity_inferred"}
    return pid


def _free_hand(props: dict[str, dict[str, str]], holder: str, skip: str = "") -> str:
    used = set()
    for pid, state in props.items():
        if pid != skip and state.get("holder") == holder:
            used |= set(HANDS) if state.get("hand") == "both" else {state.get("hand") or ""}
    return next((h for h in HANDS if h not in used), "")


def infer_action_moves(ctx: "Ctx", props: dict[str, dict[str, str]], text: str, visible: list[str],
                       sid: str, warnings: list[str]) -> list[dict[str, str]]:
    """What the shot's own action does to held props: a throw-down puts it on the ground, a draw puts the drawer's
    own weapon in his free hand.  In place on ``props``; returns the moves (for the prompt)."""
    moves: list[dict[str, str]] = []
    for sentence in _sentences(text):
        for pid, state in list(props.items()):
            holder = state.get("holder") or ""
            if not holder:
                continue
            head = re.escape(head_noun(_clean(ctx.row(pid).get("name"))))
            if re.search(rf"(?:把|将){head}[^，。；]{{0,8}}(?:{DROP_VERBS})|(?:{DROP_VERBS})(?:下|掉|开)?了?{head}",
                         sentence) and ctx.name(holder) in sentence:
                props[pid] = {"holder": "", "hand": "", "place": "地上"}
                moves.append({"prop": pid, "kind": "dropped", "from": holder})
                warnings.append(f"PROP_DROPPED_INFERRED:{sid}:{_clean(ctx.row(pid).get('name'))}")
        for m in DRAW.finditer(sentence):
            who = _actor_before(sentence, m.start(), ctx, visible)
            if not who:
                continue
            head = m.group("head")
            if any(state.get("holder") == who and prop_kind(ctx.row(pid)) == prop_kind({"name": head})
                   for pid, state in props.items()):
                continue  # already holds one of those
            pid = drawn_prop(ctx, who, head)
            props[pid] = {"holder": who, "hand": "right", "place": ""}  # the sword hand; what it held moves over
            fix_hands(ctx, props, {pid}, sid, warnings)
            moves.append({"prop": pid, "kind": "drawn", "to": who})
            warnings.append(f"PROP_DRAWN_OWN:{sid}:{ctx.name(who)}:{head}")
    return moves


def resolve_prop_move(ctx: "Ctx", pid: str, new: dict[str, str], props: dict[str, dict[str, str]], text: str,
                      sid: str, on_stage: set[str], warnings: list[str], codes: list[str]
                      ) -> tuple[str, dict[str, str] | None]:
    """A ``物=`` row moving ``pid`` to ``new``: (the prop id it really is, the hand-over to show or None)."""
    old = props.get(pid) or {}
    giver, taker = old.get("holder") or "", new.get("holder") or ""
    if not (giver and taker and giver != taker and giver in on_stage):
        return pid, None
    name = _clean(ctx.row(pid).get("name"))
    if TRANSFER.search(_clean(text)):
        return pid, {"prop": pid, "kind": "explicit", "from": giver, "to": taker}
    kind = prop_kind(ctx.row(pid))
    own = next((p for p in list(ctx.prop_rows) + list(ctx.derived)
                if p != pid and _owner_of(ctx, p) == taker and prop_kind(ctx.row(p)) == kind), "")
    if own:
        warnings.append(f"PROP_OWN_INFERRED:{sid}:{name}->{_clean(ctx.row(own).get('name'))}")
        return own, {"prop": own, "kind": "own", "instead_of": pid, "from": giver, "to": taker}
    warnings.append(f"PROP_HANDOVER_UNEXPLAINED:{sid}:{name}:{ctx.name(giver)}>{ctx.name(taker)}")
    if "PROP_HANDOVER_UNEXPLAINED" not in codes:
        codes.append("PROP_HANDOVER_UNEXPLAINED")
    return pid, {"prop": pid, "kind": "inferred", "from": giver, "to": taker}


def fix_hands(ctx: "Ctx", props: dict[str, dict[str, str]], keep: set[str], sid: str,
              warnings: list[str]) -> None:
    """Two props in one hand: the one not just declared (``keep``) moves to the holder's free hand; no free hand ->
    a warning (the prompt still lists both)."""
    by_hand: dict[tuple[str, str], list[str]] = {}
    for pid, state in props.items():
        if state.get("holder") and state.get("hand") in HANDS:
            by_hand.setdefault((state["holder"], state["hand"]), []).append(pid)
    for (holder, hand), pids in by_hand.items():
        if len(pids) < 2:
            continue
        movers = [p for p in pids if p not in keep] or pids[1:]
        for pid in movers[: len(pids) - 1]:
            free = _free_hand(props, holder, skip=pid)
            if free and free != hand:
                props[pid] = {**props[pid], "hand": free}
                warnings.append(f"PROP_HAND_MOVED:{sid}:{_clean(ctx.row(pid).get('name'))}:{hand}->{free}")
            else:
                warnings.append(f"PROP_HANDS_FULL:{sid}:{ctx.name(holder)}")


# =========================================================================== PROP_HOLDER_CONTINUITY_V1
#: 焚骨宴 E11 (2026-12-13): S02 ends with 销账纸 folded into 刘嬷嬷's sleeve; S03's @站位 puts it back in 阿拾's cuff
#: and the scene has it slide out of her sleeve.  Each scene's @站位 resets every prop, so PROP_HANDOVER_V1 (shot to
#: shot inside one scene) never saw it: four writer rounds and S1 passed it, Codex patched it at S5 and the patch
#: overloaded one unit (E11 VU-008 PLAN_MISMATCH P0, a paid redo that did not fix it).  An episode-wide ledger keeps
#: every prop's last holder; a scene that opens with it in another person's hands, with nothing in the scene's own
#: opening (@接 bridge / @see) passing it over, is a PROP_HOLDER_JUMP.  Free and advisory: the jump rides along with
#: a revision request that is being sent anyway (opus_screenplay_writer.prop_holder_feedback) -- never a craft code,
#: never a revision round of its own, never a gate.
LEDGER_KEY = "prop_ledger"
#: a "person.spot" place where the person CARRIES the prop (阿拾.袖口, 刘嬷嬷.袖内, 秋雁.腰间); furniture or the set near
#: the person (主母.案上, 阿拾.膝前青砖) and something resting on a lying body (沈砚.额 -- the cloth on a fever patient's
#: brow, E02) are places, not possession
CARRY_SPOT = re.compile(r"手|袖|怀|腰|腕|襟|背上|肩|指|掌|兜|囊|髻|发间|胸|臂弯|衣")


def scene_opening_text(scene: dict[str, Any]) -> str:
    """The words a scene opens with: its @接 bridge and every @see field (stakes, relations, setting, business)."""
    see = scene.get("see") or {}
    parts = [_clean(scene.get("bridge"))]
    for key, value in see.items():
        if isinstance(value, dict):
            parts += [f"{k}={_clean(v)}" for k, v in value.items()]
        else:
            parts.append(_clean(value))
    return "；".join(p for p in parts if p)


def prop_words(ctx: "Ctx", pid: str) -> list[str]:
    """What the screenplay may call the prop: name, aliases, head noun (two characters or more)."""
    row = ctx.row(pid)
    words = [_clean(row.get("name"))] + [_clean(a) for a in row.get("aliases") or []]
    words.append(head_noun(_clean(row.get("name"))))
    return [w for w in dict.fromkeys(words) if w and len(w) >= 2]


def _handed_over(text: str, words: list[str], giver: str) -> bool:
    """Whether ``text`` passes the prop over: a transfer verb in a clause naming the prop, or the giver named with a
    giving verb next to it (刘嬷嬷把纸还给她 / 她从嬷嬷手里拿回了凭记)."""
    for clause in re.split(r"[。；;！!？?\n|]", text):
        if not any(w in clause for w in words) and not (giver and giver in clause):
            continue
        if TRANSFER.search(clause) or re.search(r"还给|还回|退还|拿回|要回|夺回|讨回|捡回|收回|藏回|偷回|放回.{0,6}手",
                                                 clause):
            return True
    return False


def prop_holder_jumps(ctx: "Ctx", props: dict[str, dict[str, str]], scene: dict[str, Any], num: Any
                      ) -> list[dict[str, str]]:
    """The props this scene's @站位 hands to a person other than the one who last held them in an earlier scene, with
    nothing in the scene's opening passing them over.  Pure apart from reading ``ctx.carry[LEDGER_KEY]``."""
    ledger = ctx.carry.get(LEDGER_KEY) or {}
    opening = scene_opening_text(scene)
    out: list[dict[str, str]] = []
    for pid, new in props.items():
        old = ledger.get(pid) or {}
        giver, taker = possessor(ctx, old), possessor(ctx, new)
        if not giver or not taker or giver == taker:
            continue
        words = prop_words(ctx, pid)
        if _handed_over(opening, words, ctx.name(giver)):
            continue
        out.append({"scene": str(num), "prop": _clean(ctx.row(pid).get("name")) or pid, "prop_id": pid,
                    "from": ctx.name(giver), "from_scene": str(old.get("scene") or ""),
                    "from_where": _spot(old), "to": ctx.name(taker), "to_where": _spot(new)})
    return out


def possessor(ctx: "Ctx", state: dict[str, str]) -> str:
    """The person a prop is on: its holder, or the person a 「阿拾.袖口」 / 「刘嬷嬷.腰间」 place belongs to ('' for a
    place in the set -- 案上, 柜底, 洗衣篮)."""
    if state.get("holder"):
        return state["holder"]
    place = _clean(state.get("place"))
    if not place:
        return ""
    who, _sep, spot = (re.split(r"([.．·的])", place, maxsplit=1) + ["", ""])[:3]
    if not spot or not CARRY_SPOT.search(spot):  # 主母.案上: on her desk, not on her person
        return ""
    return ctx.resolve(who) if who else ""


def _spot(state: dict[str, str]) -> str:
    return _clean(state.get("hand") or state.get("place") or "")


def remember_prop_states(ctx: "Ctx", props: dict[str, dict[str, str]], num: Any) -> None:
    """The episode-wide ledger after a scene: each prop's last holder (or place).  A prop this scene never placed
    keeps its earlier row -- unlike ``carry["props"]``, which only lives one scene."""
    ledger = ctx.carry.setdefault(LEDGER_KEY, {})
    for pid, state in props.items():
        if state.get("holder") or state.get("place"):
            ledger[pid] = {**{k: state.get(k) or "" for k in ("holder", "hand", "place")}, "scene": str(num)}


# =========================================================================== the per-scene walk (after the loop)
class Ctx:
    """What the walk needs from the compiler: name resolution, English twins, prop rows."""

    def __init__(self, *, resolve: Callable[[str], str], name: Callable[[str], str], en_name: Callable[[str], str],
                 translate: Callable[[str, str, str], str], prop_rows: dict[str, dict[str, Any]],
                 carry: dict[str, Any] | None = None) -> None:
        self.resolve = resolve
        self.name = name
        self.en_name = en_name
        self.translate = translate  # (field, zh, where) -> English ('' when unanswered)
        self.prop_rows = prop_rows
        #: PROP_HANDOVER_V1: a weapon someone draws that no prop row registers (陆惊野抽剑 with only 洛鸣's 佩剑
        #: declared) -- described in the prompts, never a reference card (no paid image)
        # ``carry`` (one dict for the whole episode, PROP_HANDOVER_V1): {"props": what each person holds at the end of
        # the previous scene, "derived": drawn weapons}; a scene's @站位 that does not place a held prop inherits it
        self.carry = carry if carry is not None else {}
        self.derived: dict[str, dict[str, Any]] = self.carry.setdefault("derived", {})

    def row(self, pid: str) -> dict[str, Any]:
        return self.prop_rows.get(pid) or self.derived.get(pid) or {}

    def lifecycle(self, pid: str) -> dict[str, Any] | None:
        """PROP_LIFECYCLE_STATE_V1: the prop's before / after phases (cached), None for a stateless prop."""
        cache = self.__dict__.setdefault("_lifecycles", {})
        if pid not in cache:
            row = self.prop_rows.get(pid) or {}
            try:
                desc_zh = _clean(row.get("description"))
                # CAST_PROPS rows rarely carry description_en: the ledger's what_en is the translated description
                desc_en = _clean(row.get("description_en")) or (
                    _english(self, "prop", desc_zh, pid) if LIFECYCLE_ZH.match(desc_zh) else "")
                cache[pid] = prop_lifecycle(desc_zh, desc_en)
            except Exception:  # noqa: BLE001 -- a description that does not parse is stateless
                cache[pid] = None
        return cache[pid]

    def aliases(self, cid: str) -> list[str]:
        """Other names a screenplay uses for a person (CARRIED_BODY_MARKS_V1); [] when the compiler gave none."""
        getter = self.__dict__.get("alias_of")
        try:
            return [a for a in (getter(cid) if callable(getter) else []) if a]
        except Exception:  # noqa: BLE001
            return []

    def prop_id(self, name: str) -> str:
        """An exact name / alias first, else the prop whose name overlaps the longest (Mac line L01 E01 S03:
        「黑陶酒碗」 resolved to 凌瑶's 「酒碗」 because the substring test came first)."""
        name = _clean(name)
        if not name:
            return ""
        best, best_len = "", 0
        for pid, row in self.prop_rows.items():
            names = [_clean(row.get("name"))] + [_clean(a) for a in row.get("aliases") or []]
            if name in names:
                return pid
            for n in names:
                if n and (n in name or name in n) and len(n) > best_len:
                    best, best_len = pid, len(n)
        return best

    def prop_names(self, pid: str) -> list[str]:
        row = self.prop_rows.get(pid) or {}
        return [n for n in [_clean(row.get("name"))] + [_clean(a) for a in row.get("aliases") or []] if n]


#: PROP_ALIAS_TOKEN_V1 (焚骨宴 E10-S03-04, 2026-12-12): a one-character alias (时辰纸's 「纸」) is a word of its own only
#: right after a measure word / demonstrative / handling verb / particle (「那张纸」「把纸」「抽出纸」) or at a clause start;
#: inside a longer noun (废纸 / 素纸 / 纸角的废纸) it is that other noun's character, never the alias
SOLO_BEFORE = set("张页份片条块封枚卷沓叠那这此该其把将被的了着过起出回进向到在上下从给拿捏抽接递按压撕折翻看展摊揣塞收")
_HAN = re.compile(r"[\u3400-\u9fff]")


def name_spans(text: str, names: Iterable[str], *, solo: Iterable[str] = ()) -> list[tuple[int, int, str]]:
    """PROP_ALIAS_TOKEN_V1: (start, end, name) of every name found in ``text`` as a token -- the longest name claims its
    span first and a shorter name is never found inside it (时辰纸 / 废纸 / 纸 in 「把那张废纸折起来」 is 废纸 only);
    a name in ``solo`` (one-character aliases) counts only where it stands alone (:data:`SOLO_BEFORE`)."""
    text = str(text or "")
    solo = set(solo)
    taken = [False] * len(text)
    out: list[tuple[int, int, str]] = []
    for name in sorted({str(n) for n in names if n}, key=lambda n: (-len(n), n)):
        start = 0
        while True:
            i = text.find(name, start)
            if i < 0:
                break
            start = i + 1
            j = i + len(name)
            if any(taken[i:j]):
                continue
            if name in solo and len(name) == 1 and i > 0 and _HAN.match(text[i - 1]) and text[i - 1] not in SOLO_BEFORE:
                continue
            for k in range(i, j):
                taken[k] = True
            out.append((i, j, name))
    return sorted(out)


def short_aliases(prop_rows: dict[str, dict[str, Any]]) -> set[str]:
    """The one-character aliases of the registry (a prop whose own name is longer)."""
    return {a for row in prop_rows.values() for a in (_clean(x) for x in row.get("aliases") or [])
            if len(a) == 1 and len(_clean(row.get("name"))) > 1}


def props_named_in(text: str, prop_rows: dict[str, dict[str, Any]]) -> list[str]:
    """Prop ids named in ``text``, longest name first with its span masked, so 「黑陶酒碗」 never also names 「酒碗」;
    a one-character alias only as a word of its own (PROP_ALIAS_TOKEN_V1)."""
    by_label: dict[str, str] = {}
    for pid, row in prop_rows.items():
        for n in [_clean(row.get("name"))] + [_clean(a) for a in row.get("aliases") or []]:
            if n:
                by_label.setdefault(n, pid)
    found = {by_label[name] for _i, _j, name in name_spans(text, by_label, solo=short_aliases(prop_rows))}
    return [pid for pid in prop_rows if pid in found]


def prop_named(text: str, pid: str, prop_rows: dict[str, dict[str, Any]]) -> bool:
    """``pid`` is named in ``text`` by one of its names (token match, PROP_ALIAS_TOKEN_V1)."""
    return pid in props_named_in(text, prop_rows)


def _place_state(ctx: Ctx, row: dict[str, str], where: str) -> dict[str, str]:
    holder = ctx.resolve(row.get("holder") or "") if row.get("holder") else ""
    if row.get("holder") and not holder:  # "铜镜@案上" parsed as a holder when the place is a cast-less word
        return {"holder": "", "hand": "", "place": row["holder"]}
    place = "" if holder else (row.get("place") or "")
    return {"holder": holder, "hand": row.get("hand") or "", "place": place,
            **({"covered": "1"} if covered_by_prop(ctx, place) else {})}


#: a thing under one of these is still seen (桌下 / under the chair)
_OPEN_BELOW = re.compile(r"(?:[桌案床椅凳柜架]|table|desk|bed|chair|bench|stool|shelf|cart)$", re.I)


def on_a_prop(ctx: Ctx, place: str) -> tuple[str, str]:
    """('on' / 'under', prop id) when the place is the top or the underside of a declared loose prop (「CreamEnvelope下」,
    "on the plates"), ('', '') otherwise (a place in the room, inside a box, on furniture)."""
    place = _clean(place).lower()
    for pid in getattr(ctx, "prop_rows", None) or {}:
        for name in ctx.prop_names(pid):
            n = re.escape(name.lower())
            m = re.fullmatch(rf"(?:(?P<en>on|under|beneath|below)\s+(?:the\s+)?)?{n}(?:的|之)?(?P<zh>上|下|底下?)?面?", place)
            side = (m.group("en") or m.group("zh") or "") if m else ""
            if side and not _OPEN_BELOW.search(name):
                return ("on" if side in ("on", "上") else "under"), pid
    return "", ""


def covered_by_prop(ctx: Ctx, place: str) -> bool:
    """COVERED_PROP_V1 (ROAN "Everyday finds" E02, 2026-12-16): the second envelope lies exactly under the first until
    the last shot (蓝信封@白信封下); every start frame listed it, so it would have been drawn from the first one on."""
    return bool(place) and on_a_prop(ctx, place)[0] == "under"


def _split_beat(shot: dict[str, Any]) -> dict[str, Any]:
    beat = ((shot.get("prompt_spec") or {}).get("action") or {}).get("action_beat")
    return beat if isinstance(beat, dict) and beat.get("source") == "engine_split" else {}


def _land_props_from_earlier_beats(ctx: Ctx, pairs: list[tuple[dict[str, Any], dict[str, Any]]], index: int,
                                   props: dict[str, dict[str, str]], sid: str, num: Any, warnings: list[str]) -> None:
    """SPLIT_BEAT_PROP_STATE (Mac line L03 E03 VU-002): one screenplay line split into beats carries its 物= only on
    its last beat, so a later beat started from the line's START (「knife_1在Graziana.腰带」 on the flinch beat
    right after 「刀钉进他手边的门框」) and an own keyframe drawn there put the thrown knife back on the belt.  A
    beat k > 1 starts with every 物= place the line's earlier beats already named (the prop landed there)."""
    beat = _split_beat(pairs[index][1])
    if not beat or int(beat.get("index") or 0) <= 1:
        return
    line_no = beat.get("line_no")
    same = [i for i, (_sh, sh2) in enumerate(pairs) if _split_beat(sh2).get("line_no") == line_no]
    earlier = " ".join(_clean(a.get("text")) for i in same if i < index for a in pairs[i][0].get("actions") or [])
    flow = next((dict(pairs[i][0].get("flow") or {}) for i in same if (pairs[i][0].get("flow") or {}).get("props")), {})
    if not earlier or not flow:
        return
    for row in parse_prop_states(flow.get("props", "")):
        pid = ctx.prop_id(row["name"])
        state = _place_state(ctx, row, num) if pid else {}
        place = state.get("place") or ""
        if not pid or state.get("holder") or not place or (props.get(pid) or {}).get("place") == place:
            continue
        if place in earlier or (len(place) > 2 and place[-2:] in earlier):
            props[pid] = state
            warnings.append(f"PROP_LANDED_IN_EARLIER_BEAT:{sid}:{row['name']}@{place}")


def _english(ctx: Ctx, field: str, zh: str, where: str) -> str:
    zh = _clean(zh)
    return ctx.translate(field, zh, where) if zh else ""


def apply_scene(scene: dict[str, Any], pairs: list[tuple[dict[str, Any], dict[str, Any]]], ctx: Ctx, *,
                scene_index: int) -> dict[str, Any]:
    """Walk one compiled scene shot by shot; writes ``prompt_spec.continuity`` + the action-in-progress entry /
    exit states.  Returns {warnings, codes (craft), stats}.  Scenes without any continuity markup get only the
    warnings (and no ``continuity`` block), so a legacy screenplay compiles as before."""
    warnings: list[str] = []
    num = scene["num"]
    blocking_raw = scene.get("blocking") or {}
    bridge = _clean(scene.get("bridge"))
    authored = bool(blocking_raw.get("people") or blocking_raw.get("props") or bridge
                    or any(sh.get("flow") or sh.get("key_moment") for sh, _ in pairs))
    present_ids: list[str] = []
    for _sh, shot in pairs:
        for row in (shot.get("prompt_spec") or {}).get("cast") or []:
            cid = row.get("character_id")
            if cid and cid not in present_ids:
                present_ids.append(cid)
    stats = {"authored": authored, "shots": len(pairs), "flow_missing": 0, "held_pose": 0, "response_missing": 0,
             "lines_answering": 0}
    if not authored:
        if len(present_ids) >= 2:
            warnings.append(f"CONTINUITY_UNAUTHORED:{num}")
        return {"warnings": warnings, "codes": ["UNAUTHORED"] if len(present_ids) >= 2 else [], "stats": stats}
    # ---- the scene's first-frame state
    people: dict[str, dict[str, str]] = {}
    for label, text in (blocking_raw.get("people") or {}).items():
        cid = ctx.resolve(label)
        if not cid:
            warnings.append(f"BLOCKING_WHO_UNKNOWN:{num}:{label}")
            continue
        people[cid] = {"where": where_without_held(text) if blocking_raw.get("props") else text,
                       "posture": posture_of(text)}
    if len(present_ids) >= 2 and not people:
        warnings.append(f"BLOCKING_MISSING:{num}")
    props: dict[str, dict[str, str]] = {}
    for row in blocking_raw.get("props") or []:
        pid = ctx.prop_id(row["name"])
        if not pid:
            warnings.append(f"BLOCKING_PROP_UNDECLARED:{num}:{row['name']}")
            continue
        props[pid] = _place_state(ctx, row, num)
    # PROP_HOLDER_CONTINUITY_V1: the @站位 resets every prop -- a prop whose last holder in an earlier scene is not
    # its holder now, with nothing in this scene's opening giving it over, is a jump (advisory, never a code)
    jumps = prop_holder_jumps(ctx, props, scene, num)
    warnings.extend(f"PROP_HOLDER_JUMP:{j['scene']}:{j['prop']}:{j['from']}>{j['to']}" for j in jumps)
    # PROP_HANDOVER_V1: what a person still held at the end of the previous scene stays in that hand when this
    # scene's @站位 does not place it (L02 S03: 陆惊野 「剑在右手」 lost his sword -- only the fan was in 物=)
    said: dict[str, str] = {}  # what the scene's own words say each person has (raw @站位 where + @see business)
    for label, text in (blocking_raw.get("people") or {}).items():
        said[ctx.resolve(label) or label] = _clean(text)
    for label, text in ((scene.get("see") or {}).get("business") or {}).items():
        cid = ctx.resolve(label) or label
        said[cid] = (said.get(cid, "") + " " + _clean(text)).strip()
    for pid, state in (ctx.carry.get("props") or {}).items():
        holder = state.get("holder") or ""
        if holder and holder in people and pid not in props and head_noun(_clean(ctx.row(pid).get("name"))) in \
                said.get(holder, "") and not any(
                st.get("holder") == holder and st.get("hand") in (state.get("hand"), "both")
                for st in props.values()):
            props[pid] = dict(state)
            warnings.append(f"PROP_CARRIED:{num}:{_clean(ctx.row(pid).get('name'))}")
    set_zh, set_state = split_set(dict(blocking_raw.get("set") or {}))
    # places a prop has already been in this scene: once a prop leaves one, it is stated EMPTY (the scroll taken off
    # the shelf -- never "the shelf still holds a scroll"); a place a prop has yet to reach is not called empty
    scene_places = {state["place"] for state in props.values() if state.get("place")}
    if scene_index > 0 and not bridge:
        warnings.append(f"SCENE_BRIDGE_MISSING:{num}")
    on_stage = set(people)
    sides = _take.carry({}, blocking_raw.get("sides") or "", ctx.resolve)  # STEADY_TAKE_V1
    # PRESENCE_V1: who has left / changed form before each shot (the compiler already keeps them out of the cast)
    timeline = presence_timeline([sh for sh, _ in pairs], ctx.resolve)
    prev_exit = ""
    prev_exit_en = ""
    prev_shot = ""
    prev_speaker = ""
    codes: list[str] = []
    for index, (sh, shot) in enumerate(pairs):
        sid = shot["shot_id"]
        spec = shot.setdefault("prompt_spec", {})
        flow = dict(sh.get("flow") or {})
        visible = [r.get("character_id") for r in spec.get("cast") or [] if r.get("character_id")]
        texts = " ".join([_clean(a.get("text")) for a in sh.get("actions") or []] + [flow.get("in", ""),
                                                                                       flow.get("out", "")])
        line = _clean(sh.get("line"))
        speaker = sh.get("speaker") or ""
        # ATTRIBUTIVE_POSTURE_V1: posture verbs that describe another person (看着跪在堂心的阿拾) change nobody's posture
        own_texts = own_posture_text(texts, [ctx.name(c) for c in set(people) | set(visible)])
        gone = gone_ids(timeline[index])
        for cid in gone & on_stage:
            on_stage.discard(cid)
            warnings.append(f"PRESENCE_ENDED:{sid}:{cid}:{timeline[index][cid]['state']}")
        for pid, state in props.items():  # nobody holds what a gone person held (its place is unknown until 物=)
            if state.get("holder") in gone:
                props[pid] = {"holder": "", "hand": "", "place": ""}
        # ---- entrances: someone on screen who was not on stage needs an entrance shown in this shot
        entrance: list[str] = []
        for cid in visible:
            if cid in on_stage or not people:
                continue
            if ENTRANCE.search(texts) and (ctx.name(cid) in texts or cid == speaker or len(visible) == 1):
                entrance.append(cid)
            else:
                warnings.append(f"ENTRANCE_UNSHOWN:{sid}:{cid}")
            on_stage.add(cid)
        start_people = {cid: dict(people.get(cid) or {}) for cid in visible}
        # MASTER_STATE_V1 (ROAN "Everyday finds" E02, 2026-12-16): the director frames everybody in the scene's first
        # shot; their places and what they hold belong in its start state, not only the acting character's
        everybody = [c for c in people if c in present_ids]
        master_extra = [c for c in everybody if c not in visible] if index == 0 and len(everybody) >= 2 and \
            (sh.get("key_moment") or {}).get("role") != "POV_INSERT" else []
        # PRESENCE_V1 change shot (L01 S02-03: the entry is 玄衣还在往下塌): whoever leaves / changes form IN this shot
        # starts from the shot's own entry action, not the scene-start where (往荒原外走), and the creature he becomes
        # is not there yet at the first frame
        changing = {cid for cid, value in posture_pairs(flow.get("posture", ""), ctx.resolve)
                    if presence_of(value) in PRESENCE_GONE}
        for cid in changing & set(start_people):
            if start_people[cid]:
                start_people[cid]["where"] = ""
        emerging = {pid for pid, row in ctx.prop_rows.items()
                    if str(row.get("kind") or "").upper() == "CREATURE"
                    and (ctx.resolve(_clean(row.get("owner"))) or _clean(row.get("owner"))) in changing}
        # ---- posture: explicit 姿=阿拾=站, else a posture verb in this shot's own action / exit
        changes: dict[str, tuple[str, str]] = {}
        moved: dict[str, str] = {}  # PRESENCE_V1: the writer's new state replaces the scene-start where next shot
        for cid, value in posture_pairs(flow.get("posture", ""), ctx.resolve):
            old_where = (people.get(cid) or {}).get("where", "")
            old_posture = (people.get(cid) or {}).get("posture", "") or posture_of(old_where)
            parts = transition_parts(value)
            if parts:
                # POSTURE_START_V1 (Mac line L03 E01 S03-19 「姿=Graziana=站→蹲」): a transition starts in the first
                # posture and ends in the last -- it was read as standing -> standing and her where never changed
                first, last = parts
                before, after = declared_posture(first) or old_posture, declared_posture(last)
                if before and old_posture and before != old_posture and cid in start_people:
                    # the shot opens in the transition's first posture (蹲→站 opens crouching)
                    start_people[cid].update(where=where_in_posture(old_where, before, first), posture=before)
                if after and after != before:
                    changes[cid] = (before, after)
                    if old_posture and after != old_posture and presence_of(value) not in PRESENCE_GONE:
                        moved[cid] = last if relocates(last) or places_en(last) else where_in_posture(old_where, after, last)
                elif (relocates(last) or places_en(last)) and presence_of(value) not in PRESENCE_GONE:
                    moved[cid] = last
                continue
            declared = declared_posture(value)
            if (declared and old_posture and declared != old_posture and cid in start_people
                    and presence_of(value) not in PRESENCE_GONE and not posture_verb(value)
                    and not any(pattern.search(own_texts) for pattern, p in POSTURE_CHANGE if p == declared)):
                # POSTURE_START_V1 (Mac line L03 E01 S03-19/20): 「姿=Gunnar=靠墙坐地」 / 「姿=Alessandro=躺地」 with no
                # sit-down / fall in this shot is the state the shot OPENS on (the change happened at the cut), not a
                # change during it -- the prompt said "standing at the head of the table" and "sitting" at once
                new_where = value if not BARE_POSTURE.fullmatch(value) else where_in_posture(old_where, declared, value)
                start_people[cid].update(where=new_where, posture=declared)
                people.setdefault(cid, {"where": "", "posture": ""}).update(where=new_where, posture=declared)
                continue
            if declared and declared != (people.get(cid) or {}).get("posture", ""):
                changes[cid] = ((people.get(cid) or {}).get("posture", ""), declared)
            # the scene-start where is replaced only when it is now false: a body / someone carried, or a
            # described posture that contradicts it (坐在案左 -> 起身走到门边); 单膝跪 / 站定 keep the position
            old_posture = posture_of(old_where)
            if declared and old_posture and declared != old_posture and BARE_POSTURE.fullmatch(value) \
                    and presence_of(value) not in PRESENCE_GONE:
                moved[cid] = where_in_posture(old_where, declared, value)  # 站在桌尾 + 姿=蹲 -> 蹲在桌尾
            elif presence_of(value) in PRESENCE_INERT or (
                    not BARE_POSTURE.fullmatch(value) and declared_posture(value) and old_posture
                    and declared_posture(value) != old_posture):
                moved[cid] = value
            elif not BARE_POSTURE.fullmatch(value) and (relocates(value) or places_en(value)) and value not in old_where \
                    and presence_of(value) not in PRESENCE_GONE:
                moved[cid] = value  # WHERE_FOLLOWS_MOVE_V1: the new place replaces the old one
            elif not BARE_POSTURE.fullmatch(value) and value not in old_where and "→" not in value \
                    and len([c for c in re.split(r"[，,；;]", old_where) if c.strip()]) >= 2:
                # a new pose at the same place: keep the position clause, replace the stale pose clause
                # (原地站着，抱臂 + 姿=弯腰 -> 原地站着，弯腰); a one-clause where or a 坐→站 transition keeps it
                head = re.split(r"[，,；;]", old_where)[0].strip()
                if head != value and value not in head:
                    moved[cid] = f"{head}，{value}"
        # REACTION_POSE_V1 (Mac line L02 E04 S01-12, 2026-12-09): a listener reaction that moves the body hands its
        # new pose to the next shot like an action line; the writer's own 姿= for that person wins
        posed = {cid for cid, _v in posture_pairs(flow.get("posture", ""), ctx.resolve)}
        for r in list(sh.get("reactions") or []) + list(sh.get("lead_in") or []):
            cid = r.get("who_id") or ""
            value = reaction_pose(_clean(r.get("text")), (ctx.name(cid), ctx.en_name(cid)) if cid else ())
            if not cid or not value or cid in posed or cid in changing or cid in gone or cid not in people:
                continue
            declared = next((p for pattern, p in POSTURE_CHANGE if pattern.search(value)), "")
            if declared and declared != people[cid].get("posture", "") and cid not in changes:
                changes[cid] = (people[cid].get("posture", ""), declared)
            moved[cid] = reaction_where(moved.get(cid) or people[cid].get("where", ""), value, declared)
        subject = (spec.get("action") or {}).get("subject_id") or speaker
        for pattern, posture in POSTURE_CHANGE:
            # POSTURE_NAMED_ACTOR_V1: 「领班抬手指向长椅，尼拉走过去坐下」 seats Nila, not the shot's subject (The Lead)
            who = posture_actor(own_texts, pattern, ctx.resolve, subject) if pattern.search(own_texts) else subject
            if who != subject and who not in people:
                who = subject
            if who and who not in changes and pattern.search(own_texts):
                before = (people.get(who) or {}).get("posture", "")
                if before != posture:
                    changes[who] = (before, posture)
                    # STALE_WHERE_POSTURE_V1 (焚骨宴 E11-S02-11): 主母 stood up and walked over, yet the next shots
                    # said "seated on the main seat" and "standing" at once -- a where in the old posture is false now
                    old_where = (people.get(who) or {}).get("where", "")
                    if who not in moved and posture_of(old_where) and posture_of(old_where) != posture:
                        moved[who] = "" if relocates(own_texts) or _STEPS.search(own_texts) \
                            else where_in_posture(old_where, posture, "")
                    elif who not in moved and old_where and not posture_of(old_where):
                        # STALE_WHERE_NO_POSTURE_V1 (焚骨宴 E12-S01-02): 「只一只手从门缝伸进来，人在门外」 has no posture
                        # word, so 陈七 kneeling in the straw kept "outside the door" for the whole scene; only a
                        # screen position (画面左侧) survives a body that has changed posture
                        moved[who] = "，".join(c.strip() for c in re.split(r"[，,；;]", old_where)
                                                   if c.strip().startswith("画面"))
        # WHERE_FOLLOWS_ACTION_V1 (焚骨宴 E12-S02-06, 2026-12-14): 「她撑着车沿爬上板车，蜷在篮边」 moved 阿拾, yet the next
        # shot still said "standing beside the laundry basket, one arm over his shoulder" -- an action clause of the
        # subject's own that puts the body somewhere new is the subject's where from the next shot on
        if subject and subject in people and subject not in moved and subject not in changing and subject not in gone:
            landed = relocation_clause(" ".join(_clean(a.get("text")) for a in sh.get("actions") or []),
                                       ctx.name(subject), [ctx.name(c) for c in set(people) | set(visible)
                                                           if c != subject])
            if landed and landed not in (people.get(subject) or {}).get("where", ""):
                moved[subject] = landed
        for cid, (_before, after) in changes.items():
            people.setdefault(cid, {"where": "", "posture": ""})["posture"] = after
        # ENTRY_POSTURE_V1 (焚骨宴 E10 VU-019, 2026-12-12): an entry 入 already in the middle of a posture change
        # (入=手里捏着一页薄纸往下蹲) opens the shot in that change, so the inherited scene-start where in the old posture
        # (站在案前一步远) is no longer the first frame -- the keyframe said "crouching" and "standing at the desk" at
        # once.  The first frame keeps the person in the new posture without the stale place; the action line says where.
        entry_now = _clean(flow.get("in"))
        for cid in ([subject] if subject in start_people and entry_now and cid_free(entry_now, subject, ctx, visible) else []):
            moving = next((p for pattern, p in POSTURE_CHANGE
                           if pattern.search(own_posture_text(entry_now, [ctx.name(c) for c in visible]))), "")
            was = (start_people[cid].get("posture") or posture_of(start_people[cid].get("where", "")))
            if moving and was and moving != was and cid not in changing:
                start_people[cid].update(where="", posture=moving)
            elif not moving and cid in changes and was and changes[cid][1] != was and cid not in changing:
                # ENTRY_AFTER_POSTURE_V1 (焚骨宴 E12-S04-01, 2026-12-14): 「阿拾跪在石阶下，把素纸在阶面上摊开」 with
                # 入=她的掌心正把纸角往阶面上压 -- the writer cuts in on the part AFTER the kneel, yet the first frame
                # said "standing below the steps" while the keyframe drew her pressing the paper.  An entry that
                # restates the action after its posture verb opens the shot in the new posture.
                after = changes[cid][1]
                body = own_posture_text(_clean(" ".join(_clean(a.get("text")) for a in sh.get("actions") or [])),
                                        [ctx.name(c) for c in visible])
                hit = next((m for pattern, p in POSTURE_CHANGE if p == after for m in [pattern.search(body)] if m), None)
                tail = body[hit.end():] if hit else ""
                if tail and any(entry_now[k:k + 3] in tail for k in range(max(0, len(entry_now) - 2))
                                if not re.search(r"[，。；、\s]", entry_now[k:k + 3])):
                    start_people[cid].update(where=where_in_posture(start_people[cid].get("where", ""), after, ""),
                                             posture=after)
        # ---- props: named in the line / actions / flow -> staged and visible; flow 物= -> the end state
        named: list[str] = []
        blob = " ".join([line, texts] + [_clean(r.get("text")) for r in (sh.get("reactions") or [])
                                         + (sh.get("lead_in") or [])])
        for pid in props_named_in(blob, ctx.prop_rows):
            named.append(pid)
        for row in parse_prop_states(flow.get("props", "")):
            pid = ctx.prop_id(row["name"])
            if pid and pid not in named:
                named.append(pid)
        for pid in named:
            if pid not in props:
                row = ctx.row(pid)
                owner = ctx.resolve(_clean(row.get("owner"))) or _clean(row.get("owner"))
                if line and prop_named(line, pid, ctx.prop_rows):
                    warnings.append(f"PROP_NAMED_NOT_STAGED:{sid}:{_clean(row.get('name'))}")
                hand_raw = _clean(row.get("hand"))
                if str(row.get("kind") or "").upper() == "CREATURE" or PLACE_HAND.fullmatch(hand_raw):
                    # PRESENCE_V1 (L01 化蛟): a creature's owner is who it IS (his dragon form), not who holds it;
                    # a "hand" that is a place (地面 / 桌上) is where it lies
                    props[pid] = {"holder": "", "hand": "",
                                  "place": hand_raw if PLACE_HAND.fullmatch(hand_raw) else ""}
                else:
                    props[pid] = {"holder": owner if owner in on_stage else "",
                                  "hand": HAND_ZH.get(hand_raw, ""),
                                  "place": "" if owner in on_stage else (set_zh.get("案上") or "")}
        fix_hands(ctx, props, set(), sid, warnings)
        _land_props_from_earlier_beats(ctx, pairs, index, props, sid, num, warnings)
        start_props = {pid: dict(state) for pid, state in props.items()}
        gone_names = [ctx.name(c) for c in gone if ctx.name(c)]
        live_places = {p for p in scene_places if not GROUND.fullmatch(p) and not any(p.startswith(n) for n in gone_names)
                       and not on_a_prop(ctx, p)[0]}  # "plates上空着" says nothing about a place
        # ---- STATE_LEDGER: the set (doors / windows) and every person's gaze target at START and END
        start_set = dict(set_state)
        for part in GAZE_SPLIT.split(flow.get("set", "")):
            item, sep, word = part.replace("：", ":").replace("=", ":").partition(":")
            key = next((k for k in set_zh if item.strip() and (item.strip() in k or k in item.strip())), item.strip())
            if sep and SET_STATES.get(word.strip()):
                set_state[key] = SET_STATES[word.strip()]
        # SET_STATE_FROM_ACTION_V1: what the shot does to a door / window / lid (entry, action, 做 / 收, exit -- not the
        # dialogue) changes its state from that moment; the writer's explicit 门=… in @接 still wins
        perf = sh.get("perf") if isinstance(sh.get("perf"), dict) else {}
        acted = [flow.get("in", "")] + [_clean(a.get("text")) for a in sh.get("actions") or []] + \
            [_clean(perf.get("visible")), flow.get("out", ""), _clean(perf.get("end"))]
        declared_set = {next((k for k in set_zh if p.partition(":")[0].strip() and (p.partition(":")[0].strip() in k
                                                                                  or k in p.partition(":")[0].strip())),
                             "") for p in (x.replace("：", ":").replace("=", ":") for x in
                                           GAZE_SPLIT.split(flow.get("set", ""))) if ":" in p}
        for key in [k for k in set_zh if k not in declared_set]:
            change = set_change(acted, key)
            if change:
                set_state[key] = change
        key_now = dict(sh.get("key_moment") or {})
        joint = [] if speaker else co_actors(next((_clean(a.get("text")) for a in sh.get("actions") or []
                                                   if _clean(a.get("text"))), ""), visible, ctx)
        if joint:
            spec.setdefault("action", {})["co_actor_ids"] = joint
        listener = ((spec.get("role_semantic_disambiguation") or {}).get("dialogue_listener_id") or "")
        gaze = gaze_targets(visible, speaker=speaker, listener=listener, key_moment=key_now, override=flow.get("gaze", ""),
                            ctx=ctx, subject=(spec.get("action") or {}).get("subject_id") or "",
                            wheres={cid: (start_people.get(cid) or {}).get("where", "") for cid in visible},
                            joint=joint)
        # a prop the entry action is already handling starts in that person's hand (lab E20 2026-11-30: 阿拾 tucking
        # the scroll away started with the scroll on the table AND in her hand)
        entry_text = _clean(flow.get("in"))
        if entry_text and HANDLING.search(entry_text):
            who = next((c for c in visible if entry_text.startswith(ctx.name(c))), "")
            ends = {ctx.prop_id(r["name"]): r for r in parse_prop_states(flow.get("props", ""))}
            for pid in ctx.prop_rows:
                if who and prop_named(entry_text, pid, ctx.prop_rows):
                    end_row = ends.get(pid) or {}
                    hand = end_row.get("hand") if ctx.resolve(end_row.get("holder") or "") == who else ""
                    start_props[pid] = {"holder": who, "hand": hand or "", "place": ""}
        entering_where = next((f"在{v}处" if re.search(r"[\u3400-\u9fff]", v) else "at the " + re.sub(r"^(?:the|a|an) ", "", v, flags=re.I)
                               for k, v in set_zh.items() if "门" in k), "")
        start_state = _snapshot({cid: (start_people.get(cid) or ({"where": entering_where, "posture": "standing"}
                                                                 if cid in entrance else {})) for cid in visible}
                                | {cid: dict(people[cid]) for cid in master_extra},
                                start_props, start_set, gaze, live_places)
        _with_set_desc(start_state, set_zh)
        for row in spec.get("cast") or []:  # HAND_INSERT_V1: where he sits is not in a frame of his hand
            if str(row.get("face_visibility") or "").startswith("HANDS_ONLY") and row.get("character_id") in start_state["people"]:
                start_state["people"][row["character_id"]]["hands_only"] = True
        for pid in emerging:
            start_state["props"].pop(pid, None)
        # PROP_HANDOVER_V1: what the shot's own action does to held props, then the writer's 物= with its source
        action_text = " ".join(_clean(a.get("text")) for a in sh.get("actions") or [])
        handovers = infer_action_moves(ctx, props, action_text, visible, sid, warnings)
        declared: set[str] = set()
        for row in parse_prop_states(flow.get("props", "")):
            pid = ctx.prop_id(row["name"])
            if pid:
                new_state = _place_state(ctx, row, num)
                pid, handover = resolve_prop_move(ctx, pid, new_state, props, " ".join([action_text, line]), sid,
                                                  on_stage | set(visible), warnings, codes)
                props[pid] = new_state
                declared.add(pid)
                if pid not in named:
                    named.append(pid)
                if handover:
                    handovers.append(handover)
            else:
                warnings.append(f"FLOW_PROP_UNDECLARED:{sid}:{row['name']}")
        for move in handovers:
            if move["prop"] not in named and move["kind"] != "dropped":
                named.append(move["prop"])
            if move["kind"] == "drawn" and move["prop"] not in start_props:
                start_props[move["prop"]] = {"holder": "", "hand": "", "place": f"{ctx.name(move['to'])}.腰间"}
        fix_hands(ctx, props, declared, sid, warnings)
        # ---- cut-on-action: entry = the action in progress (else the previous exit), exit = an action in progress
        entry_zh = _clean(flow.get("in"))
        exit_zh = _clean(flow.get("out"))
        if not entry_zh and not exit_zh and not sh.get("synth"):  # a compiler-added key shot carries the look
            stats["flow_missing"] += 1
            warnings.append(f"FLOW_MISSING:{sid}")
        if exit_zh and HELD_POSE.search(exit_zh):
            stats["held_pose"] += 1
            warnings.append(f"EXIT_HELD_POSE:{sid}")
        entry_en = _english(ctx, "flow", entry_zh, sid)
        exit_en = _english(ctx, "flow", exit_zh, sid)
        # INSERT_NO_CARRIED_BODY_V1 (焚骨宴 E10-S02-06, 2026-12-11): a frame with nobody in it (a POV insert of a
        # thing) never inherits the previous shot's body action as its first frame -- 「承上一拍动作：一根指头按在断口痕
        # 旁边」 on an object insert whose prompt says no person, no hands.  The action resumes on the next peopled shot.
        empty_frame = not visible
        carried = not entry_zh and bool(prev_exit) and not empty_frame
        if carried:
            entry_zh, entry_en = prev_exit, prev_exit_en
        # ---- response chain: a line after someone else's line says what it answers (directing / review only)
        if speaker and prev_speaker and prev_speaker != speaker:
            if flow.get("answer"):
                stats["lines_answering"] += 1
            else:
                stats["response_missing"] += 1
        # PROP_LIFECYCLE_STATE_V1 / CARRIED_BODY_MARKS_V1: the props' phase in this shot and the injuries carried in
        perf_now = sh.get("perf") if isinstance(sh.get("perf"), dict) else {}
        done_texts = [_clean(a.get("text")) for a in sh.get("actions") or []] + \
            [_clean(perf_now.get("visible")), flow.get("out", ""), _clean(perf_now.get("end"))]
        ctx.prop_phase = lifecycle_phases(ctx, done_texts, list(named) + list(start_props) + list(props))
        marks_now = carry_body_marks(ctx, done_texts, list(dict.fromkeys(list(on_stage) + list(visible))))
        # ---- write the shot
        key_moment = dict(sh.get("key_moment") or {})
        if key_moment.get("role") == "POV_INSERT":
            key_moment["seen_en"] = _english(ctx, "key", key_moment.get("seen", ""), sid)
        block: dict[str, Any] = {
            "schema": SCHEMA, "scene_id": shot.get("scene_id"),
            "people": {cid: {"where": state.get("where", ""), "posture": state.get("posture", ""),
                             **({"where_en": _english(ctx, "blocking", state.get("where", ""), sid)}
                                if state.get("where") else {})}
                       for cid, state in start_people.items() if state},
            "posture_changes": {cid: {"from": a, "to": b} for cid, (a, b) in changes.items()},
            **({"handovers": handovers} if handovers else {}),
            "props": [_prop_row(ctx, pid, start_props.get(pid) or props[pid], props[pid], sid) for pid in named
                      if pid in props and (start_props.get(pid) or props[pid])],
            "held": [_prop_row(ctx, pid, state, props[pid], sid) for pid, state in start_props.items()
                     if state.get("holder") in visible and pid not in named],
            **({"entry": entry_zh} if entry_zh else {}), **({"entry_en": entry_en} if entry_en else {}),
            **({"exit": exit_zh} if exit_zh else {}), **({"exit_en": exit_en} if exit_en else {}),
            **({"entry_carried_from": prev_shot} if carried and prev_shot else {}),
            **({"answers": flow["answer"]} if flow.get("answer") else {}),
            **({"entrance": entrance} if entrance else {}),
            **({"key_moment": key_moment} if key_moment else {}),
            # everyone the ledger has in the room during this shot (on screen or not): a whole-scene chunk names
            # them all and gives them a face reference (SCENE_CHUNK, tools/h3_scene_chunk.inject_room_presence)
            "present": {cid: {"where": _where_now(people, cid, changing),
                              "posture": (people.get(cid) or {}).get("posture", ""),
                              **({"where_en": _english(ctx, "blocking", _where_now(people, cid, changing), sid)}
                                 if _where_now(people, cid, changing) else {})}
                        for cid in sorted((on_stage | set(visible)) - gone)},
        }
        if sides or flow.get("sides"):
            block[_take.SIDES] = dict(sides)  # where the shot opens; a crossing (侧= under this row) counts from the next one
            sides = _take.carry(sides, flow.get("sides") or "", ctx.resolve)
        if changing:  # PRESENCE_V1: the renderers state the change instead of "same face to the last frame"
            block["presence_change"] = {}
            for cid, value in posture_pairs(flow.get("posture", ""), ctx.resolve):
                if cid not in changing:
                    continue
                creature = next((pid for pid in emerging if (ctx.resolve(_clean(ctx.prop_rows[pid].get("owner")))
                                                             or _clean(ctx.prop_rows[pid].get("owner"))) == cid), "")
                block["presence_change"][cid] = {"state": presence_of(value), "value": value,
                                                 **({"becomes": creature, "becomes_en": _prop_name_en(ctx, creature)}
                                                    if creature else {})}
        if index == 0:
            block["master"] = len([c for c in people if c in present_ids]) >= 2 and \
                key_moment.get("role") != "POV_INSERT"
            block["master_people"] = [c for c in people if c in present_ids]
            if set_zh:
                block["set"] = set_zh
                block["set_en"] = {k: _english(ctx, "blocking", v, sid) for k, v in set_zh.items()}
            set_en = {k: _set_en(ctx, k, v, sid) for k, v in set_zh.items() if k in set_state}
            names_en = [_prop_name_en(ctx, pid) for pid in dict.fromkeys(list(props) + named)]
            block["plate_en"] = plate_brief(set_zh, split_set(dict(blocking_raw.get("set") or {}))[1], names_en,
                                            set_en)
            if bridge:
                block["bridge"] = bridge
                block["bridge_en"] = _english(ctx, "bridge", bridge, sid)
        end_people = {cid: {**(start_people.get(cid) or {}), **({"posture": changes[cid][1]} if cid in changes else {})}
                      for cid in visible if cid not in changing}  # by the end he has left / is the creature
        end_people.update({cid: dict(people[cid]) for cid in master_extra})
        scene_places |= {state["place"] for state in props.values() if state.get("place")}
        live_places = {p for p in scene_places if not GROUND.fullmatch(p) and not any(p.startswith(n) for n in gone_names)
                       and not on_a_prop(ctx, p)[0]}  # "plates上空着" says nothing about a place
        end_state = _with_set_desc(_snapshot(end_people, props, set_state, gaze, live_places), set_zh)
        block["state"] = {"start": start_state, "end": end_state,
                          "start_en": state_brief_en(start_state, ctx, sid, pov=key_now.get("role") == "POV_INSERT"),
                          "start_zh": state_brief_zh(start_state, ctx) + [
                              f"{ctx.name(cid)}{r['zh']}（之前留下的伤，照画）" for cid, rows in marks_now.items()
                              if cid in visible for r in rows],
                          "end_changes_en": state_changes_en(start_state, end_state, ctx, sid),
                          "holds_en": state_holds_en(start_state, end_state, ctx, sid),
                          **({"handovers_en": handovers_en(handovers, end_state, ctx)} if handovers else {})}
        marks_shown = {cid: rows for cid, rows in marks_now.items() if cid in visible}
        if marks_shown:  # CARRIED_BODY_MARKS_V1
            block["marks"] = marks_shown
            block["marks_en"] = [r["en"] for rows in marks_shown.values() for r in rows]
        spec["continuity"] = block
        # the action-in-progress states reach the keyframe (entry) and every exit check (completion)
        if entry_zh:
            head = "承上一拍动作：" if carried else "动作进行中："
            shot["entry_state"] = shot["first_frame_motion_state"] = head + entry_zh.rstrip("。")
            spec.setdefault("action", {})["start_state"] = shot["entry_state"]
        if exit_zh:
            shot["completion_state"] = "收在动作中：" + exit_zh.rstrip("。")
            spec.setdefault("action", {})["completion_state"] = shot["completion_state"]
        for holder in (shot, spec.get("action") or {}):
            ev = holder.get("state_delta_evidence")
            if isinstance(ev, dict):
                for row in ev.values():
                    if isinstance(row, dict):
                        row.update(entry=shot["entry_state"], exit=shot["completion_state"])
        if key_moment.get("role") == "POV_INSERT":
            cam = spec.setdefault("camera_plan", {})
            cam.update(shot_scale="CLOSE_UP", scale_source="continuity_key_insert")
            seer_name = ctx.name(key_moment.get("seer") or "")
            cam["start_framing"] = cam["end_framing"] = f"{seer_name}的视线特写：{key_moment.get('seen') or ''}"
            if key_moment.get("seen_en"):
                cam["start_framing_en"] = f"what {ctx.en_name(key_moment.get('seer') or '')} sees: {key_moment['seen_en']}"
            shot["shot_size"] = "CLOSE_UP"
            spec["beat_role"] = "INSERT"
        elif entrance:
            cam = spec.setdefault("camera_plan", {})
            cam.update(shot_scale="MEDIUM_WIDE", scale_source="continuity_entrance")
            shot["shot_size"] = "MEDIUM_WIDE"
        # the shot's props carry the CURRENT holder / hand (a prop handed over stays in the new hand)
        # COVERED_PROP_V1: a prop still out of sight at the end of the shot is in no reference list of it either
        refs = [r for r in spec.get("props") or [] if not (
            (start_props.get(r.get("prop_id")) or {}).get("covered") and (props.get(r.get("prop_id")) or {}).get("covered"))]
        for ref in refs:
            state = start_props.get(ref.get("prop_id")) or props.get(ref.get("prop_id"))
            if state and state.get("holder") in gone:  # its holder has left / changed form: nobody holds it
                ref.pop("owner_id", None)
                ref.pop("owner_name", None)
            elif state and state.get("holder"):
                ref.update(owner_id=state["holder"], owner_name=ctx.name(state["holder"]),
                           **({"hand": state["hand"]} if state.get("hand") else {}))
            elif state and state.get("place"):
                ref.pop("owner_id", None)
                ref.pop("owner_name", None)
                ref["place"] = state["place"]
        known = {r.get("prop_id") for r in refs}
        for pid in named:
            if pid not in known and pid in ctx.prop_rows:  # a derived (drawn) weapon has no reference card
                row = ctx.row(pid)
                state = start_props.get(pid) or props.get(pid) or {}
                refs.append({"prop": _clean(row.get("name")), "prop_id": pid, "entity_id": pid,
                             **({"owner_id": state["holder"], "owner_name": ctx.name(state["holder"])}
                                if state.get("holder") else {}),
                             **({"hand": state["hand"]} if state.get("hand") else {}),
                             **({"place": state["place"]} if state.get("place") else {}),
                             "continuity_staged": True})
        spec["props"] = refs
        for cid in entrance:  # the newcomer is on stage from here on (standing unless an action changes it)
            people.setdefault(cid, {"where": "", "posture": "standing"})
        for cid, value in moved.items():  # the handoff: the next shot starts from the declared state, not @站位
            people.setdefault(cid, {"where": "", "posture": ""})["where"] = value
        if not (empty_frame and not exit_zh):
            # a cut-away to an empty frame keeps the previous person's exit for the next peopled shot (matched action
            # across the insert: the finger on the mark -> the reaction tightens it)
            prev_exit, prev_exit_en, prev_shot = exit_zh, exit_en, sid
        if speaker:
            prev_speaker = speaker
    # ---- exchanges: >= 2 consecutive lines between two people need >= 1 in-frame listener reaction
    run: list[dict[str, Any]] = []
    runs: list[list[dict[str, Any]]] = []
    for sh, shot in pairs:
        if sh["kind"] != "dialogue":
            continue
        listener_id = (shot.get("prompt_spec") or {}).get("role_semantic_disambiguation", {}).get("dialogue_listener_id")
        if not listener_id:  # PRESENCE_V1: a line to oneself / a creature / an object is no exchange
            if run:
                runs.append(run)
                run = []
            continue
        pair = {sh.get("speaker"), listener_id}
        if run and pair != run[-1]["pair"]:
            runs.append(run)
            run = []
        run.append({"pair": pair, "shot": shot})
    if run:
        runs.append(run)
    for rows in runs:
        if len(rows) < 2:
            continue
        reacted = any(((r["shot"].get("prompt_spec") or {}).get("action") or {}).get("listener_reaction")
                      and len((r["shot"].get("prompt_spec") or {}).get("cast") or []) >= 2 for r in rows)
        if not reacted:
            warnings.append(f"EXCHANGE_NO_LISTENER_REACTION:{rows[0]['shot']['shot_id']}")
            codes.append("EXCHANGE_NO_LISTENER_REACTION")
    ctx.carry["props"] = {pid: dict(state) for pid, state in props.items() if state.get("holder")}
    remember_prop_states(ctx, props, num)
    lines = sum(1 for sh, _ in pairs if sh["kind"] == "dialogue")
    if stats["flow_missing"] and stats["flow_missing"] > len(pairs) * FLOW_MISSING_SHARE:
        codes.append("FLOW_MISSING")
    if stats["held_pose"]:
        codes.append("EXIT_HELD_POSE")
    answers_owed = stats["response_missing"] + stats["lines_answering"]
    if answers_owed >= 2 and stats["response_missing"] > answers_owed * RESPONSE_MISSING_SHARE:
        warnings.append(f"RESPONSE_CHAIN_UNDECLARED:{num}:{stats['response_missing']}/{answers_owed}")
        codes.append("RESPONSE_CHAIN_UNDECLARED")
    if any(w.startswith(("ENTRANCE_UNSHOWN", "BLOCKING_MISSING", "PROP_NAMED_NOT_STAGED")) for w in warnings):
        codes.extend(w.split(":")[0] for w in warnings
                     if w.startswith(("ENTRANCE_UNSHOWN", "BLOCKING_MISSING", "PROP_NAMED_NOT_STAGED")))
    if scene_index > 0 and not bridge:
        codes.append("SCENE_BRIDGE_MISSING")
    stats["lines"] = lines
    # PROP_HOLDER_CONTINUITY_V1: advisory rows, never codes (codes become a craft revision)
    return {"warnings": warnings, "codes": list(dict.fromkeys(codes)), "stats": stats, "prop_jumps": jumps}


def _where_now(people: dict[str, dict[str, str]], cid: str, changing: set[str]) -> str:
    """The ledger where of ``cid`` for this shot ('' while he leaves / changes form in it)."""
    return "" if cid in changing else (people.get(cid) or {}).get("where", "")


def _clause_state(text: str) -> tuple[str, str]:
    """(state, text without it) for a description whose clause ends on a state word (two or more characters), the
    last such clause first; ('', text) when none does."""
    pieces = re.split(r"([，,；;。])", str(text or ""))
    keys = sorted((k for k in SET_STATES if len(k) >= 2), key=len, reverse=True)
    for i in range(len(pieces) - 1, -1, -2 if len(pieces) % 2 else -1):
        clause = pieces[i].rstrip()
        k = next((k for k in keys if clause.endswith(k)), "")
        if not k:
            continue
        pieces[i] = clause[:-len(k)].rstrip()
        joined = "".join(pieces)
        joined = re.sub(r"([，,；;。])\s*(?=[，,；;。]|$)", "", joined)  # an emptied clause leaves no stray comma
        return SET_STATES[k], re.sub(r"^[，,；;。]\s*", "", joined).strip()
    for i in range(len(pieces) - 1, -1, -1):
        # a clause that says the door is held ajar anywhere in it (「开着一条缝」, 「门虚掩着」): that clause is the state
        if pieces[i] in "，,；;。" or not AJAR_CLAUSE.search(pieces[i]):
            continue
        pieces[i] = ""
        joined = re.sub(r"([，,；;。])\s*(?=[，,；;。]|$)", "", "".join(pieces))
        return "half open", re.sub(r"^[，,；;。]\s*", "", joined).strip()
    return "", text


DESC_HALF = re.compile(r"(?:推|拉|打|撞|掀)开了?(?:一半|半扇|一条缝|一道缝)|半掩|虚掩|留[^，。；]{0,3}缝")
DESC_OPEN = re.compile(r"开着|敞着|大开着")  # 被推开 is the opening move a shot plays, not a start state
DESC_CLOSED = re.compile(r"插着闩|闩着|插上闩|落了闩|关着|合着|锁着|关死|合拢|掩上")


def desc_state(text: str) -> str:
    """The state a set description narrates without a state word (被从外面推开一半 -> half open), else ''."""
    text = str(text or "")
    for pattern, state in ((DESC_HALF, "half open"), (DESC_CLOSED, "closed"), (DESC_OPEN, "open")):
        if pattern.search(text):
            return state
    return ""


_HOLD = re.compile(r"^(?P<noun>.+) stays (?P<state>open|closed|half open) for the whole clip$")


_STATE_LINE_EN = re.compile(r"^the (?P<noun>.+?) is (?P<state>open|closed|half open)(?: -- shut, nobody in it)?$")


def _restate_en(line: str, old: dict[str, str], now: dict[str, str]) -> str:
    """A frozen START / END English set line ("the gate, being pushed open from outside is open") in the new state."""
    m = _STATE_LINE_EN.match(str(line))
    if not m:
        return line
    noun = re.sub(r"^(?:a|an|the)\s+", "", set_noun_en(re.sub(r"^(?:a|an|the)\s+", "", m.group("noun"))), flags=re.I)
    value = next(iter(now.values())) if len(now) == 1 else m.group("state")
    return f"the {noun} is {value}" + (" -- shut, nobody in it" if value == "closed" else "")


def _restate_zh(line: str, desc: dict[str, str], now: dict[str, str]) -> str:
    for key, value in now.items():
        d = _clean(desc.get(key))
        if d and str(line).startswith(d) and str(line)[len(d):] in SET_STATES_ZH.values():
            return d + SET_STATES_ZH.get(value, value)
    return line


def refresh_set_states(shots: list[dict[str, Any]]) -> list[str]:
    """SET_STATE_FROM_ACTION_V1 at S2 for contracts compiled before the fix (an in-flight episode never recompiles S1
    after its paid stages; 焚骨宴 E10 attempt 2 had S3 / S4 PASS when its gate-closing shot blocked S5): walk each
    scene's shots in order, carry every set item's state, take a change from what the shot's own entry, action,
    做 / 收 and exit do to it (:func:`set_change`; an end the compiler already changed stays), read a narrated
    scene-start description (:func:`desc_state`), and rewrite START / END / holds_en.  In place; returns the shot ids
    whose ledger changed."""
    changed: list[str] = []
    carry: dict[str, str] = {}
    scene = None
    for shot in shots or []:
        spec = shot.get("prompt_spec") if isinstance(shot.get("prompt_spec"), dict) else {}
        cont = spec.get("continuity") if isinstance(spec.get("continuity"), dict) else {}
        state = cont.get("state") if isinstance(cont.get("state"), dict) else {}
        start, end = state.get("start") or {}, state.get("end") or {}
        old_start, old_end = dict(start.get("set") or {}), dict(end.get("set") or {})
        if not old_start or not isinstance(start, dict) or not isinstance(end, dict):
            continue
        if cont.get("scene_id") != scene:
            scene, carry = cont.get("scene_id"), {}
            desc = start.get("set_desc") or {}
            for key, value in old_start.items():
                told = desc_state(_clean(desc.get(key))) if desc.get(key) else ""
                if told and value == "closed" and told != value:  # the default only; a stated word already won
                    carry[key] = told
        new_start = {k: carry.get(k, v) for k, v in old_start.items()}
        action = spec.get("action") if isinstance(spec.get("action"), dict) else {}
        perf = ((action.get("performance") or {}).get("authored") or {}) if isinstance(action.get("performance"),
                                                                                       dict) else {}
        acted = [_clean(cont.get("entry")), _clean(action.get("primary_action")), _clean(perf.get("visible")),
                 _clean(cont.get("exit")), _clean(perf.get("end"))]
        new_end = {}
        for key, value in new_start.items():
            if old_end.get(key, old_start[key]) != old_start[key]:
                new_end[key] = old_end[key]  # the compiler already saw a change (or the writer declared it)
            else:
                new_end[key] = set_change(acted, key) or value
        carry = dict(new_end)
        if new_start == old_start and new_end == old_end:
            continue
        holds = list(state.get("holds_en") or [])
        kept: list[str] = []
        for hold in holds:
            m = _HOLD.match(str(hold))
            key = next((k for k in old_start if m and old_start[k] == m.group("state")
                        and old_end.get(k) == old_start[k]), "")
            if not m or not key:
                kept.append(hold)
            elif new_start[key] == new_end[key]:
                noun = re.sub(r"^the\s+", "", set_noun_en(re.sub(r"^the\s+", "", m.group("noun"))), flags=re.I)
                kept.append(f"the {noun} stays {new_start[key]} for the whole clip")
        start["set"], end["set"], state["holds_en"] = new_start, new_end, kept
        for side, now in (("start", new_start), ("end", new_end)):
            desc = (state.get(side) or {}).get("set_desc") or {}
            if isinstance(state.get(f"{side}_en"), list):
                state[f"{side}_en"] = [_restate_en(line, old_start if side == "start" else old_end, now)
                                       for line in state[f"{side}_en"]]
            if isinstance(state.get(f"{side}_zh"), list):
                state[f"{side}_zh"] = [_restate_zh(line, desc, now) for line in state[f"{side}_zh"]]
        changed.append(str(shot.get("shot_id") or ""))
    return changed


def split_set(raw: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """{key: '石阶顶上的木门·关'} -> ({key: '石阶顶上的木门'}, {key: 'closed'}); a door / window without a state word is
    closed (the default state; the location plate is drawn that way)."""
    desc, state = {}, {}
    for key, value in raw.items():
        if NO_SET_ITEM.match(str(value or "").strip()):
            continue  # 门=-（露天荒原） / 门=无: there is no door here (Mac line L01: "the in the open wasteland is closed")
        parts = [p.strip() for p in re.split(r"\s*[·•]\s*", str(value or "")) if p.strip()]
        word = next((set_state_word(p) for p in parts[1:] if set_state_word(p)), "") or \
            next((SET_STATES[p] for p in parts if p in SET_STATES), "")
        if not word and parts:
            # 「院门在院子北头，两扇敞着」 / 「会议室的门关着，门板朝里」: the state word ends a clause of the description, not a
            # ·-separated part -- it is taken out of the description, or a later state is glued onto it (Mac line L03
            # E02: "会议室的门关着，门板朝里开着" after the door was rammed open)
            word, parts[-1] = _clause_state(parts[-1])
        if not word and parts:
            # SET_STATE_FROM_ACTION_V1 (焚骨宴 E10-S03: 「门=屋内木门·被从外面推开一半」 was "closed" -- the prompt read "the
            # room's wooden door, pushed halfway open from outside stays closed"): the description says what was done
            word = desc_state(" ".join(parts[1:]) or parts[-1])
        desc[key] = "·".join(p for i, p in enumerate(parts) if p and p not in SET_STATES
                             and not (i and set_state_word(p)))
        if word or "门" in key or "窗" in key or "door" in key.lower():
            state[key] = word or "closed"
    return desc, state


#: a position that turns the person's back on the room / the speaker (凌瑶=坐在靠柱的角落，面朝窗外，背对大厅)
BACK_TURNED = re.compile(r"背对|背朝|背向|背着身")

#: separators inside a joint subject group (君离尘、墨寒渊、云锦恒并列掠过… / Jun Lichen, Mo Hanyuan and Yun Jinheng …)
CO_SEP = re.compile(r"\s*(?:、|，|,|和|与|跟|同|及|以及|\band\b|&)\s*")
_LEAD_NOISE = re.compile(r"^\s*(?:[（(][^）)]*[）)]\s*)+")


def co_actors(text: str, visible: list[str], ctx: Ctx) -> list[str]:
    """COACTION_GAZE_V1 (Mac line L01 E01-VU-032): the people in frame who are the JOINT subject of a silent action --
    the names that open its first sentence, joined by 、/和/与/and (「君离尘、墨寒渊、云锦恒并列掠过紫色天空」).  They
    do the action together, so none of them is a spectator of another; [] unless at least two are named."""
    first = re.split(r"[。！？!?；;\n]|\.\s", _LEAD_NOISE.sub("", str(text or "")), maxsplit=1)[0].strip()
    names = sorted(((n, cid) for cid in visible for n in {ctx.name(cid), ctx.en_name(cid)} if n),
                   key=lambda x: -len(x[0]))
    found: list[str] = []
    for piece in CO_SEP.split(first):
        piece = piece.strip()
        cid = ctx.resolve(piece) if piece else ""
        if cid not in visible:
            cid = next((c for n, c in names if piece.startswith(n)), "")
            if not cid:
                break
            if cid not in found:
                found.append(cid)
            if piece != ctx.name(cid) and piece != ctx.en_name(cid):
                break  # the verb follows the last name of the group
            continue
        if cid not in found:
            found.append(cid)
    return found if len(found) >= 2 else []


def cid_free(text: str, cid: str, ctx: Ctx, people: Iterable[str] = ()) -> bool:
    """``text`` is about ``cid``: it opens on nobody else's name (「手里捏着…」 / 「阿拾蹲…」 for 阿拾)."""
    text = str(text or "")
    return not any(text.startswith(n) for c in people if c != cid for n in (ctx.name(c),) if n)


def gaze_targets(visible: list[str], *, speaker: str, listener: str, key_moment: dict[str, Any], override: str,
                 ctx: Ctx, subject: str = "", wheres: dict[str, str] | None = None,
                 joint: list[str] | None = None) -> dict[str, dict[str, str]]:
    """{cid: {kind: person|prop, id}}: where each person in frame looks -- never the lens unless the writer says so
    (``看=阿拾:镜头``).  Default: the speaker at the listener, everyone else at the speaker, a point-of-view seer at
    the thing seen; ``@接 看=阿拾:铜镜;陈七:阿拾`` overrides."""
    out: dict[str, dict[str, str]] = {}
    for cid in visible:
        others = [c for c in visible if c != cid]
        if cid != speaker and BACK_TURNED.search((wheres or {}).get(cid, "")):
            # an eavesdropper with her back to the room does not look at the speaker (Mac line L01 E01-VU-021)
            continue
        if not speaker and cid in (joint or []):
            # people doing a silent action together look where the action goes, not at each other (Mac line L01
            # E01-VU-032: three flying side by side were turned to look at one another)
            continue
        if key_moment.get("role") == "POV_INSERT" and cid == key_moment.get("seer"):
            pid = ctx.prop_id(key_moment.get("prop") or "")
            out[cid] = {"kind": "prop", "id": pid} if pid else {"kind": "thing", "id": ""}
        elif cid == speaker and listener and listener != speaker:
            out[cid] = {"kind": "person", "id": listener}
        elif speaker and cid != speaker:
            out[cid] = {"kind": "person", "id": speaker}
        elif others:
            out[cid] = {"kind": "person", "id": (subject if subject in others else others[0])}
    for part in GAZE_SPLIT.split(str(override or "")):
        who, sep, what = part.replace("：", ":").replace("→", ":").replace("=", ":").partition(":")
        cid = ctx.resolve(who.strip()) if sep else ""
        if not cid:
            continue
        what = what.strip()
        if what in ("镜头", "观众", "camera", "lens"):
            out[cid] = {"kind": "lens", "id": ""}
        elif ctx.resolve(what):
            out[cid] = {"kind": "person", "id": ctx.resolve(what)}
        elif ctx.prop_id(what):
            out[cid] = {"kind": "prop", "id": ctx.prop_id(what)}
    return out


#: EMPTY_PLACE_HAND_V1 (Mac line L01 E02 S01-12, 2026-12-09): 「云锦恒.右手（展开）」 is a person's hand, tracked by the
#: prop's holder / hand -- listed as an empty place it said "云锦恒.右手（展开） is empty" next to "the fan is in 云锦恒's
#: right hand".  A hand is never an empty set place (whose hands are empty is said by the hands sentence).
_HAND_PLACE = re.compile(r"[.．](?:左手|右手|双手|两手|手)")


#: CONTAINER_NOT_EMPTY_V1 (焚骨宴 E14 S03, 2026-12-15): the seal paper leaves 「加封箱」 while the salt is 「加封箱内」; the two
#: words are one place, and the keyframe was told the box held the salt and that it was empty
_PLACE_SIDE = (("in", "内里中"), ("on", "上面"), ("by", "旁边侧前后"))


def _place_key(place: str) -> tuple[str, str]:
    """(the thing, which side of it: in / on / by, '' when the writer only names the thing)."""
    text = re.sub(r"(?:之)?(内|里|中|上|下|旁|边|侧|前|后|面)(?:面|边|侧|部)?$", r"\1", str(place or "").strip())
    for side, chars in _PLACE_SIDE:
        if len(text) > 1 and text[-1] in chars:
            return text[:-1], side
    return text, ""


def _occupied(place: str, used: set[str]) -> bool:
    """Something is at ``place``, also when it was put there in other words (「箱」 / 「箱内」 / 「箱里面」)."""
    thing, side = _place_key(place)
    return any(thing == other and (side == at or not side or not at) for other, at in map(_place_key, used))


def _snapshot(people: dict[str, dict[str, str]], props: dict[str, dict[str, str]], set_state: dict[str, str],
              gaze: dict[str, dict[str, str]], places: set[str]) -> dict[str, Any]:
    used = {state.get("place") for state in props.values() if state.get("place")}
    return {"people": {cid: {"where": state.get("where", ""), "posture": state.get("posture", ""),
                             **({"gaze": gaze[cid]} if cid in gaze else {})} for cid, state in people.items()},
            "props": {pid: {k: v for k, v in state.items() if v} for pid, state in props.items() if not state.get("covered")},
            "set": dict(set_state), "empty_places": sorted(p for p in places if p and p not in used and not _occupied(p, used)
                                                           and not _HAND_PLACE.search(p))}


def _out_of_frame(state: dict[str, Any], row: dict[str, str], ctx: Ctx) -> bool:
    """HELD_OFF_FRAME_V1 (ROAN "Everyday finds" E02, 2026-12-16): what somebody outside this frame holds is not in it --
    "plates在Jo左手里" in a two-shot of Lead and Len asks for a third person's hand -- nor is what lies on it."""
    if not state.get("people"):
        return False
    held = {p for p, r in (state.get("props") or {}).items() if r.get("holder") and r["holder"] not in state["people"]}
    return bool((row.get("holder") and row["holder"] not in state["people"])
                or (row.get("place") and on_a_prop(ctx, row["place"])[1] in held and held))


def _with_set_desc(state: dict[str, Any], desc: dict[str, str]) -> dict[str, Any]:
    state["set_desc"] = {k: desc.get(k, "") for k in state.get("set") or {}}
    return state


#: PROP_NOUN_BEFORE_VERB_V1 (El hombre de España E01, 2026-12-15): a description written as a sentence ("A cream-colored
#: hotel note has only a blue printed letterhead ...", "the old style metal key has a worn leather tag attached") named
#: the prop by its whole first clause -- "holds the cream-colored hotel note has only ... in the left hand", "the
#: old style metal key has a worn leather key tag attached is now in Choi Minsu's hand".  The name stops at the verb.
NOUN_VERB_CUT = re.compile(r"\s+(?:has|have|had|is|are|was|were|bears|shows|carries|lies|sits|reads|stays|remains"
                           r"|looks|appears|becomes|gets)\b", re.I)


def noun_before_verb(text: str) -> str:
    """'cream-colored hotel note has only a blue letterhead' -> 'cream-colored hotel note'."""
    head = NOUN_VERB_CUT.split(_clean(text), maxsplit=1)[0].strip()
    return head or _clean(text)


def _prop_name_en(ctx: Ctx, pid: str) -> str:
    row = ctx.row(pid)
    # the writer's description translated like the ledger row's what_en (_prop_row): CAST_PROPS rows rarely carry
    # description_en, and every start-frame fact read "Zhao Liu's both hands holds the prop" (焚骨宴 E01 2026-12-04)
    desc_en = _clean(row.get("description_en")) or (
        _english(ctx, "prop", _clean(row.get("description") or row.get("name")), pid) if row else "")
    chunks = [c.strip() for c in re.split(r"[,;]|\.(?:\s|$)", re.sub(r"^(?:a|an|the|one)\s+", "", desc_en, flags=re.I))
              if c.strip()]
    name = _clean(row.get("name_en")) or (noun_before_verb(chunks[0]) if chunks else "")
    if not _clean(row.get("name_en")) and len(name.split()) == 1 and len(chunks) > 1 and not re.search(
            r"(?i)\b(?:sword|blade|saber|sabre|dagger|knife|bow|arrow|fan|mask|staff|spear|whip|cup|bowl|letter)\b$",
            name):
        # "narrow, straight sword ..." named the prop "narrow" ("the narrow ends in Su Ran's left hand", Mac line L02)
        name = f"{name}, {chunks[1]}"
    name = _creature_en(ctx, row, name)
    if str(row.get("kind") or "").upper() == "CREATURE":
        name = re.sub(r"\s+form$", "", name, flags=re.I)
    return re.sub(r"^(?:a|an|the)\s+", "", name, flags=re.I) or "prop"


def _target_en(ctx: Ctx, target: dict[str, str]) -> str:
    if target.get("kind") == "person":
        return ctx.en_name(target["id"])
    if target.get("kind") == "prop" and target.get("id"):
        return "the " + _prop_name_en(ctx, target["id"])
    return ""


def _target_zh(ctx: Ctx, target: dict[str, str]) -> str:
    if target.get("kind") == "person":
        return ctx.name(target["id"])
    if target.get("kind") == "prop" and target.get("id"):
        return _clean(ctx.row(target["id"]).get("name"))
    return ""


#: a clause of a set item's English description that narrates a state or a move (", being pushed open from outside",
#: ", with its bolt fastened from the inside"): the state is the ledger's, so the noun never carries one -- "the gate,
#: being pushed open from outside stays closed" read as a contradiction (焚骨宴 E10-S01-08, SET_STATE_FROM_ACTION_V1)
_NOUN_STATE_CLAUSE = re.compile(r"\s*,\s*[^,]*\b(?:open(?:ed|s|ing)?|clos(?:ed|es|ing)|shut|ajar|bolt(?:ed)?|latch(?:ed)?|"
                                r"lock(?:ed)?|push(?:ed|ing)?|pull(?:ed|ing)?|half[- ]?way)\b[^,]*", re.I)


def set_noun_en(noun: str) -> str:
    """The set item's English noun without a clause that narrates its state (:data:`_NOUN_STATE_CLAUSE`)."""
    noun = str(noun or "").strip()
    out = _NOUN_STATE_CLAUSE.sub("", noun).strip().rstrip(",.")
    out = re.sub(r"^(?:at|by|beside|near)\s+", "", out, flags=re.I)
    return out or noun


def _set_en(ctx: Ctx, key: str, desc: str, where: str) -> str:
    return set_noun_en(_english(ctx, "blocking", desc, where)) if desc else ("the door" if "门" in key else key)


_LYING = re.compile(r"^(?:lying|standing|resting)\s+", re.I)


def state_brief_en(state: dict[str, Any], ctx: Ctx, where: str, *, pov: bool = False) -> list[str]:
    """The START (or any) state as plain English facts for the start-frame image edit, the pre-video check and the H3
    prompt: positions / posture / facing + gaze target, every prop's holder or place, places that are EMPTY, the set
    (door) state.  No inner state, no spoken words."""
    out: list[str] = []
    if not pov:
        for cid, row in (state.get("people") or {}).items():
            label = ctx.en_name(cid)
            if row.get("hands_only"):
                out.append(f"only {label}'s hand and forearm are in the frame, no face and no body")
                continue
            where_en = _english(ctx, "blocking", row.get("where", ""), where).rstrip(".")
            posture = POSTURE_EN.get(row.get("posture") or "", "")
            target = row.get("gaze") or {}
            if target.get("kind") == "lens":
                look = "looking straight into the camera"
            else:
                tgt = _target_en(ctx, target)
                look = (f"head and shoulders turned three-quarter toward {tgt}, eyes on {tgt}, not looking at the camera"
                        if tgt else "eyes away from the camera")
            place = where_en if where_en else posture
            if posture and where_en and posture.split()[0] not in where_en.lower():
                place = f"{posture}, {where_en}"
            out.append(f"{label} is {place + ', ' if place else ''}{look}")
    for pid, row in (state.get("props") or {}).items():
        if not pov and _out_of_frame(state, row, ctx):
            continue
        name = _prop_name_en(ctx, pid)
        if row.get("holder"):
            out.append(f"{ctx.en_name(row['holder'])}'s {_hand(row.get('hand'))} holds the {name}")
        elif row.get("place"):
            out.append(f"the {name} is {_english(ctx, 'place', row['place'], where).rstrip('.')}")
    for key, value in (state.get("set") or {}).items():
        noun = _set_en(ctx, key, (state.get("set_desc") or {}).get(key, ""), where)
        noun = re.sub(r"^(?:a|an|the)\s+", "", noun.rstrip("."), flags=re.I)
        out.append(f"the {noun} is {value}" + (" -- shut, nobody in it" if value == "closed" else ""))
    for place in state.get("empty_places") or []:
        place_en = _english(ctx, "place", place, where).rstrip(".")
        place_en = _LYING.sub("", place_en)
        if place_en:
            out.append(f"nothing at all is {place_en} (it is empty)")
    return out


PROP_LOOK_ZH_MAX = 24


def prop_look_zh(ctx: Ctx, pid: str) -> str:
    """The prop's short look for a keyframe: the description's first clause (<= PROP_LOOK_ZH_MAX characters), or the
    lifecycle phase in force.  '' when the description adds nothing."""
    row = ctx.row(pid)
    life = ctx.lifecycle(pid)
    phase = (getattr(ctx, "prop_phase", None) or {}).get(pid, "") if life else ""
    if phase and life.get("before_zh"):
        text = life["after_zh"] if phase == "after" else life["before_zh"]
        return re.sub(r"^(?:一|两|三)[张块只把个件本支盒枚封卷片条根顶]", "", text)[:90]
    desc = re.sub(r"^(?:一|两|三)[张块只把个件本支盒枚封卷片条根顶]", "", _clean(row.get("description")))
    first = re.split(r"[，,；;。]", desc, maxsplit=1)[0].strip()
    return first if first and len(first) <= PROP_LOOK_ZH_MAX else ""


def state_brief_zh(state: dict[str, Any], ctx: Ctx) -> list[str]:
    out: list[str] = []
    for cid, row in (state.get("people") or {}).items():
        target = row.get("gaze") or {}
        look = "直视镜头" if target.get("kind") == "lens" else (
            f"侧身朝向{_target_zh(ctx, target)}，视线落在{_target_zh(ctx, target)}，不看镜头" if _target_zh(ctx, target)
            else "不看镜头")
        who, where = ctx.name(cid), row.get("where") or ""
        if row.get("hands_only"):
            out.append(f"画面里只有{who}的手和小臂，不见脸和身体")
            continue
        out.append(f"{who}{' ' if re.match(r'[A-Za-z]', where) and re.search(r'[A-Za-z]$', who) else ''}{where}，{look}")
    for pid, row in (state.get("props") or {}).items():
        if _out_of_frame(state, row, ctx):
            continue
        name = _clean(ctx.row(pid).get("name"))
        # PROP_LOOK_IN_START_ZH_V1 (Red Chief E01 VU-012: 「地精在院内草丛」 drew a live goblin for the toppled gnome
        # ornament; El hombre de España S02-07: 「便签」 drew a yellow blank slip for the cream hotel note): a keyframe
        # is drawn on its own, so the prop's look (and its phase, PROP_LIFECYCLE_STATE_V1) rides with its name
        look = prop_look_zh(ctx, pid)
        if look and look != name:
            name = f"{name}（{look}）"
        hand = {"left": "左手", "right": "右手", "both": "双手"}.get(row.get("hand") or "", "手")
        if row.get("holder"):
            out.append(f"{name}在{ctx.name(row['holder'])}{hand}里")
        elif row.get("place"):
            out.append(f"{name}在{row['place']}")
    out += [f"{(state.get('set_desc') or {}).get(k) or k}{SET_STATES_ZH.get(v, v)}" for k, v in
            (state.get("set") or {}).items()]
    out += [f"{p}空着，什么都没有" for p in state.get("empty_places") or []]
    return out


def state_changes_en(start: dict[str, Any], end: dict[str, Any], ctx: Ctx, where: str) -> list[str]:
    """What is different at the END: a door that opened / closed, a prop that moved (so the next shot starts there)."""
    out: list[str] = []
    for key, value in (end.get("set") or {}).items():
        if (start.get("set") or {}).get(key) != value:
            noun = re.sub(r"^(?:a|an|the)\s+", "", _set_en(ctx, key, (end.get("set_desc") or {}).get(key, ""),
                                                             where).rstrip("."), flags=re.I)
            out.append(f"the {noun} is {value} by the end")
    for pid, row in (end.get("props") or {}).items():
        if (start.get("props") or {}).get(pid) != row:
            if _out_of_frame(end, row, ctx):
                continue  # HELD_OFF_FRAME_V1: somebody who is not in this frame has picked it up
            name = _prop_name_en(ctx, pid)
            if row.get("holder"):
                out.append(f"the {name} ends in {ctx.en_name(row['holder'])}'s {_hand(row.get('hand'))}")
            elif row.get("place"):
                place = _english(ctx, "place", row["place"], where).rstrip(".") or (
                    "on the ground" if GROUND.fullmatch(row["place"]) else "")
                if place:
                    out.append(f"the {name} ends {place[:1].lower() + place[1:]}")
    return out


def short_name_en(ctx: Ctx, pid: str) -> str:
    """The prop's noun ("narrow, straight sword", "paper packet", a drawn weapon's "sword"), never its description."""
    row = ctx.row(pid)
    if row.get("declared_in") == "continuity_inferred":
        return re.split(r"\s+that belongs", _clean(row.get("name_en")))[0] or "weapon"
    return re.split(r"\s+(?:with|containing|that|which|whose|made of|its|wound|kept)\b", _prop_name_en(ctx, pid),
                    maxsplit=1)[0]


def handovers_en(moves: list[dict[str, str]], end: dict[str, Any], ctx: Ctx) -> list[str]:
    """PROP_HANDOVER_V1: the hand-overs a shot performs, as visible actions (who gives, who takes, which hand, whose
    hand is empty afterwards); a throw-down and a draw are stated the same way."""
    out = []
    for move in moves or []:
        name = short_name_en(ctx, move["prop"])
        row = (end.get("props") or {}).get(move["prop"]) or {}
        hand = _hand(row.get("hand"))
        if move["kind"] in ("explicit", "inferred"):
            giver, taker = ctx.en_name(move["from"]), ctx.en_name(move["to"])
            out.append(f"{taker} takes the {name} out of {giver}'s hand into {taker}'s {hand}; from then on "
                       f"{giver} no longer holds it")
        elif move["kind"] == "own":
            giver, taker = ctx.en_name(move["from"]), ctx.en_name(move["to"])
            other = short_name_en(ctx, move["instead_of"])
            out.append(f"what {taker} wields here is {taker}'s own {name} in the {hand}, never {giver}'s {other}; "
                       f"{giver} keeps holding the {other}")
        elif move["kind"] == "drawn":
            who = ctx.en_name(move["to"])
            out.append(f"{who} draws {who}'s own {name} from the scabbard at the waist into the {hand}")
        elif move["kind"] == "dropped":
            out.append(f"{ctx.en_name(move['from'])} throws the {name} down; it lies on the ground from then on and "
                       f"{ctx.en_name(move['from'])} never holds it again")
    return out


def state_holds_en(start: dict[str, Any], end: dict[str, Any], ctx: Ctx, where: str) -> list[str]:
    """Set items (doors / windows) that do NOT change in the shot: stated as holding for the whole clip (lab E20 v2
    2026-11-30: a door H3 opened by itself at the end of S04-01 was shut again at the start of S04-02)."""
    out = []
    for key, value in (start.get("set") or {}).items():
        if (end.get("set") or {}).get(key) == value:
            noun = re.sub(r"^(?:a|an|the)\s+", "", _set_en(ctx, key, (start.get("set_desc") or {}).get(key, ""),
                                                             where).rstrip("."), flags=re.I)
            out.append(f"the {noun} stays {value} for the whole clip")
    return out


def plate_brief(scene_set: dict[str, str], set_state: dict[str, str], prop_names_en: list[str],
                set_en: dict[str, str] | None = None) -> str:
    """The location plate: the empty room -- no people, NO movable props, every door / window in its default state;
    props and doors are added per shot from the ledger (the plate never carries a later prop layout)."""
    doors = [f"the {(set_en or {}).get(k) or 'door'} is {v}" for k, v in set_state.items()]
    return ("Empty location plate: no people and none of the movable props"
            + (f" ({', '.join(prop_names_en)})" if prop_names_en else "")
            + " -- shelves and tables bare except fixed furniture; "
            + ("; ".join(doors) + "." if doors else "doors in their closed default state."))


def _creature_en(ctx: Ctx, row: dict[str, Any], text: str) -> str:
    """A CREATURE that is someone's other form is described as the creature, never with the person's name (Mac line
    L01: "the Shang Yujin in his small black dragon form" invites the man into the frame)."""
    if str(row.get("kind") or "").upper() != "CREATURE" or not text:
        return text
    owner = ctx.resolve(_clean(row.get("owner"))) or _clean(row.get("owner"))
    owner_en = _clean(ctx.en_name(owner)) if owner else ""
    if not owner_en or owner_en == owner:
        return text
    out = re.sub(rf"^(?:the\s+)?{re.escape(owner_en)}(?:'s)?\s+(?:in\s+(?:his|her|its|their)\s+)?", "", text, flags=re.I)
    if out == text:
        return text
    out = re.sub(r"^([^,]*?)\s+form(?=,|$)", r"\1", out, flags=re.I)
    return out[:1].lower() + out[1:]


# =========================================================================== prop lifecycle + carried body marks
#: PROP_LIFECYCLE_STATE_V1 (El hombre de España E01, 2026-12-15): the writer described a note whose state changes
#: ("起初无手写内容，Seongsil落笔后才出现假名 Lee Tae-ri…" / "no handwriting at first; after Han Seongsil writes on it,
#: the false name … appear"), and that ONE string reached every shot -- the note was drawn already written at 39 s,
#: 16 s before she wrote it.  A description with a before / after phase is split; each shot carries the phase in force
#: (before / changing / after), from the first shot whose action does the change to the prop on.
LIFECYCLE_ZH = re.compile(r"^(?P<base>.*?)[，,；;\s]*(?:起初|最初|一开始|开始时|原本|本来)(?P<init>[^；;。]*?)[，,；;]\s*"
                          r"(?P<trigger>[^，,；;。]{1,24}?)(?:之后|以后|后)(?:才|便|就)?(?P<result>[^；;。]+)[。]?$")
LIFECYCLE_EN_INIT = re.compile(r"\s*\b(?:at first|initially|to begin with|at the start|until then)\b", re.I)
LIFECYCLE_EN_AFTER = re.compile(r"^(?:but\s+)?(?:after|once|when)\s+(?P<trigger>[^,]+?),\s*(?P<result>.+?)\.?$", re.I)
#: change families: (zh verbs, English trigger words)
CHANGE_FAMILIES = {
    # never the bare 签: it is the prop's own noun in 便签 / 木签 / 标签 / 书签 (the note "changed" when it was drawn)
    "write": (("写", "落笔", "签字", "签名", "签下", "签上", "填上", "填写", "记下"), ("writ", "sign", "fills in", "jots")),
    "tear": (("撕",), ("tear", "tore", "rip")),
    "open": (("打开", "拆开", "展开", "揭开", "掀开", "拧开"), ("open", "unfold", "unwrap")),
    "break": (("折断", "摔碎", "打碎", "砸碎", "掰断", "碎了", "断了"), ("break", "broke", "shatter", "snap", "smash")),
    "light": (("点燃", "点着", "点亮", "点上"), ("light", "lit", "ignit")),
    "burn": (("烧",), ("burn",)),
    "fold": (("折起", "折好", "对折", "叠起", "叠好", "折成"), ("fold",)),
    "wet": (("浸湿", "泼湿", "打湿", "浸透"), ("soak", "wet", "drench")),
    "stain": (("染上", "沾上", "染红", "溅上"), ("stain", "splash", "spatter")),
}
#: a change verb that is only waited for / denied (「等她落笔」「还没写」) does not do the change
_CHANGE_NOT_YET = re.compile(r"(?:等|待|要|准备|打算|还没|没有|没|未|别|不|尚未)\s*\S{0,2}$")


def prop_lifecycle(desc_zh: str, desc_en: str) -> dict[str, Any] | None:
    """{before_zh, after_zh, before_en, after_en, change_en, family} for a description with a before / after phase;
    None otherwise.  The English twin is split only when it states the same two phases; else it stays whole."""
    m = LIFECYCLE_ZH.match(_clean(desc_zh))
    family = ""
    out: dict[str, Any] = {}
    if m:
        base = m.group("base").rstrip("，,；; ")
        out.update(before_zh=f"{base}，{m.group('init').strip()}".strip("，"),
                   after_zh=f"{base}，{m.group('result').strip()}".strip("，"))
        family = next((f for f, (zh, _en) in CHANGE_FAMILIES.items() if any(v in m.group("trigger") for v in zh)), "")
    en = _clean(desc_en)
    split = re.split(r"\s*;\s*|\.\s+(?=(?:but\s+)?(?:after|once|when)\b)", en, maxsplit=1)
    if len(split) == 2 and LIFECYCLE_EN_INIT.search(split[0]) and LIFECYCLE_EN_AFTER.match(split[1].strip()):
        after = LIFECYCLE_EN_AFTER.match(split[1].strip())
        before_en = LIFECYCLE_EN_INIT.sub("", split[0]).strip().rstrip(",;. ")
        noun = noun_before_verb(re.split(r"\s*,\s*", before_en)[0])
        result = re.sub(r"\s+(?:appears?|shows?|emerges?|(?:is|are) (?:visible|written|there))$", "",
                        after.group("result").rstrip(". "), flags=re.I)
        out.update(before_en=before_en, after_en=f"{noun}, now with {result}",
                   change_en=f"as {after.group('trigger').strip()}, {after.group('result').rstrip('. ')}")
        family = family or next((f for f, (_zh, words) in CHANGE_FAMILIES.items()
                                 if any(w in after.group("trigger").lower() for w in words)), "")
    if not family or not (out.get("before_zh") or out.get("before_en")):
        return None
    out["family"] = family
    return out


def change_done_in(texts: Iterable[str], family: str) -> bool:
    """True when a text of the shot DOES the family's change (a verb not only waited for or denied)."""
    verbs = CHANGE_FAMILIES.get(family, ((), ()))[0]
    for text in texts:
        text = _clean(text)
        for verb in verbs:
            for hit in re.finditer(re.escape(verb), text):
                if not _CHANGE_NOT_YET.search(text[max(0, hit.start() - 6):hit.start()]):
                    return True
    return False


def lifecycle_phases(ctx: "Ctx", texts: list[str], staged: Iterable[str]) -> dict[str, str]:
    """{prop_id: before | changing | after} for this shot (episode-wide memory in ``ctx.carry['changed_props']``).
    A prop changes in the first shot that stages it (named / held) and whose action does its family's change."""
    changed: set[str] = ctx.carry.setdefault("changed_props", set())
    staged = set(staged)
    out: dict[str, str] = {}
    for pid, row in ctx.prop_rows.items():
        life = ctx.lifecycle(pid)
        if not life:
            continue
        if pid in changed:
            out[pid] = "after"
        elif pid in staged and change_done_in(texts, life["family"]):
            out[pid] = "changing"
            changed.add(pid)
        else:
            out[pid] = "before"
    return out


#: CARRIED_BODY_MARKS_V1 (Ransom of Red Chief E01, 2026-12-15: a brick hit Bill's left eye at 64.5 s and the next
#: shots showed a clean eye -- the continuity state had places / postures / props but no body state): an injury an
#: action deals stays on that person in every later shot of the episode -- the keyframe start state and the H3
#: prompt both say it.  Read from the screenplay's own action text; free.
BODY_PARTS = {"左眼": "left eye", "右眼": "right eye", "双眼": "eyes", "眼眶": "eye socket", "眼角": "eye corner",
              "额头": "forehead", "额角": "temple", "嘴角": "mouth corner", "嘴唇": "lip", "鼻梁": "nose bridge",
              "鼻子": "nose", "左脸": "left cheek", "右脸": "right cheek", "脸颊": "cheek", "下巴": "chin",
              "颧骨": "cheekbone", "耳朵": "ear", "脖子": "neck", "后脑": "back of the head", "手背": "back of the hand",
              "手掌": "palm", "手臂": "arm", "胳膊": "arm", "肩膀": "shoulder", "膝盖": "knee", "小腿": "shin",
              "脚背": "instep", "脚踝": "ankle"}
_PART_RE = "|".join(sorted(BODY_PARTS, key=len, reverse=True))
_HIT_RE = r"(?:砸中|打中|击中|正中|命中|砸在|打在|撞在|磕在|踢中|划伤|割伤|砍中|刺中|咬伤|抓伤|划破|割破|擦破|烫伤|打肿)"
_CUT_HIT = re.compile(r"划|割|砍|刺|咬|抓")
_WOUND_RE = r"(?:红肿|肿起|肿了|青紫|乌青|淤青|流血|出血|渗血|破皮|擦伤|受伤|带伤|裂开|血)"
_NO_WOUND = re.compile(r"(?:未|没|没有|尚未|不|无)")


def body_marks_in(texts: Iterable[str], people: dict[str, list[str]]) -> list[dict[str, str]]:
    """[{cid, part, zh, en_state}] the texts deal: '<hit verb> … <name><part>' or '<name><part> … <wound word>'.
    ``people`` maps a cid to its names (zh name + aliases).  Pure."""
    out: list[dict[str, str]] = []
    for text in texts:
        for clause in re.split(r"[，。；;！!？?]", _clean(text)):
            for cid, names in people.items():
                for name in [n for n in names if n]:
                    for m in re.finditer(rf"{re.escape(name)}的?(?P<part>{_PART_RE})", clause):
                        part = m.group("part")
                        before, after = clause[:m.start()], clause[m.end():]
                        hit = re.search(_HIT_RE + r"[^，]{0,4}$", before)
                        wound = re.match(rf"(?P<lead>[^，]{{0,4}}?)(?P<w>{_WOUND_RE})", after)
                        if wound and _NO_WOUND.search(wound.group("lead")):  # 「左眼尚未受伤」
                            wound = None
                        if not hit and not wound:
                            continue
                        cut = bool((hit and _CUT_HIT.search(hit.group(0))) or (wound and "血" in wound.group("w")))
                        row = {"cid": cid, "part": part,
                               "zh": f"{part}{'有伤口、带血' if cut else '受伤红肿'}",
                               "en_state": "cut and bloodied" if cut else "bruised, red and swollen"}
                        if not any(r["cid"] == cid and r["part"] == part for r in out):
                            out.append(row)
    return out


def carry_body_marks(ctx: "Ctx", texts: list[str], cids: Iterable[str]) -> dict[str, list[dict[str, str]]]:
    """The marks in force at this shot's START (episode-wide ``ctx.carry['marks']``), then records what this shot
    deals (it shows from the next shot on; the shot itself plays the hit)."""
    marks: dict[str, list[dict[str, str]]] = ctx.carry.setdefault("marks", {})
    start = {cid: list(rows) for cid, rows in marks.items() if rows}
    people = {cid: [ctx.name(cid)] + list(ctx.aliases(cid)) for cid in cids}
    for row in body_marks_in(texts, people):
        rows = marks.setdefault(row["cid"], [])
        if not any(r["part"] == row["part"] for r in rows):
            rows.append({"part": row["part"], "zh": row["zh"],
                         "en": f"{ctx.en_name(row['cid'])}'s {BODY_PARTS[row['part']]} is {row['en_state']}"})
    return start


def _prop_row(ctx: Ctx, pid: str, start: dict[str, str], end: dict[str, str], where: str) -> dict[str, Any]:
    row = ctx.row(pid)
    desc_en = _creature_en(ctx, row, _clean(row.get("description_en")) or (
        _english(ctx, "prop", _clean(row.get("description") or row.get("name")), pid)))
    life = ctx.lifecycle(pid)
    phase = (getattr(ctx, "prop_phase", None) or {}).get(pid, "") if life else ""
    if phase and life.get("before_en"):  # PROP_LIFECYCLE_STATE_V1: the phase in force, never the whole lifecycle
        desc_en = life["after_en"] if phase == "after" else life["before_en"]
    out = {"prop_id": pid, "name": _clean(row.get("name")), **({"what_en": desc_en} if desc_en else {}),
           **({"name_en": _prop_name_en(ctx, pid)} if desc_en or _clean(row.get("name_en")) else {}),
           "start": {k: v for k, v in start.items() if v}, "end": {k: v for k, v in end.items() if v}}
    look = prop_look_zh(ctx, pid)  # the look a keyframe names the prop with (state_brief_zh), for a holder added later
    if look and look != out["name"]:
        out["look_zh"] = look
    if phase:
        out["state_phase"] = phase
        if phase == "changing" and life.get("change_en"):
            out["change_en"] = life["change_en"]
    for key, state in (("start", start), ("end", end)):
        if state.get("place"):
            out[key]["place_en"] = _english(ctx, "place", state["place"], where)
    return out


# =========================================================================== English rendering (H3)
def _hand(value: str) -> str:
    return HAND_EN.get(str(value or ""), "hand")


def _what(row: dict[str, Any]) -> str:
    what = _clean(row.get("what_en")) or "the prop"
    what = re.sub(r"^(?:a|an|the)\s+", "", what, flags=re.I)
    return "the " + what[:1].lower() + what[1:]


def prop_sentence(rows: list[dict[str, Any]], labels: dict[str, str]) -> str:
    """'The same objects all through: Ashi's right hand holds the dark incense beads; the bronze hand mirror lies
    face down on the table.' -- where each staged prop is at the first frame (holder / hand, else its place)."""
    parts = []
    for row in rows:
        start = row.get("start") or {}
        holder = labels.get(start.get("holder") or "")
        if holder:
            parts.append(f"{holder}'s {_hand(start.get('hand'))} holds {_what(row)}")
        elif start.get("place_en"):
            parts.append(f"{_what(row)} is {start['place_en'].rstrip('.')}")
    if not parts:
        return ""
    return ("Each object stays the same single object, with the same shape, from the first frame to the last: "
            + "; ".join(parts) + ".")


def blocking_sentence(block: dict[str, Any], labels: dict[str, str]) -> str:
    rows = []
    for cid, state in (block.get("people") or {}).items():
        label = labels.get(cid)
        where = _clean(state.get("where_en")).rstrip(".")
        if label and where:
            rows.append(f"{label} is {where[:1].lower() + where[1:]}" if not where.lower().startswith(
                label.lower()) else where)
    return ("Positions in the room: " + "; ".join(rows) + ".") if rows else ""


def posture_sentence(block: dict[str, Any], labels: dict[str, str]) -> str:
    """Specific posture continuity in place of the generic hold: who stays seated / standing, and the ONE posture
    change an action makes (the blocking state's own)."""
    stays, moves = [], []
    changes = block.get("posture_changes") or {}
    for cid, state in (block.get("people") or {}).items():
        label = labels.get(cid)
        if not label:
            continue
        if cid in changes:
            to = POSTURE_EN.get(changes[cid].get("to") or "", "")
            if to:
                moves.append(f"{label} goes from {POSTURE_EN.get(changes[cid].get('from') or '', 'the first-frame pose')}"
                             f" to {to} during the clip")
            continue
        stay = POSTURE_STAY_EN.get(state.get("posture") or "")
        if stay:
            stays.append(f"{label} {stay}")
    text = "; ".join(moves + stays)
    return (text + "; nobody else changes posture.") if text else ""


def ledger_own_start_units(units: list[dict[str, Any]], contract: dict[str, Any]) -> set[str]:
    """Video units whose first shot opens on its own ledger-checked keyframe (``start_frame_source:
    LEDGER_KEYFRAME``): the S6 wave must not bind the previous unit's tail as their start frame."""
    source = {}
    for shot in (contract or {}).get("shots") or []:
        block = ((shot.get("prompt_spec") or {}).get("continuity") or {}) if isinstance(shot, dict) else {}
        if block.get("start_frame_source"):
            source[str(shot.get("shot_id"))] = block["start_frame_source"]
    out = set()
    for unit in units or []:
        ids = [str(x) for x in unit.get("editorial_shot_ids") or unit.get("shot_ids") or []]
        chunk = unit.get("scene_chunk") if str(unit.get("h3_unit_model") or "") == "SCENE_CHUNK" else None
        if chunk:  # SCENE_CHUNK: only a chain's first chunk opens on its own ledger keyframe
            if int(chunk.get("chunk_index") or 1) == 1 or chunk.get("own_keyframe"):  # MOVEMENT_EXCHANGE_V1
                out.add(str(unit.get("unit_id")))
            continue
        if ids and source.get(ids[0]) == "LEDGER_KEYFRAME":
            out.add(str(unit.get("unit_id")))
    return out


def ledger_tail_sources(units: list[dict[str, Any]], contract: dict[str, Any]) -> dict[str, str]:
    """{unit_id: unit whose real tail it opens on} for ``PREVIOUS_TAIL`` shots that continue across a point-of-view
    cutaway (the source is not the immediately previous unit)."""
    tail_of = {}
    for shot in (contract or {}).get("shots") or []:
        block = ((shot.get("prompt_spec") or {}).get("continuity") or {}) if isinstance(shot, dict) else {}
        if block.get("start_frame_source") == "PREVIOUS_TAIL" and block.get("start_frame_tail_of"):
            tail_of[str(shot.get("shot_id"))] = str(block["start_frame_tail_of"])
    unit_of_last = {}
    for unit in units or []:
        ids = [str(x) for x in unit.get("editorial_shot_ids") or unit.get("shot_ids") or []]
        if ids:
            unit_of_last[ids[-1]] = str(unit.get("unit_id"))
    out = {}
    for unit in units or []:
        ids = [str(x) for x in unit.get("editorial_shot_ids") or unit.get("shot_ids") or []]
        if str(unit.get("h3_unit_model") or "") == "SCENE_CHUNK":
            continue  # a chunk opens on the previous chunk of its chain (the grouping predecessor)
        if ids and tail_of.get(ids[0]) in unit_of_last:
            out[str(unit.get("unit_id"))] = unit_of_last[tail_of[ids[0]]]
    return out


CONTINUOUS_MOTION = ("The movement is continuous from the first frame to the last; nobody settles into a still pose, "
                     "and the clip ends while the motion is still under way.")


#: an entry the screenplay compiler carried over from the previous shot (CONTINUITY_V1 / the compiler fallback)
_CARRIED_ENTRY_HEADS = ("承上一拍动作：", "承上一拍动作:", "承上一拍：", "承上一拍:")


def empty_frame_entry(spec: dict[str, Any], entry: str, completion: str) -> str:
    """INSERT_NO_CARRIED_BODY_V1 (焚骨宴 E10-S02-06, 2026-12-11) for contracts compiled before the compiler fix (an
    in-flight episode never recompiles after its paid stages): a frame with nobody in it (no visible cast row) whose
    entry is the previous shot's carried action (「承上一拍动作：一根指头按在断口痕旁边」) starts on the thing it shows
    instead -- the key moment's seen text, else its own completion.  Any other entry is returned unchanged."""
    if not str(entry or "").startswith(_CARRIED_ENTRY_HEADS):
        return entry
    if any(isinstance(m, dict) and (m.get("character_id") or m.get("character"))
           and str(m.get("face_visibility") or "").upper() != "OFFSCREEN_VOICE_ONLY" for m in spec.get("cast") or []):
        return entry
    key = ((spec.get("continuity") or {}).get("key_moment") or {}) if isinstance(spec.get("continuity"), dict) else {}
    seen = str(key.get("seen") or "").strip().rstrip("。")
    done = re.sub(r"^(?:收在动作中|动作完成后|动作进行中)[：:]", "", str(completion or "")).strip().rstrip("。")
    return seen or done or entry
