"""ADDRESS_FORMS_V1 (焚骨宴 E13, 2026-12-16): a line whose speaker names himself or addresses the listener is talk, not a
report, in every dialogue language; news stays news whoever it is told to.  Lines marked * are from shipped scripts."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for p in (str(ROOT / "lines/nalu/runtime/tools"), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import bili_adaptation_check as b  # noqa: E402

SPEECH = {
    "zh": ["按府规——奴婢的凭记，得主子认。", "民女不是逃婢。那四个字，是侯爷亲笔。", "初二。本官没问哪一夜。",        # *
           "求大人今夜就验。迟一夜，箱子就空了。", "拖出去。别打脸。", "收起来。这一页别念。", "本钱全压在这只箱子里了，掌柜的。",  # *
           "空的？这上头有箱号，有日子。", "按府规——封门，断水。天亮前谁也不许近。",                                 # *
           "奴婢已经认了这笔账。", "本侯如今只信账本。", "李总，合同在桌上放着。"],
    "en": ["I've already paid for it twice.", "Sir, that room has been mine for years.", "We have been waiting since noon."],
    "es": ["Ya ha pagado mi padre por eso.", "Señor, ya ha cerrado la puerta."],
    "ja": ["遅かったね、レイ。僕の供物はもう天秤の上だ。", "もうわたくしは迷いませんわ。", "お嬢様、もう朝です。"],       # first *
    "ko": ["저는 이미 결정했습니다.", "아가씨, 벌써 밤입니다."],
}
REPORT = {
    "zh": ["三匹云锦。正月里进的。", "后头的院子租下来了，库房也扫干净了。", "户房周小吏往这边来了。他喝了酒。",         # *
           "有人给了他五十文，让他来砸铺子。", "周小吏欠债，张彪好赌，小六恋着内宅的丫鬟。",                             # *
           "大人，十万天兵已经压境。", "奴婢听说北营失守了。", "夫人，人已经抓到了。", "老爷昨夜在城外驾崩了。",
           "那奴婢已经死了三天。", "别院里住着一位大夫。"],
    "en": ["They say the king is dead.", "The army has been seen at the river.", "Sir, the army is at the gate."],
    "es": ["Dicen que el rey ha muerto.", "Señor, el ejército está en la puerta."],
    "ja": ["スースへ戻る。第一王子が毒で殺された。", "主君が亡くなったという知らせだ。"],                             # first *
    "ko": ["대군이 쳐들어온다는 소식입니다.", "너무 많은 사람이 죽었다."],
}


@pytest.mark.parametrize("lang,text", [(k, t) for k, v in SPEECH.items() for t in v])
def test_talk_is_speech(lang, text):
    assert b.classify_line({"text": text}, lang, b.report_lexicon(lang), []) == "SPEECH"


@pytest.mark.parametrize("lang,text", [(k, t) for k, v in REPORT.items() for t in v])
def test_news_is_still_a_report(lang, text):
    assert b.classify_line({"text": text}, lang, b.report_lexicon(lang), []) == "REPORT"


def _contract(listener: str) -> dict:
    return {"character_entities": [{"character_id": "CHAR-LIU", "canonical_name": "柳姨娘", "aliases": ["姨娘"]},
                                   {"character_id": "CHAR-LIUMAMA", "canonical_name": "刘嬷嬷", "aliases": []}],
            "shots": [{"shot_id": "A", "scene_id": "S", "prompt_spec": {
                "dialogue": "阿拾：姨娘身份尊贵，这样的账不必细看。",
                "role_semantic_disambiguation": {"dialogue_listener_id": listener}}}]}


def test_the_listeners_own_title_is_an_address_another_persons_is_a_mention():
    lex = b.report_lexicon("zh")
    for listener, kind in (("CHAR-LIU", "SPEECH"), ("CHAR-LIUMAMA", "REPORT"), ("", "REPORT")):
        line = b.spoken_lines(_contract(listener), "zh")[0]
        assert b.classify_line(line, "zh", lex, []) == kind, listener
    assert b._listener_labels(_contract(""), "zh")["CHAR-LIUMAMA"] == ["刘嬷嬷", "嬷嬷"]


def test_every_expression_in_the_lists_compiles():
    import re
    for lang in SPEECH:
        for words in b.report_lexicon(lang).values():
            for pattern in b._split_patterns(words)[1]:
                re.compile(pattern)
