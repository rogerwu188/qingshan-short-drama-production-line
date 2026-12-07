"""SELL-DRAMA-2 (ROAN 2026-12-05 A3 notice, Stone approved 2026-12-06): a scriptless ROAN order (``drama_plan``) gets an
original series -- series bible + every episode's outline written once by Opus as the series' source -- with the
order's products IN the plot by contiguous episode ranges, a live-room beat at every episode's end, and the
script-faithful guard (#454) kept for orders that DO carry a script."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RT_TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
SCRIPTS = ROOT / "skills" / "nalu-claude-code" / "scripts"
for _p in (str(RT_TOOLS), str(SCRIPTS), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import adaptation_planner as ap  # noqa: E402
import opus_screenplay_writer as w  # noqa: E402
import roan_job as rj  # noqa: E402
import roan_series_source as rs  # noqa: E402
import screenplay_compile as sc  # noqa: E402
from tools import plain_props_policy as pp  # noqa: E402

IMG = b"RIFF0000WEBPVP8 " + b"1" * 300
SHA = hashlib.sha256(IMG).hexdigest()


def sku(i: int) -> dict:
    return {"id": f"prd_{i}", "name": f"商品{i}号", "image": {"url": f"https://x.test/p{i}.webp", "sha256": SHA,
                                                         "ext": "webp"}}


def ad_block(n_products: int = 3, episodes: int = 30) -> dict:
    segs = {}
    ranges, _ = rs.allocate(n_products, episodes)
    for k, (a, b) in enumerate(ranges, 1):
        for n in range(a, b + 1):
            segs[f"E{n:02d}"] = {"room_code": "R8K2", "sku": sku(k), "sku_by_placement": {"mid": sku(k), "end": sku(k)}}
    return {"placements": ["mid", "end"], "ad_version": 3, "segments_by_episode": segs}


def order(**over) -> dict:
    p = {"job_id": "job_0123456789abcdef", "brief_id": "brf_1", "account": "ra_test_e2e", "language": "zh",
         "title": "", "seconds_per_episode": 90, "cast": {"mode": "ai"}, "quote_id": "quo_123456",
         "drama_plan": {"mode": "product", "template_id": "good_finds", "custom_text": None,
                        "product_ids": ["prd_1", "prd_2", "prd_3"], "allocation": "auto_v1"},
         "ad": ad_block()}
    p.update(over)
    return p


# ------------------------------------------------------------------------------------------------ validation
def test_drama_plan_validation_codes():
    ok = rs.validate_drama_plan({"mode": "hot", "template_id": "revenge"}, has_script=False)
    assert ok == {"mode": "hot", "template_id": "revenge", "custom_text": None, "product_ids": [],
                  "allocation": "auto_v1"}
    cases = [({"mode": "x"}, "DRAMA_PLAN_BAD_MODE"),
             ({"mode": "hot", "template_id": "zombie"}, "DRAMA_PLAN_UNKNOWN_TEMPLATE:zombie"),
             ({"mode": "hot"}, "DRAMA_PLAN_TEMPLATE_REQUIRED_FOR_HOT"),
             ({"mode": "hot", "template_id": "good_finds"}, "DRAMA_PLAN_TEMPLATE_NOT_A_HOT_TEMPLATE"),
             ({"mode": "product", "template_id": "good_finds"}, "DRAMA_PLAN_PRODUCTS_REQUIRED_FOR_PRODUCT"),
             ({"mode": "product", "template_id": "good_finds", "product_ids": list("abcdef")},
              "DRAMA_PLAN_TOO_MANY_PRODUCTS:6>5"),
             ({"mode": "custom", "custom_text": "字" * 301}, "DRAMA_PLAN_CUSTOM_TEXT_TOO_LONG:301>300"),
             ({"mode": "custom"}, "DRAMA_PLAN_CUSTOM_NEEDS_SCRIPT_OR_CUSTOM_TEXT"),
             ({"mode": "hot", "template_id": "sweet", "allocation": "manual"}, "DRAMA_PLAN_BAD_ALLOCATION"),
             ("hot", "DRAMA_PLAN_NOT_AN_OBJECT")]
    for raw, code in cases:
        with pytest.raises(rs.PlanError, match=code):
            rs.validate_drama_plan(raw, has_script=False)
    # 300 chars is fine; custom with a script needs no text
    assert rs.validate_drama_plan({"mode": "custom", "custom_text": "字" * 300}, has_script=False)["custom_text"]
    assert rs.validate_drama_plan({"mode": "custom"}, has_script=True)["mode"] == "custom"


def test_every_template_id_is_defined():
    t = rs.templates()
    assert sorted(t["hot"]) == sorted(["sweet", "comeback", "revenge", "war_god", "cute_baby", "flash_marriage",
                                       "son_in_law", "heiress", "time_travel", "palace", "mystery", "period",
                                       "campus", "office", "toxic_love", "miracle_doctor"])
    assert sorted(t["product"]) == sorted(["good_finds", "review_twist", "rely_on_it", "couple_daily",
                                           "office_rescue", "mom_stock", "home_makeover"])
    for kind, rows in t.items():
        for tid, row in rows.items():
            assert row["name_zh"] and row["conventions"] and row["typical_beats"] and row["tone"], tid
            if kind == "product":
                assert row["product_role"], tid


def test_auto_v1_allocation():
    assert rs.allocate(3, 30) == ([(1, 10), (11, 20), (21, 30)], 0)
    assert rs.allocate(4, 30) == ([(1, 8), (9, 16), (17, 23), (24, 30)], 0)  # remainder to the earlier products
    assert rs.allocate(5, 30) == ([(1, 6), (7, 12), (13, 18), (19, 24), (25, 30)], 0)
    assert rs.allocate(5, 20) == ([(1, 7), (8, 14), (15, 20)], 2)  # >=6 each: only 3 fit, 2 dropped (reported)
    assert rs.allocate(2, 5) == ([(1, 5)], 1)


def test_job_validate_scriptless_product_order():
    job = rj.validate(order())
    assert job["script"] is None and job["generated"] is True and job["episodes"] == 30
    assert job["drama_plan"]["template_id"] == "good_finds"
    assert [(p["name"], p["first"], p["last"], p["prop_id"]) for p in job["products"]] == [
        ("商品1号", 1, 10, "PROP-ROAN-P1"), ("商品2号", 11, 20, "PROP-ROAN-P2"), ("商品3号", 21, 30, "PROP-ROAN-P3")]
    assert job["products"][0]["id"] == "prd_1"  # the hero = product_ids[0], its episodes first
    assert "product_warnings" not in job
    assert rj.validate(order(episodes=12))["episodes"] == 12  # ROAN may cap it


def test_job_validate_failures_are_clear():
    for bad, code in ((order(drama_plan={"mode": "hot", "template_id": "nope"}), "DRAMA_PLAN_UNKNOWN_TEMPLATE"),
                      (order(ad=None), "DRAMA_PLAN_PRODUCTS_UNRESOLVED"),
                      (order(drama_plan=None), "BAD_SCRIPT"),
                      (order(drama_plan={"mode": "custom", "custom_text": ""}),
                       "DRAMA_PLAN_CUSTOM_NEEDS_SCRIPT_OR_CUSTOM_TEXT")):
        with pytest.raises(rj.JobError, match=code):
            rj.validate(bad)


def test_script_present_stays_faithful_even_with_a_plan():
    script = {"url": "https://x.test/s.txt", "sha256": "1" * 64, "filename": "s.txt"}
    job = rj.validate(order(script=script, episodes=30))
    assert job["generated"] is False and job["script"]["sha256"] == "1" * 64
    assert len(job["products"]) == 3  # the plan's products still feed the props


def test_range_check_warns_but_follows_roan():
    ad = ad_block(3)
    ad["segments_by_episode"]["E11"]["sku_by_placement"] = {"mid": sku(1), "end": sku(1)}
    ad["segments_by_episode"]["E11"]["sku"] = sku(1)
    products, warnings = rs.products_from_ad(ad, ["prd_1", "prd_2", "prd_3"], 30)
    assert (products[0]["first"], products[0]["last"]) == (1, 11)
    assert any(x.startswith("RANGES_DIFFER_FROM_AUTO_V1") for x in warnings)
    _, warnings = rs.products_from_ad(ad_block(2), ["prd_1", "prd_2", "prd_9"], 30)
    assert any("PRODUCTS_NOT_IN_EPISODE_SKUS" in x for x in warnings)


# ------------------------------------------------------------------------------------------------ gating + generation
@pytest.fixture()
def env(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    scripts = tmp_path / "scripts"
    scripts.mkdir(parents=True)
    (runtime / "series").mkdir(parents=True)
    (runtime / "briefs").mkdir()
    (runtime / "qingshan.json").write_text(json.dumps({"project": {"title": "job_0123456789abcdef",
                                                                   "craft_profile": "BILI_V1",
                                                                   "writer_format": "SCREENPLAY_V1"}}))
    monkeypatch.setenv("NALU_ENGINE_ROOT", str(ROOT))
    monkeypatch.setenv("NALU_RUNTIME_ROOT", str(runtime))
    monkeypatch.setenv("NALU_WRITER_SCRIPTS_DIR", str(scripts))
    monkeypatch.setenv("HOPSAPI_API_KEY", "sk-test-secret-key")
    for name in ("NALU_ADAPTATION_PLANNER", "NALU_WRITER_MODEL", "NALU_LLM_SPEND"):
        monkeypatch.delenv(name, raising=False)
    return {"runtime": runtime, "scripts": scripts}


def write_job(runtime: Path, **over) -> dict:
    job = rj.validate(order(**over))
    rec = {"schema": rj.SCHEMA, **{k: v for k, v in job.items() if k not in ("script", "cast")},
           "script_sha256": (job.get("script") or {}).get("sha256"), "source_work": rj.slug(job["title"]),
           "status": "ACTIVE", "display_title": ""}
    rj.write_json(runtime / "series" / "ROAN_JOB.json", rec)
    return rec


def bible(n: int = 30, product: bool = True) -> dict:
    eps = []
    for i in range(1, n + 1):
        eps.append({"episode": f"E{i:02d}", "title": f"第{i}集", "core_conflict": f"林晚第{i}次被看不起",
                    "protagonist_goal": "拿下订单", "main_event": "当众演示", "secondary_event": "",
                    "reversals": ["对手抢先", "林晚反手"],
                    "payoff_beats": [{"at_s": 3, "type": "CONFRONTATION", "beat": "被嘲笑"},
                                     {"at_s": 30, "type": "REVERSAL", "beat": "演示"},
                                     {"at_s": 60, "type": "HUMILIATION_PAYBACK", "beat": "打脸"}],
                    "opening_hook": {"at_3s": "咖啡泼在白衬衫上", "at_10s": "同事起哄", "pays_off_previous": ""},
                    "cliffhanger": {"image": "门外来人", "open_question": "来的是谁？"}, "next_opening": "来人进门",
                    "patterns": ["MOCKERY_REVERSAL"],
                    "product_beat": f"商品{(i - 1) // 10 + 1}号当场解决难题" if product else "",
                    "live_cta": "今晚直播间，我教你", "canon_changes": []})
    return {"title": "好物逆袭记", "logline": "x", "premise": "x", "world": "上海", "tone": "轻快", "arc": "从谷底到顶点",
            "cast": [{"name": "林晚", "role": "protagonist", "plays": "female_lead", "age": "16", "sex": "female"},
                     {"name": "周屿", "role": "love_interest", "age": "28", "sex": "male"}],
            "host_character": "林晚", "products": [{"index": 1, "name": "商品1号", "role_in_story": "主线"}],
            "episodes": eps, "cast_ages": [{"who": "林晚", "on_screen_age": "24"}]}


def opus_reply(data: dict, credits_tokens: int = 20000) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}], "stop_reason": "end_turn",
            "usage": {"input_tokens": 10, "cache_creation_input_tokens": 6000, "output_tokens": credits_tokens}}


class Opus:
    def __init__(self, *replies):
        self.replies, self.bodies = list(replies), []

    def __call__(self, url, body, key, timeout):
        self.bodies.append(body)
        return self.replies.pop(0)


def test_gate_is_the_script_presence(env):
    rt = env["runtime"]
    write_job(rt, script={"url": "https://x.test/s.txt", "sha256": "1" * 64}, episodes=30)
    assert ap.roan_script_faithful(rt) and ap.fidelity_mode(rt) == ap.SCRIPT_FAITHFUL
    assert ap.planner_enabled(rt, "E01") == (False, "ROAN_JOB_SCRIPT_FAITHFUL")
    write_job(rt)  # scriptless: generated, planner on (before any source exists), CANON
    assert not ap.roan_script_faithful(rt) and ap.fidelity_mode(rt) == ap.CANON
    assert ap.planner_enabled(rt, "E01") == (True, "ON_ROAN_GENERATED_SERIES")
    # a record without drama_plan (old orders) stays faithful
    rec = json.loads((rt / "series" / "ROAN_JOB.json").read_text())
    rec.pop("drama_plan")
    (rt / "series" / "ROAN_JOB.json").write_text(json.dumps(rec))
    assert ap.fidelity_mode(rt) == ap.SCRIPT_FAITHFUL


def test_generate_installs_source_plan_and_title(env):
    rt = env["runtime"]
    write_job(rt)
    opus = Opus(opus_reply(bible()))
    out = ap.build_plan("E01", engine=ROOT, runtime=rt, opus_post=opus, sleep=lambda s: None)
    assert out["status"] == "OK" and out["exit"] == ap.EXIT_OK, out
    assert len(opus.bodies) == 1  # one Opus call for the whole series
    system = opus.bodies[0]["system"][0]["text"]
    assert "带货商品写进剧情" in system and "人物一律成年" in system and "爽点每 20–30 秒" in system
    material = opus.bodies[0]["messages"][0]["content"][0]["text"]
    assert "好物种草" in material and "商品1号" in material and "第 11–20 集" in material
    assert out["credits"] <= rs.DEFAULTS["credit_cap"]
    work, folder, meta = ap.source_work(rt)
    assert folder is not None and len(ap.chapter_files(folder)) == 30 and meta["generated"] is True
    ch12 = (folder / "ch0012.md").read_text()
    assert "商品2号" in ch12 and "PROP-ROAN-P2" in ch12 and "今晚直播间" in ch12
    syn = json.loads((work / "SYNOPSIS.json").read_text())
    assert ap.build_synopsis(rt, "E01", engine=ROOT, key="k", post=lambda *a: pytest.fail("no summary calls"))[
        "summarised"] == 0 and len(syn["chapters"]) == 30
    plan = ap.load_plan(rt)
    assert plan["series_complete"] and len(plan["episodes"]) == 30
    assert ap.needs_rebuild(rt, "E29", plan) == "" and ap.needs_rebuild(rt, "E01", plan) == ""
    bib = json.loads((work / rs.BIBLE_JSON).read_text())
    assert bib["cast"][0]["age"] != "16"  # aged up (adults only, #454)
    job = json.loads((rt / "series" / "ROAN_JOB.json").read_text())
    assert job["display_title"] == "好物逆袭记"  # the order sent no title
    assert json.loads((rt / "qingshan.json").read_text())["project"]["title"] == "好物逆袭记"
    # the writer gets the bible, this range's product as a registered prop, the live-room beat, and the plan entry
    sec = rs.writer_section(rt, "E15")
    assert "系列圣经" in sec and "商品2号" in sec and "PROP-ROAN-P2" in sec and "video_reference_card: true" in sec
    assert "结尾引导进直播间" in sec and "今晚直播间" in sec
    assert ap.writer_chapters(rt, "E15") == [15]
    # a replan (after a deviation) carries the bible
    assert "系列圣经" in ap.planner_user(ROOT, rt, "E05", plan, {"chapters": []}, 10)


def test_writer_prompt_is_not_faithful_and_carries_the_product(env):
    rt = env["runtime"]
    write_job(rt)
    ap.build_plan("E01", engine=ROOT, runtime=rt, opus_post=Opus(opus_reply(bible())), sleep=lambda s: None)
    post = Opus(RuntimeError("stop"))
    post.replies = []

    def boom(url, body, key, timeout):
        post.bodies.append(body)
        raise RuntimeError("stop after the request is built")
    try:
        w.do_write("E01", None, engine=ROOT, runtime=rt, post=boom, sleep=lambda s: None)
    except RuntimeError:
        pass
    system = post.bodies[0]["system"][0]["text"]
    assert "客户提供的剧本" not in system
    user = post.bodies[0]["messages"][0]["content"][0]["text"]
    assert "本集改编大纲" in user and "商品1号" in user and "PROP-ROAN-P1" in user and "结尾引导进直播间" in user


def test_hot_order_bible_has_no_product_rules(env):
    rt = env["runtime"]
    write_job(rt, drama_plan={"mode": "hot", "template_id": "revenge"}, ad=None)
    opus = Opus(opus_reply(bible(product=False)))
    out = ap.build_plan("E01", engine=ROOT, runtime=rt, opus_post=opus, sleep=lambda s: None)
    assert out["status"] == "OK", out
    system = opus.bodies[0]["system"][0]["text"]
    assert "带货商品写进剧情" not in system
    assert "复仇" in opus.bodies[0]["messages"][0]["content"][0]["text"]
    assert "本集带货商品" not in rs.writer_section(rt, "E03")


def test_unusable_bible_fails_loudly(env, monkeypatch):
    rt = env["runtime"]
    write_job(rt)
    short = bible(10)
    monkeypatch.setattr(ap, "chat", lambda *a, **k: (None, {"model": ap.FALLBACK_MODEL, "http_status": 500}))
    out = ap.build_plan("E01", engine=ROOT, runtime=rt, opus_post=Opus(opus_reply(short), opus_reply(short)),
                        sleep=lambda s: None)
    assert out["status"] == "FAILED" and "EPISODES:10<30" in out["reason"]
    assert ap.source_work(rt)[1] is None  # nothing half-installed


# ------------------------------------------------------------------------------------------------ props + dispatch
def test_compile_carries_video_reference_card():
    class Cast:
        def resolve(self, x):
            return x

        def name(self, x):
            return x
    ref = sc._prop_ref({"id": "PROP-ROAN-P1", "name": "保温杯", "video_reference_card": True}, Cast())
    assert ref["video_reference_card"] is True
    assert "video_reference_card" not in sc._prop_ref({"id": "PROP-X", "name": "杯"}, Cast())


def test_plain_props_exception_only_for_featured_products(env):
    rt = env["runtime"]
    assert pp.keyframe_zh(rt) == "" and pp.never_en(rt) == pp.NEVER_EN
    write_job(rt, drama_plan={"mode": "hot", "template_id": "revenge"}, ad=None)
    assert pp.keyframe_zh(rt) == pp.KEYFRAME_ZH and pp.official_en(rt) == pp.OFFICIAL_EN
    write_job(rt)
    assert pp.keyframe_zh(rt).endswith(pp.FEATURED_ZH) and pp.never_en(rt) == pp.FEATURED_NEVER_EN
    assert pp.official_en(rt).endswith(pp.FEATURED_OFFICIAL_EN)


def test_dispatch_for_a_scriptless_product_order(env, tmp_path):
    rt = env["runtime"]
    job = rj.validate(order())
    job["cast_files"] = []
    warns = rj.install_products(rt, job, opener=lambda url, cap: IMG)
    assert warns == [] and Path(job["products"][0]["image_file"]).name == "PROP-ROAN-P1.webp"
    text = rj.dispatch_text(job, rt, "E01")
    for needle in ("无剧本", "adaptation_planner.py ensure --episode E01", "SERIES_BIBLE.md", "好物种草",
                   "PROP-ROAN-P1", "第 1–10 集", "第 21–30 集", "character_sources/PROP-ROAN-P1.webp",
                   "video_reference_card: true", "结尾引导进直播间", "用户没给剧名", "总集数：**30 集**"):
        assert needle in text, needle
    assert "不新增主线情节" not in text  # not the script-faithful rules
    bad = rj.install_products(tmp_path / "rt2", {**job, "products": [{**job["products"][0], "image_file": None}]},
                              opener=lambda url, cap: b"other")
    assert bad and bad[0].startswith("PRODUCT_IMAGE_SHA256_MISMATCH")


def test_faithful_dispatch_lists_products_as_props_only(env):
    job = rj.validate(order(script={"url": "https://x.test/s.txt", "sha256": "1" * 64}, episodes=30,
                            title="The Last Ferry"))
    job["cast_files"] = []
    text = rj.dispatch_text(job, env["runtime"], "E01")
    assert "不新增主线情节" in text and "PROP-ROAN-P1" in text and "不加戏" in text


def test_start_job_scriptless_end_to_end(tmp_path, monkeypatch):
    """start_job: no script download, product images in, record marks the job generated, the planner is kicked,
    the E01 dispatch is the scriptless one."""
    import tempfile
    from types import SimpleNamespace
    from unittest import mock

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import test_roan_job as trj  # noqa: PLC0415 -- the device fixture of the ROAN job tests
    import engine_restart as er  # noqa: PLC0415
    import deployment_mode as dm  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as d:
        s = trj.Series(Path(d))
        started, fetched = [], []

        def starter(ep, brief):
            started.append((ep, brief))
            return {"status": "STARTED", "pid": 42}

        def fresh(engine, runtime, parked, job, env):
            runtime.mkdir(parents=True)
            dm.write("single", "open", runtime)
            return {"fake": True}

        def opener(url, cap):
            fetched.append(url)
            return IMG
        cp = SimpleNamespace(roots=lambda: (s.engine, s.runtime))
        with s.env(), mock.patch.object(er, "stop_episode", return_value={"stopped": []}), \
                mock.patch.object(rj, "fresh_runtime", side_effect=fresh), \
                mock.patch.object(rj, "kick_planner", return_value={"rc": 11}) as kick, \
                mock.patch.object(Path, "home", return_value=Path(d) / "home"):
            ok, out = rj.start_job(cp, order(), opener=opener, starter=starter)
        assert ok, out
        assert kick.called and out["planner"] == {"rc": 11}
        assert all(u.endswith(".webp") for u in fetched)  # no script download
        job = rj.load_job(s.runtime)
        assert job["generated"] is True and job["script_sha256"] is None and job["display_title"] == ""
        assert [p["prop_id"] for p in job["products"]] == ["PROP-ROAN-P1", "PROP-ROAN-P2", "PROP-ROAN-P3"]
        assert all(Path(p["image_file"]).is_file() for p in job["products"])
        assert "无剧本" in (s.runtime / "briefs" / "E01_DISPATCH.md").read_text()
        assert ap.planner_enabled(s.runtime, "E01")[0] and ap.fidelity_mode(s.runtime) == ap.CANON


def test_standalone_demo_runs_offline(tmp_path, monkeypatch):
    monkeypatch.setenv("HOPSAPI_API_KEY", "sk-test-secret-key")
    for name in ("NALU_ENGINE_ROOT", "NALU_RUNTIME_ROOT", "NALU_WRITER_SCRIPTS_DIR"):
        monkeypatch.setenv(name, "")
    img = tmp_path / "prod.webp"
    img.write_bytes(IMG)
    res = rs.demo(tmp_path / "out", order(), product_images=[img, img, img], opus_post=Opus(opus_reply(bible())),
                  sleep=lambda s: None)
    assert res["bible"]["status"] == "OK" and res["credits_total"] > 0
    rt = tmp_path / "out" / "runtime"
    assert (rt / "series" / "ADAPTATION_PLAN.md").is_file()
    assert "无剧本" in (rt / "briefs" / "E01_DISPATCH.md").read_text()
