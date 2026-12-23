#!/usr/bin/env python3
"""ACTION_KINDS_V1: an action beat carries the motion words of its KIND (Mac test line L03 E01, owner review
2026-12-08: 「动作戏完全没有动作的感觉——像对话戏，没有动作、看不到冲击和伤，人倒下去像木板一样直挺挺」).

ACTION_BEATS_V1 (action_beats.py) gives a fight its own beats and seconds; it says nothing about what a gunshot, a
thrown knife or a fall LOOKS like, so H3 drew the result in place (the shooter calmly aiming, the man already
down) and tipped bodies over like planks.  This layer is a small vocabulary, appended to the beat's H3 shot text
and its keyframe prompt, picked by the beat's kind:

* :func:`classify` -- the kinds of one beat from its action / reaction text (zh + en): ``firearm``, ``thrown``,
  ``blade``, ``hand`` (hand-to-hand / grapple), ``energy`` (spell, qi, shockwave) and ``fall`` (knockdown, a body
  driven back).  A thrown knife is ``thrown``, not ``blade``; a gun only counts when it is drawn, aimed or fired.
* :data:`VOCAB_EN` -- one short sentence per kind for the H3 shot (the shared shot structure is untouched).
* :data:`POSE_ZH` -- the keyframe's entry pose of the same kind (a still: the wind-up, never the result).
* :func:`intensity` / :func:`injury_sentence` -- visible injury per the series ``content_intensity``: ``full``
  (local test lines) shows the wound where the hit lands; ``platform`` (default) keeps it implied.
* :func:`is_aftermath` -- a scene card ``result_shot`` that is the action's aftermath (blood, a blade in a body,
  someone down) is carried into the scene's last shot.
* :func:`soft_sentence` -- a beat the provider refused (uncharged 424 on its task) is redone as the frame just
  before impact, the force carried by motion; never a gate, never an extra paid call of its own.

Free text only: no gate, no new paid call; a few dozen words per action shot.  Pure, stdlib only.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Iterable

POLICY_ID = "ACTION_KINDS_V1"
#: order = lead priority: the first impact kind names the exchange's consequence and camera move, so the attacking
#: spell leads the blade it comes from (剑尖点地 -> the formation) and the barrier that only receives comes last
KINDS = ("firearm", "thrown", "beast", "shockwave", "array", "energy", "blade", "hand", "barrier", "transform", "fall")
IMPACT_KINDS = frozenset({"firearm", "thrown", "blade", "hand", "beast", "array", "barrier", "shockwave", "energy"})
#: the spell kinds: each has its own path (a bolt travels, a shockwave radiates, a formation draws itself around the
#: target, a barrier takes the hit) and its own target result
SPELL_KINDS = frozenset({"array", "barrier", "shockwave", "energy"})
#: SPELL_BLADE_KINDS_V1 (Mac night run 2026-12-09, owner: 「看看是否能应用到枪战之外的另外两类画面」): the xianxia
#: line (L01) needs a spell's origin -> path -> impact, a formation that draws itself and clamps its target, a beast's
#: whole-body attack and a transformation played in stages -- not one generic "energy" sentence
SPELL_POLICY_ID = "SPELL_BLADE_KINDS_V1"

_I = re.IGNORECASE
PATTERNS: dict[str, re.Pattern[str]] = {
    # a gun in use -- drawn, aimed, fired -- not a gun tucked behind a waist
    "firearm": re.compile(
        r"开枪|开火|扣[下动]?扳机|扳机扣|枪响|枪声|射击|中弹|拔枪|抽[出]?枪|举枪|抬枪|"
        r"枪口[^，。；]{0,6}(?:对|指|抬|压|挪|转|顶|找)|(?:抽|拔)出[^，。；]{0,4}枪|"
        r"\b(?:fires?|firing|fired|shoots?|shooting|opens? fire|gunfire|gunshots?|pulls? the trigger|"
        r"squeezes? the trigger|muzzle|recoil|(?:draws?|raises?|levels?|aims?|points?) (?:a |the |his |her |their )?"
        r"(?:gun|pistol|revolver|rifle|handgun|shotgun)s?|(?:gun|pistol|handgun)s? (?:up|raised|levelled|leveled))\b",
        _I),
    "thrown": re.compile(
        r"掷|投出|甩出(?![^，。；]{0,3}(?:鞭|绳|索|链))|扔向|扔出|抛向|飞刀[^，。；]{0,6}(?:出|甩|飞|插|钉)|刀[^，。；]{0,4}(?:飞出|脱手)|手腕一抖|"
        r"\b(?:throws?|threw|thrown|hurls?|hurled|flings?|flung|tosses? (?:the|a) (?:knife|blade|dagger)|"
        r"flicks? (?:her|his|their) wrist|sends? the (?:knife|blade|dagger))\b", _I),
    "blade": re.compile(
        r"(?:刀|剑|匕首|刃|斧)[^，。；]{0,8}(?:砍|劈|刺|划|挑|斩|捅|割|抹|拉|削|架|格|撞|穿|钉|插)|"
        r"(?:砍|劈|刺|划|挑|斩|捅|割|削)[^，。；]{0,4}(?:向|进|中|开|断|在|过)|拔剑|"
        r"(?:剑|刀)尖[^，。；]{0,6}(?:压|刺|点|捅|扎|戳)进|沉腕一绞|(?<![扭])一绞|绞断|绞住|(?:劈|砍|斩|刺|捅)(?:下|出|来|去)|"
        r"(?:剑|刀)(?:刃|脊|锋|身)[^，。；]{0,6}(?:撞|擦|贴|压|格|架|砍|劈|划|抵)|"
        r"(?:扇|杖|棍|枪杆)[^，。；]{0,6}(?:抵上|抵住|顶住|架住|格开|格住|挡住|压住|撞上)|(?:扇骨|扇柄|扇面)[^，。；]{0,6}(?:架|格|压|挡|撞|抵)|(?:剑|刀)身[^，。；]{0,6}断|长鞭|鞭梢|鞭子?[^，。；]{0,6}(?:抽|缠|卷|甩)|抽剑|拔刀|抽刀|出刀|出剑|刀光|剑光|"
        r"\b(?:slash(?:es|ed)?|stabs?|stabbed|slices?|sliced|cuts? (?:into|across)|thrusts?|parr(?:y|ies|ied)|"
        r"(?:blade|sword|knife|dagger|machete) (?:edge |point )?(?:draws?|drags?|cuts?|bites?|sinks?|meets?))\b", _I),
    "hand": re.compile(
        r"出拳|一拳|拳头[^，。；]{0,4}(?:砸|打|挥)|掌[击劈]|一掌[^，。；]{0,4}(?:劈|打)|踢|踹|蹬在|一脚[^，。；]{0,3}(?:蹬|扫)|扫腿|肘[击撞]|膝[撞顶]|头槌|锁喉|"
        r"掐住[^，。；]{0,3}(?:脖|喉)|按倒|摁倒|反拧|推倒|撞向|扑向|过肩|擒住|绊倒|"
        r"\b(?:punch(?:es|ed)?|kicks?|kicked|elbows? (?:him|her)|knees? (?:him|her)|headbutts?|grapples?|wrestles?|"
        r"tackles?|chokes?|twists? (?:his|her) arm|forces? (?:him|her) (?:back|down))\b", _I),
    "energy": re.compile(
        r"风刃|气刃|冰刃|火刃|冰锥|灵力|真气|内力|掌风|剑气|刀气|法术|咒印|符咒|符箓|雷光|雷电|天雷|火球|光柱|光刃|魔气|妖气|"
        r"灵光|罡风|法印|法阵|剑芒|剑罡|光束|光弧|光箭|光团|光球|火焰[^，。；]{0,4}(?:喷|冲|卷|扑)|喷火|吐火|雷霆|妖力|"
        r"震碎|掌心[^，。；]{0,6}(?:亮|聚|凝|射|推)|施法|念咒|咒语|掐诀|结印|捏诀|祭出|"
        r"\b(?:energy (?:blast|wave|bolt|beam)|spell|magic|lightning|fireball|qi|aura|"
        r"beam of light|blast of|casts?|conjures?|sword qi)\b", _I),
    # a formation drawn in light around a target (阵法, 六芒星): it draws itself stroke by stroke and clamps
    "array": re.compile(
        r"阵法|法阵|布阵|结阵|阵纹|阵眼|阵图|阵盘|光阵|大阵|困阵|六芒星|五芒星|八卦阵|符阵|符文[^，。；]{0,4}(?:亮|圈|环)|"
        r"棋盘阵|困兽|(?:古纹|光纹|符纹|阵线|红线|金线)[^，。；]{0,10}(?:爬|蔓延|延伸|射|亮|相接|合成)|"
        r"\b(?:array|formation|hexagram|pentagram|glyph circle|magic circle|sigils?|runes? (?:circle|ring))\b", _I),
    # a shield / dome / defence circle that TAKES a hit (蓝色防御阵, 结界)
    "barrier": re.compile(
        r"(?:亮成|化作|形成|撑开)[^，。；]{0,6}(?:光圈|光罩|光盾)|光圈[^，。；]{0,4}(?:闪|碎|裂)|结界|光罩|护罩|护盾|屏障|防御阵|护体|光圈[^，。；]{0,6}(?:挡|护|托|亮)|脚下[^，。；]{0,14}(?:光圈|光环)|"
        r"\b(?:shield|barrier|ward(?:s|ing)?|force ?field|protective (?:circle|dome))\b", _I),
    # a blast that radiates from its origin in every direction (声波, 气浪, 咆哮, 龙卷风)
    "shockwave": re.compile(
        r"声波|音波|气浪|冲击波|啸声[^，。；]{0,6}(?:震|冲|撞)|咆哮[^，。；]{0,6}(?:震|冲|掀|撞)|长啸|龙卷|旋风|飓风|"
        r"狂风[^，。；]{0,4}(?:卷|掀)|震飞|震退|震开|威压|灵压|"
        r"\b(?:shockwave|shock wave|sonic (?:blast|wave|boom)|tornado|whirlwind|blast wave|roars? (?:out|blasts?))\b",
        _I),
    # a beast's whole-body attack: tail, claws, jaws, charge (the gate monster of L01 E02)
    "beast": re.compile(
        r"甩尾|摆尾|尾巴[^，。；]{0,4}(?:扫|甩|抽|卷|拍)|巨尾|利爪|爪子?[^，。；]{0,4}(?:拍|抓|撕|挥|按)|扑咬|咬住|獠牙|"
        r"巨兽[^，。；]{0,6}(?:扑|撞|冲|踏|甩|扫)|魔物[^，。；]{0,6}(?:扑|撞|冲|踏|甩|扫|咬)|猛兽[^，。；]{0,4}(?:扑|撞)|"
        r"\b(?:tail (?:sweeps?|lashes?|whips?|swipes?)|claws? (?:rakes?|swipes?|slams?)|jaws? (?:snap|clamp)|"
        r"(?:beast|monster|creature) (?:lunges?|charges?|rams?|swipes?|lashes?|stomps?))\b", _I),
    # one body changing into another form (化成小蛟龙), played in stages, never a cut
    "transform": re.compile(
        r"化成|化作|化为|化身|化形|变身|幻化|现出原形|显出原形|变回人形|恢复人形|化回|身形[^，。；]{0,4}(?:缩|涨|拉长|扭曲)|"
        r"\b(?:transforms?|transformed|transforming|turns? into|shifts? into|morphs?|shapeshifts?)\b", _I),
    "fall": re.compile(
        r"倒[下地在向进]|往后倒|向后倒|摔[倒在下进]|跌[倒坐进落]|栽[倒下进]|瘫[倒软在坐]|折在|撞在墙|撞上墙|往后撞|"
        r"向后撞|软下去|滑坐|跪倒|扑倒在|倒飞|被掀[飞翻]|后背撞|撞翻|"
        r"被[^，。；]{0,3}(?:震|扫|撞|打|轰|掀|甩|抽)飞|飞了出去|弹飞|倒飞出去|(?:身子|身体|整个人|后背|三人|两人)[^，。；]{0,6}(?:砸|摔)在|"
        r"\b(?:(?:falls?|fell|falling) (?:back\w*|down|to the|against|over|onto|into|between)|collapses?|collapsed|"
        r"crumples?|crumpled|folds? over|folded over|topples?|slumps?|slumped|staggers?|staggered|"
        r"knocked (?:down|back|off|over)|hits? the (?:floor|wall|ground)|struck the wall|slams? into the wall|"
        r"drops? to (?:the floor|the ground|his knees|her knees|their knees)|goes down|went down|thrown back)\b", _I),
}

#: a grip / shove / pin: hand-to-hand only inside a fight beat (「手指扣住她的手腕」 is a dying man's grip)
GRIP = re.compile(r"扣住|攥住|揪住|摁住|按住[^，。；]{0,4}(?:胳膊|肩|头|脖)|扭住|一把[^，。；]{0,3}按|"
                  r"\b(?:grabs?|grabbed|grips?|gripped|pins?|pinned|shoves?|shoved|slams? (?:him|her)|wrenches?)\b", _I)

#: NONCOMBAT_HAND_BUSINESS_V1 (ROAN order E01, 2026-12-23): a palm slapped / pushed and a thing pressed back are
#: everyday business as often as a blow -- 「一掌拍上服务铃」 (ringing a desk bell) and 「把钥匙串按回艾尔摊开的手掌」 (handing
#: keys back) got "Close combat ... the receiver's head or body recoils" in their H3 prompts.  These count as
#: hand-to-hand only inside a fight beat, next to a grip (「扣住 Diego 的胳膊，一把把 Diego 按回椅子上」), or when the
#: same clause lands on a body part other than a hand (「一掌拍在他胸口」)
AMBIGUOUS_HAND = re.compile(r"一掌[^，。；]{0,4}(?:拍|推)|按回")
BODY_TARGET = re.compile(r"脸|面门|胸|心口|肩|(?<!手)背|头|额|后脑|脖|颈|喉|腹|肚|肋|腰|下巴|嘴|鼻|"
                         r"\b(?:face|chest|shoulders?|back|head|neck|throat|stomach|ribs|jaw|mouth|nose)\b", _I)


def _ambiguous_hand(blob: str, fight: bool) -> bool:
    for m in AMBIGUOUS_HAND.finditer(blob):
        if fight or GRIP.search(blob):
            return True
        start = max(blob.rfind(sep, 0, m.start()) for sep in "，。；,;") + 1
        ends = [i for i in (blob.find(sep, m.end()) for sep in "，。；,;") if i >= 0]
        if BODY_TARGET.search(blob[start:min(ends) if ends else len(blob)]):
            return True
    return False


#: a hit that lands on a body (where injury may show)
HIT = re.compile(r"中弹|中刀|中枪|血|伤口|(?:插|刺|捅|钉|扎|射)[进入中穿][^，。；]{0,4}(?:喉|胸|腹|肋|肩|腿|背|身|脖|颈|心口)|"
                 r"打在[^，。；]{0,4}(?:脸|胸|腹|肋|肩|头|下巴)|往后撞|撞在墙|"
                 r"\b(?:lodges?|lodged|wound(?:ed|s)?|blood|bleeds?|bleeding|"
                 r"(?:hits?|strikes?|struck|pierces?|pierced|into) (?:him|her|them|his|her|their) "
                 r"(?:\w+ )?(?:throat|chest|side|leg|thigh|shoulder|ribs|neck|face|jaw|stomach|gut|back))\b", _I)

#: H3 shot sentences (English), one per kind; the shared shot structure is untouched
VOCAB_EN: dict[str, str] = {
    "firearm": ("Gun action, in real motion: the draw and aim are quick, the muzzle flashes on each shot, the recoil "
                "kicks up through the wrist and arm, the person hit jerks and staggers the instant it lands, and "
                "anyone else in the line of fire ducks or moves toward cover"),
    "thrown": ("Thrown weapon, in real motion: the release snaps from the wrist, the object travels a visible path "
               "across the frame, it arrives on its target, and the target's body reacts to the arrival"),
    "blade": ("Blade work, in real motion: the feet step and pivot to close or open the distance, the blade travels "
              "to a clear contact point, and the distance between the fighters changes with every move"),
    "hand": ("Close combat, in real motion: a visible wind-up, the weight shifts onto the front foot, the blow or "
             "grip makes contact, and the receiver's head or body recoils from it"),
    "energy": ("Energy strike, in real motion, in three readable steps: it gathers and lights at a clear origin (the "
               "caster's palm, blade or body), travels a visible path of one colour across the space toward its "
               "target, and on impact throws the target and the dust and debris around it and lights the "
               "surroundings"),
    "beast": ("Beast attack, in real motion: the creature's whole mass moves -- it gathers, then its tail, claws or "
              "head sweep a wide arc through the space, and whatever it strikes is thrown clear by the weight of it"),
    # SPELL_TEMPLATE_FOLLOWS_TEXT_V1 (Mac line L01 E02, 2026-12-09): a formation plays only the stage the shot writes
    # (lines spreading / the figure closing / pillars rising); "closes ... cage that clamps the target" ran the later
    # stages early and repeated the drawing after the pillars rose
    "array": ("Formation, in real motion: the glowing lines move exactly as this shot writes them -- only this stage "
              "of the formation, never a later one; the glow lights faces and ground from below"),
    "barrier": ("Barrier, in real motion: the glowing shield or circle is already up around its holder, the blow "
                "strikes it, the light ripples and flares at the point of contact and the holder is pushed back a "
                "step behind it"),
    "shockwave": ("Shockwave, in real motion: it bursts out of a clear origin (the roaring mouth, the stamping foot, "
                  "the spinning tail) and spreads in a visible ring of wind, dust and light, and everyone it reaches is "
                  "lifted off their feet and thrown away from the origin"),
    "transform": ("Transformation, in real motion and in stages, in one continuous take: light first outlines the "
                  "body, then the body visibly changes shape -- shrinking, stretching or growing -- the clothes or "
                  "skin giving way to the new form, and the new form settles in the same place on the ground; never a "
                  "cut, never a swap"),
    "fall": ("The fall follows the force: the body is driven in the direction of the hit, staggers a step, the "
             "knees give, the weight drops, and the body hits the wall, table or floor and crumples or slides against "
             "it -- never a stiff, straight-legged topple like a plank"),
}

#: keyframe entry pose (Chinese, a still: the wind-up / the instant of force, never the result)
POSE_ZH: dict[str, str] = {
    "firearm": "持枪手臂真实发力、肘部微屈准备承接后坐、肩背前压、视线沿枪管，不是平静摆拍的举枪",
    "thrown": "出手臂甩腕蓄力的一瞬，目标在画面里可见",
    "blade": "双脚步法分开、重心压低、刀刃指向接触点，两人之间的距离清楚",
    "hand": "重心已移向前脚、出手一侧蓄力，对手身体带着防备或受力的张力",
    "energy": "能量从明确的起点（掌心、刀剑或身体）亮起，周围的尘土与衣摆被它推动",
    "beast": "巨兽整个身躯蓄力、尾巴或爪子扬起到最高点，目标在它攻击的弧线上清楚可见",
    # SPELL_TEMPLATE_FOLLOWS_TEXT_V1 (Mac line L01 E02 S01-05/12): a keyframe is the wind-up -- nobody is in the
    # formation yet (「目标还在阵中挣动」 put a trapped target into a defensive array and a still-open one)
    "array": "施法者手势亮起第一道阵纹，光纹正从起点沿地面延伸出去",
    "barrier": "护身光罩或脚下光圈已经亮起，攻击正撞上光罩的一瞬，持有者被推得重心后移",
    "shockwave": "冲击从起点（张开的巨口、跺地的脚、旋转的尾巴）刚刚炸开，第一圈尘土与光环正向外扩散",
    "transform": "身体轮廓已开始发光、形体刚开始变化的一瞬，原来的衣着与身形仍可辨认",
    "fall": "身体已被力量带向受力方向、重心失衡、手或背撞上桌椅墙面，不是笔直僵硬的倒姿",
}
POSE_HEAD_ZH = "动作姿态（动作类型词汇，只画起势，不画结果）："

INJURY_EN = {
    "full": ("Where the hit lands the injury is visible: a real wound and real blood on the clothing, the skin and the "
             "surfaces it touches"),
    "platform": ("The injury stays implied and platform-safe: the hit reads through the body's reaction and at most "
                 "a small dark stain on the clothing -- no open wound, no gore, no spray of blood"),
}
INJURY_ZH = {"full": "受击处可见真实的伤口与血迹", "platform": "受伤只靠身体反应暗示，不画伤口与血"}

SOFT_EN = ("Play this beat up to the instant before impact: the force is carried by the motion and the body's "
           "reaction, the contact itself hidden by the body or the angle; no wound or blood is shown")
SOFT_ZH = "只画受力前一瞬的起势，接触点被身体或角度挡住，不画伤口与血"

#: a result image that is an action's aftermath (blood, a blade in a body, someone down)
AFTERMATH = re.compile(r"血|伤|刀[^，。；]{0,4}(?:立|插|钉)|尸|倒在|躺在|弹壳|枪口|"
                       r"\b(?:blood|bleed\w*|wound\w*|body|bodies|corpse|lies? (?:on|in)|lying|shell casings?|"
                       r"(?:knife|blade) (?:stands?|stuck|buried|planted)|slumped|dead)\b", _I)

INTENSITIES = ("full", "platform")
ENV = "NALU_CONTENT_INTENSITY"


def _clean(value: Any) -> str:
    return " ".join(str(value if value is not None else "").split())


#: SPELL_BLADE_KINDS_V1 (L02 E03 S01-12): 「银丝从扇骨里甩出缠住剑身」 -- a lash that wraps its target is blade work
#: L02 E04 S01-10 (2026-12-09): 「银丝……一圈圈锁住陆惊野的剑身」 has the same wrap in other words -- it stayed "thrown", the
#: prompt said "the thrown object flies a visible path and strikes its target" and H3 drew a thread flicking past
_WRAPS = re.compile(r"缠住|缠上|缠着|缠绕|绕住|绕在|绕了?[一两三几数]圈|一圈圈|锁住|"
                    r"\b(?:wraps?|wrapped|wrapping|coils? (?:around|round)|coiled|entangles?|binds?)\b", _I)


#: a hand-held object knocked / flung away (subject = the object): 扇被震飞, 剑被击飞, 刀脱手飞出 ...
OBJECT_KNOCK = re.compile(
    r"(?:扇|剑|刀|枪|伞|杯|瓶|箱|面具|鬼面|鞭|弓|笛|簪|盾|匕首|兵器|武器)[^，。；人他她]{0,4}被[^，。；]{0,4}"
    r"(?:震|击|打|撞|挑|扫|磕|崩|绞)(?:飞|开|落)[^，。；]{0,12}|"
    r"\b(?:fan|sword|blade|knife|gun|pistol|mask|whip|weapon)s? (?:is |was )?(?:knocked|flung|sent) (?:flying|away|loose)\b",
    re.I)
#: what can be behind a shockwave: a spell / energy source, a roar or blast, a formation, a beast
SHOCK_SOURCE = re.compile(
    r"声波|音波|气浪|冲击波|啸|咆哮|龙卷|旋风|飓风|狂风|威压|灵压|灵力|真气|内力|掌风|剑气|法|咒|阵|光|雷|火|魔物|巨兽|妖|"
    r"\b(?:shockwave|shock wave|sonic|tornado|whirlwind|blast|roar|spell|magic|energy|qi|beast|monster|creature)\b",
    re.I)


def classify(*texts: Any, fight: bool = False) -> list[str]:
    """The kinds of one beat, in :data:`KINDS` order (a thrown blade is ``thrown`` only).  ``fight``: the shot is a
    fight beat (ACTION_BEATS_V1), where a grip or shove is hand-to-hand too."""
    blob = " ".join(_clean(t) for t in texts if t)
    if not blob:
        return []
    # an OBJECT knocked away (「玉骨扇被震飞出她的右手」) is a disarm, not a shockwave and not a body's fall: those two
    # kinds read the text with such clauses taken out (Mac line L02 E04 VU-010 got "a ring of wind ... throwing them")
    bodyless = OBJECT_KNOCK.sub("", blob)
    kinds = [k for k in KINDS if PATTERNS[k].search(bodyless if k in ("shockwave", "fall") else blob)
             or (k == "hand" and ((fight and GRIP.search(blob)) or _ambiguous_hand(blob, fight)))]
    if "shockwave" in kinds and not SHOCK_SOURCE.search(bodyless):
        kinds.remove("shockwave")  # a bare 震飞 / 震退 needs a spell, a roar, a blast or a beast behind it
    if "thrown" in kinds and _WRAPS.search(blob):  # a whip / silk line that wraps its target is not a throw
        kinds = [("blade" if k == "thrown" else k) for k in kinds if k != "blade" or "thrown" not in kinds]
        kinds = list(dict.fromkeys(kinds))
    if "thrown" in kinds and "blade" in kinds:
        kinds.remove("blade")
    return kinds


def has_hit(*texts: Any) -> bool:
    return bool(HIT.search(" ".join(_clean(t) for t in texts if t)))


def is_aftermath(text: Any) -> bool:
    return bool(AFTERMATH.search(_clean(text)))


def normalise_intensity(value: Any) -> str | None:
    """'full' | 'platform' from a string or a series.json ``content_intensity`` dict ({violence: 'full — ...'})."""
    if isinstance(value, dict):
        value = value.get("violence") or value.get("level") or value.get("intensity")
    text = _clean(value).lower()
    if not text:
        return None
    head = re.split(r"[\s—–\-:：,，;；(（]", text, maxsplit=1)[0]
    if head in INTENSITIES:
        return head
    if head in ("local", "uncut", "max", "maximum"):
        return "full"
    return "platform"


def intensity(*sources: Any, environ: dict[str, str] | None = None, runtime_root: Any = None) -> str:
    """env > each source (a dict with ``content_intensity`` at top level or under ``project``) > the runtime
    ``qingshan.json`` project > ``platform``.  Never raises."""
    env = (environ if environ is not None else os.environ).get(ENV)
    picked = normalise_intensity(env)
    if picked:
        return picked
    cands: list[Any] = list(sources)
    try:
        root = runtime_root or (environ if environ is not None else os.environ).get("NALU_RUNTIME_ROOT")
        if root:
            cfg = Path(str(root)) / "qingshan.json"
            if cfg.is_file():
                cands.append(json.loads(cfg.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    for src in cands:
        if not isinstance(src, dict):
            continue
        for holder in (src, src.get("project") if isinstance(src.get("project"), dict) else {}):
            picked = normalise_intensity(holder.get("content_intensity"))
            if picked:
                return picked
    return "platform"


def injury_sentence(level: str, language: str = "en") -> str:
    table = INJURY_EN if language == "en" else INJURY_ZH
    return table.get(level) or table["platform"]


#: a gun FIRED in the beat (not only drawn, aimed, carried or thrown): only then the muzzle-flash / person-hit words
#: (Mac line L03 E02 VU-006: Gunnar picks the gun up off the table and levels it while he speaks -- the chunk said
#: "the muzzle flashes on each shot ... the person hit jerks and staggers", a shot nobody fires)
FIRING = re.compile(r"开枪|开火|扣[下动]?扳机|扣下去|扳机扣|枪响|枪声|射击|中弹|连开|开了?[一两三几]枪|子弹|"
                    r"\b(?:fires?|firing|fired|shoots?|shooting|opens? fire|gunfire|gunshots?|pulls? the trigger|"
                    r"squeezes? the trigger|trigger|bullets?)\b", _I)
FIREARM_AIM_EN = ("Gun handling, in real motion: the draw and aim are quick, the arm locks out and the muzzle tracks "
                  "its target and holds on it")


def fired(*texts: Any) -> bool:
    return bool(FIRING.search(" ".join(_clean(t) for t in texts if t)))


def shot_sentences(kinds: Iterable[str], *, hit: bool, level: str, soft: bool = False,
                   said: set[str] | None = None, fires: bool = True) -> list[str]:
    """The H3 sentences of one action shot: each kind once per chunk (``said`` carries the kinds already stated),
    then the injury sentence (once per chunk, only where a hit lands on a body).  A refused beat (``soft``) gets
    the pre-impact sentence instead of the injury one and no fall detail.  ``fires=False``: the gun is only drawn /
    aimed -- the aim sentence, and the gun alone never brings the injury sentence."""
    said = said if said is not None else set()
    out: list[str] = []
    for kind in kinds:
        if kind in said or kind not in VOCAB_EN or (soft and kind == "fall"):
            continue
        out.append(FIREARM_AIM_EN if kind == "firearm" and not fires else VOCAB_EN[kind])
        said.add(kind)
    kinds = [k for k in kinds if fires or k != "firearm"]  # an aimed gun hits nobody
    impact = any(k in IMPACT_KINDS for k in kinds)
    if soft and impact and "_soft" not in said:
        out.append(SOFT_EN)
        said.add("_soft")
    elif not soft and impact and hit and "_injury" not in said:
        out.append(injury_sentence(level))
        said.add("_injury")
    return out


def keyframe_line(kinds: Iterable[str], *, in_progress: bool, hit: bool, level: str, soft: bool = False) -> str:
    """The keyframe's one optional line: the entry pose of each kind (a fall only when the entry is itself a moment
    of the action); '' when nothing applies."""
    kinds = [k for k in kinds if k in POSE_ZH and (k != "fall" or in_progress)]
    if not kinds:
        return ""
    parts = [POSE_ZH[k] for k in kinds[:2]]
    if soft:
        parts.append(SOFT_ZH)
    elif in_progress and hit and any(k in IMPACT_KINDS for k in kinds):
        parts.append(INJURY_ZH.get(level) or INJURY_ZH["platform"])
    return POSE_HEAD_ZH + "；".join(parts) + "。"


# --------------------------------------------------------------------------- provider refusals (soften one beat)
REFUSALS_NAME = "action_refusals.json"
REFUSALS_SCHEMA = "nalu.action_refusals.v1"


def load_refusals(preproduction_dir: Any) -> dict[str, Any]:
    """{shots: {shot_id: row}, units: {unit_id: row}} of beats a provider refused (``<preprod>/action_refusals.json``)."""
    try:
        data = json.loads((Path(str(preproduction_dir)) / REFUSALS_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {"shots": {}, "units": {}}
    return {"shots": dict(data.get("shots") or {}), "units": dict(data.get("units") or {})}


def record_refusals(preproduction_dir: Any, *, shots: Iterable[str] = (), units: Iterable[str] = (),
                    source: str = "", at: str = "") -> dict[str, Any]:
    """Log refused beats (append-only by id; a repeat bumps ``count``) so the next build softens exactly those.
    Never raises; returns the file's content."""
    path = Path(str(preproduction_dir)) / REFUSALS_NAME
    data = {"schema": REFUSALS_SCHEMA, **load_refusals(preproduction_dir)}
    try:
        for key, ids in (("shots", shots), ("units", units)):
            for rid in ids:
                rid = _clean(rid)
                if not rid:
                    continue
                row = dict(data[key].get(rid) or {})
                row["count"] = int(row.get("count") or 0) + 1
                row.update({"source": source or row.get("source") or "", "last_at": at or row.get("last_at") or ""})
                data[key][rid] = row
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass
    return data
