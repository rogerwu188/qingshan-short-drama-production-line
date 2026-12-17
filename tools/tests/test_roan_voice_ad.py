"""SD-AD-4 (host voice-over ads, roan_ad.py) and VOICE-CONSENT-1 (the host's own voice, roan_voice.py): the voice
payload never records its URL, the clean clip cut, the host character only, job-end cleanup, the 6-8 s take with
one retry at most, ad_line_too_long -> static card, subtitles word for word, ad_seconds = real length."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills" / "nalu-claude-code" / "scripts"
for _p in (str(SCRIPTS), str(Path(__file__).resolve().parent)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import roan_ad as ra  # noqa: E402
import roan_job as rj  # noqa: E402
import roan_voice as rv  # noqa: E402

try:
    import PIL  # noqa: F401
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
LINE = "剧里的我，现在就在直播间，第2集之前来找我"


def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True, capture_output=True)


def _write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _sample(path: Path, speech: tuple[float, float] = (3.0, 10.0), total: float = 15.0) -> Path:
    """A 'recording': a low noise floor with a loud voiced stretch."""
    a, b = speech
    _ffmpeg("-f", "lavfi", "-i", f"sine=f=220:r=48000:d={total}", "-f", "lavfi", "-i",
            f"anoisesrc=a=0.002:r=48000:d={total}", "-filter_complex",
            f"[0:a]volume='if(between(t,{a},{b}),0.5,0)':eval=frame[s];[s][1:a]amix=inputs=2:normalize=0[a]",
            "-map", "[a]", str(path))
    return path


class PayloadTest(unittest.TestCase):
    def test_host_voice_record_has_no_url(self):
        raw = {"mode": "host", "gender": "female", "consent_id": "vc_1",
               "sample": {"url": "https://signed.test/s.mp3?sig=SECRET", "sha256": "a" * 64, "ext": "mp3"}}
        rec, url = rv.validate(raw)
        self.assertEqual(url, raw["sample"]["url"])
        self.assertNotIn("SECRET", json.dumps(rec))
        self.assertEqual((rec["mode"], rec["gender"], rec["consent_id"]), ("host", "female", "vc_1"))

    def test_bad_host_sample_falls_back_to_synthetic_or_nothing(self):
        self.assertEqual(rv.validate({"mode": "host", "gender": "male", "sample": {"url": "http://x"}})[0]["mode"],
                         "synthetic")
        self.assertEqual(rv.validate({"mode": "host"}), (None, None))
        self.assertEqual(rv.validate({"mode": "synthetic", "gender": "female"})[0],
                         {"mode": "synthetic", "gender": "female"})
        self.assertEqual(rv.validate(None), (None, None))

    def test_job_validate_keeps_voice_and_drops_url_from_record(self):
        import test_roan_job as trj
        p = trj.payload(voice={"mode": "host", "gender": "female", "consent_id": "vc_9",
                               "sample": {"url": "https://signed.test/v.wav?sig=SECRET", "sha256": "b" * 64,
                                          "ext": "wav"}})
        job = rj.validate(p)
        self.assertEqual(job["voice"]["consent_id"], "vc_9")
        self.assertEqual(job["_voice_url"], "https://signed.test/v.wav?sig=SECRET")


class ClipChoiceTest(unittest.TestCase):
    def test_picks_the_voiced_stretch(self):
        db = [-70.0] * 150 + [-20.0] * 350 + [-70.0] * 250  # 3 s noise, 7 s speech, 5 s noise (20 ms hops)
        pick = rv.choose_clip(db, [0.3] * len(db))
        self.assertGreaterEqual(pick["start"], 2.8)
        self.assertLessEqual(pick["start"] + pick["seconds"], 10.3)
        self.assertGreaterEqual(pick["seconds"], 3.0)
        self.assertLessEqual(pick["seconds"], 10.3)

    def test_no_speech_no_clip(self):
        self.assertIsNone(rv.choose_clip([-70.0] * 600, [0.0] * 600))


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
class PrepareCleanupTest(unittest.TestCase):
    def test_prepare_cut_scope_and_cleanup(self):
        with tempfile.TemporaryDirectory() as d:
            runtime = Path(d) / "runtime"
            data = _sample(Path(d) / "s.wav").read_bytes()
            rec, url = rv.validate({"mode": "host", "gender": "female", "consent_id": "vc_1",
                                    "sample": {"url": "https://signed.test/x?sig=SECRET",
                                               "sha256": hashlib.sha256(data).hexdigest(), "ext": "wav"}})
            out = rv.prepare(runtime, "job_abcdefabcdef", rec, url, opener=lambda u, cap: data)
            self.assertEqual(out["status"], "READY")
            folder = rv.vdir(runtime)
            self.assertEqual(oct(folder.stat().st_mode & 0o777), "0o700")
            clip = folder / rv.CLIP
            self.assertEqual(oct(clip.stat().st_mode & 0o777), "0o600")
            self.assertTrue(rv.CLIP_MIN <= out["clip"]["seconds"] <= rv.CLIP_MAX + 0.3)
            self.assertGreaterEqual(out["clip"]["start"], 2.5)
            for p in folder.iterdir():
                self.assertNotIn(b"SECRET", p.read_bytes())
            job = {"schema": rj.SCHEMA, "job_id": "job_abcdefabcdef", "status": "ACTIVE", "voice": out,
                   "cast_files": [{"order": 1, "role": "female_lead", "is_host": True}]}
            rj.write_json(rj.job_path(runtime), job)
            _write(runtime / "runtime" / "character_sources" / "ROAN_CAST_MAP.json",
                   json.dumps({"female_lead": {"character_id": "CHAR-LIN-YUE"}}))
            self.assertEqual(rv.clip(runtime), clip)
            self.assertIsNotNone(rv.s4_override(runtime, "lin_yue", "CHAR-LIN-YUE"))
            self.assertIsNone(rv.s4_override(runtime, "zhao_kai", "CHAR-ZHAO-KAI"))   # other characters: as cast
            self.assertEqual(rv.gender_hint(runtime), ("CHAR-LIN-YUE", "female"))
            # a registry row made from the clip + the submit-time URL map
            s4wav = folder / "s4_lin_yue.wav"
            shutil.copyfile(clip, s4wav)
            rv.register_ref(runtime, "https://files.test/host.wav", s4wav)
            self.assertEqual(rv.local_ref("https://files.test/host.wav", runtime), s4wav)
            rj.write_json(runtime / "runtime" / "voice_registry.json", {"major_roles": [
                {"entity_id": "lin_yue", "voice_source": rv.HOST_VOICE_SOURCE, "local_reference": str(s4wav),
                 "status": "LOCKED_PRODUCTION_READY", "remote_url": "https://files.test/host.wav"}]})
            # roan_job_stop deletes everything and logs it
            cp = SimpleNamespace(roots=lambda: (Path(d) / "engine", runtime))
            with mock.patch("engine_restart.current_episode", return_value=""):
                ok, _ = rj.stop_job(cp, {"job_id": "job_abcdefabcdef", "reason": "cancelled"})
            self.assertTrue(ok)
            self.assertFalse(folder.exists())
            row = rj.read_json(runtime / "runtime" / "voice_registry.json")["major_roles"][0]
            self.assertEqual((row["status"], row["local_reference"]), ("DELETED_CONSENT_SCOPE_ENDED", None))
            log = rj.load_job(runtime)["voice_cleanup"]
            self.assertEqual(log["consent_id"], "vc_1")
            self.assertIn("24 h", log["remote"])
            self.assertIn("主播声音样本", (runtime / "series" / "STATUS.md").read_text(encoding="utf-8"))
            self.assertEqual(rj.report(runtime)["voice"]["mode"], "host")

    def test_sha_mismatch_falls_back_to_synthetic(self):
        with tempfile.TemporaryDirectory() as d:
            rec, url = rv.validate({"mode": "host", "gender": "male", "consent_id": "vc_2",
                                    "sample": {"url": "https://s.test/x", "sha256": "c" * 64, "ext": "mp3"}})
            out = rv.prepare(Path(d), "job_abcdefabcdef", rec, url, opener=lambda u, cap: b"not it")
            self.assertEqual(out["mode"], "synthetic")
            self.assertIn("SHA256_MISMATCH", out["fallback"])
            self.assertEqual(list(rv.vdir(Path(d)).glob("sample.*")), [])

    def test_completed_job_cleans_up_on_tick(self):
        with tempfile.TemporaryDirectory() as d:
            runtime = Path(d) / "runtime"
            _write(rv.vdir(runtime) / rv.CLIP, "pcm")
            _write(rv.vdir(runtime) / rv.STATE, json.dumps({"job_id": "job_abcdefabcdef", "consent_id": "vc_3"}))
            rj.write_json(rj.job_path(runtime), {"schema": rj.SCHEMA, "job_id": "job_abcdefabcdef",
                                                 "status": "ACTIVE", "episodes": 2, "received": ["E01", "E02"],
                                                 "deliveries": {}, "voice": {"mode": "host"}})
            cp = SimpleNamespace(roots=lambda: (Path(d) / "engine", runtime))
            rj.deliver_tick(cp, repairer=False)
            self.assertFalse(rv.vdir(runtime).exists())
            self.assertIn("job completed", rj.load_job(runtime)["voice_cleanup"]["reason"])


class LineTest(unittest.TestCase):
    def test_duration_from_line_length(self):
        self.assertEqual(ra.h3_duration(LINE, "zh"), 6)
        self.assertEqual(ra.h3_duration("想知道后面怎么样？打开 roan.life，输入房间号 1039，来直播间找我。今天直播间在讲圆柄宠物梳。",
                                        "zh"), 8)
        self.assertEqual(ra.h3_duration("Before episode 3, find me live.", "en"), 6)

    def test_lines_only_from_ad_version_2(self):
        job = {"ad": {"placements": ["mid", "end"], "ad_version": 2, "segments_by_episode": {"E01": {
            "room_code": "1039", "sku": None, "lines": {"mid": LINE, "end": None}}}}}
        seg = ra.ad_segment(job, "E01")
        self.assertEqual((ra.ad_line(seg, "mid"), ra.ad_line(seg, "end")), (LINE, None))
        job["ad"].pop("ad_version")
        seg = ra.ad_segment(job, "E01")
        self.assertNotIn("lines", seg)
        self.assertIsNone(ra.ad_line(seg, "mid"))

    def test_prompt_carries_the_line_and_forbids_text(self):
        p = ra.voice_prompt(LINE, "zh", 6, "female", True)
        self.assertIn(f"<d>[Chinese] {LINE}</d>", p)
        self.assertIn("<Audio 1>", p)
        self.assertIn("No on-screen text", p)
        self.assertNotIn("<Audio 1>", ra.voice_prompt("Find me live.", "en", 6, "male", False))

    def test_subtitles_word_for_word_and_timed_to_speech(self):
        words = [{"w": w, "s": s, "e": e} for w, s, e in [
            ("剧", 0.0, .34), ("里", .34, .54), ("的", .54, .72), ("我,", .72, 1.06), ("现在", 1.38, 1.66),
            ("就", 1.66, 1.92), ("在", 1.92, 2.12), ("直", 2.12, 2.32), ("播", 2.32, 2.52), ("间,", 2.52, 2.86),
            ("第二", 3.2, 3.44), ("集", 3.44, 3.66), ("之前", 3.66, 4.1), ("来", 4.1, 4.42), ("找", 4.42, 4.56),
            ("我。", 4.56, 4.98)]]
        cues = ra.subtitle_cues(LINE, "zh", {"start": 0.0, "end": 4.98, "words": words}, 6.58)
        self.assertEqual("".join(c["text"] for c in cues).replace("，", ""), LINE.replace("，", ""))
        for a, b in zip(cues, cues[1:]):
            self.assertLessEqual(a["end"], b["start"])
        self.assertLess(cues[0]["start"], 0.2)
        self.assertAlmostEqual(cues[-1]["end"], 5.33, delta=0.05)
        en = ra.subtitle_cues("Before episode three, come find me live in the room tonight.", "en",
                              {"start": 0.2, "end": 4.0}, 6.0)
        self.assertEqual(" ".join(c["text"] for c in en), "Before episode three, come find me live in the room tonight.")


class FakeHV:
    """hopsapi_video_client stand-in: every create returns a task; outcomes are scripted per call."""
    EXT_BY_MIME = {"audio/wav": "wav", "image/png": "png"}

    def __init__(self, clip: Path, outcomes: list[str]):
        self.clip, self.outcomes, self.created, self.uploads = clip, list(outcomes), [], []

    def upload_bytes(self, data, *, file_name, upload_path, mime):
        self.uploads.append(file_name)
        return {"url": f"https://files.test/{file_name}", "sha256": hashlib.sha256(data).hexdigest()}

    def sniff_mime(self, data, name=""):
        return "audio/wav"

    def build_omni_request(self, **kw):
        return {"model": "MiniMax-H3", "task": "OmniVideo", "input": kw}

    def create_task(self, req):
        self.created.append(req)
        return {"task_id": f"tsk_{len(self.created)}"}

    def query_task(self, task_id):
        out = self.outcomes[int(task_id.split("_")[1]) - 1]
        if out == "fail":
            return {"remote_status": "failed", "error": "424", "cost": None}
        return {"remote_status": "completed", "urls": ["https://cdn.test/v.mp4"], "cost": 6.51}

    def download_video(self, url, dest):
        shutil.copyfile(self.clip, dest)
        return {"path": str(dest)}


@unittest.skipUnless(HAVE_PIL and HAVE_FFMPEG, "Pillow / ffmpeg not installed")
class VoiceRenderTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        d = Path(self._tmp.name)
        self.engine, self.runtime, self.work = d / "engine", d / "runtime", d / "work"
        self.engine.mkdir()
        self.cut = d / "story.mp4"
        _ffmpeg("-f", "lavfi", "-i", "color=c=red:s=360x640:r=24:d=7", "-f", "lavfi", "-i",
                "color=c=blue:s=360x640:r=24:d=7", "-f", "lavfi", "-i", "color=c=0x0e0c0a:s=360x640:r=24:d=3",
                "-f", "lavfi", "-i", "sine=f=440:r=48000:d=17", "-filter_complex",
                "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]", "-map", "[v]", "-map", "3:a", "-ac", "2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(self.cut))
        self.take = d / "take.mp4"  # an H3-shaped take: 9:16, 6.58 s, with audio
        _ffmpeg("-f", "lavfi", "-i", "testsrc=s=432x768:r=24:d=6.58", "-f", "lavfi", "-i",
                "sine=f=300:r=48000:d=6.58", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                "-shortest", str(self.take))
        asm = self.work / "E01" / "assembly"
        _write(asm / "E01_release_timeline.json", json.dumps({"segments": [
            {"unit_id": "U1", "output_start": 0.0, "output_end": 7.0},
            {"unit_id": "U2", "output_start": 7.0, "output_end": 14.0}]}))
        _write(asm / "E01_BURNIN_SUBTITLES.json", json.dumps({"rows": [{"start": 1.0, "end": 6.5}]}))
        from PIL import Image
        photo = d / "host.png"
        Image.new("RGB", (600, 800), (200, 180, 170)).save(photo)
        self.job = {"job_id": "job_abcdefabcdef", "title": "T", "display_title": "T", "language": "zh",
                    "episodes": 1, "cast_files": [{"order": 1, "file": str(photo), "is_host": True}],
                    "voice": {"mode": "synthetic", "gender": "female"},
                    "ad": {"placements": ["end", "mid"], "mid_at": 0.6, "host_name": "Ella", "ad_version": 2,
                           "segments_by_episode": {"E01": {"room_code": "1092", "sku": {"name": "圆柄宠物梳"},
                                                           "lines": {"mid": LINE, "end": None}}}}}
        self.cp = SimpleNamespace(roots=lambda: (self.engine, self.runtime))
        self.speech = {"start": 0.1, "end": 4.98, "words": [], "transcript": LINE, "recall": 1.0, "method": "ASR"}

    def tearDown(self):
        self._tmp.cleanup()

    def render(self, hv, speech=None, burned=()):
        sp = speech or self.speech
        with mock.patch.dict(os.environ, {"NALU_WORK_ROOT": str(self.work)}), \
                mock.patch.object(ra, "measure_speech", return_value=sp), \
                mock.patch.object(ra, "burned_text", return_value=list(burned)):
            return ra.render(self.cp, self.job, "E01", self.cut, h3=hv, sleep=lambda s: None)

    def attempts(self):
        path = next(self.work.rglob("E01_ad_mid_h3.json"))
        return json.loads(path.read_text(encoding="utf-8"))["attempts"]

    def seeds(self, hv):
        return [req["input"].get("seed") for req in hv.created]

    def test_every_paid_take_has_its_own_seed_and_a_failed_one_is_retried_without(self):
        hv = FakeHV(self.take, ["fail", "ok"])
        self.render(hv)
        first, second = self.seeds(hv)
        self.assertIsInstance(first, int)
        self.assertIsNone(second)  # the last try must not hang on the seed
        self.assertEqual(self.attempts()[1]["h3_seed"]["held"], first)

    def test_the_seed_switch_reaches_the_ad(self):
        self.runtime.mkdir(parents=True, exist_ok=True)
        (self.runtime / "qingshan.json").write_text(json.dumps({"generation": {"h3_seed": "off"}}), encoding="utf-8")
        hv = FakeHV(self.take, ["ok"])
        self.render(hv)
        self.assertEqual(self.seeds(hv), [None])
        self.assertNotIn("h3_seed", self.attempts()[0])

    def test_a_lost_answer_is_not_bought_twice(self):
        class HopsapiResponseLost(RuntimeError):
            pass

        hv = FakeHV(self.take, [])
        calls = []
        hv.create_task = lambda req: calls.append(req) or (_ for _ in ()).throw(HopsapiResponseLost("timeout"))
        rec = self.render(hv)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.attempts()[-1]["status"], "RESPONSE_LOST")
        self.assertIn("AD_VOICE_FAILED", json.dumps(rec))

    def broken_then_fetched(self, broken):
        hv = FakeHV(self.take, ["ok"])
        with mock.patch.object(hv, broken, side_effect=OSError("network")):
            self.render(hv)
        self.assertEqual((len(hv.created), self.attempts()[-1]["status"]), (1, "UNRESOLVED"))
        state = next(self.work.rglob("E01_ad_mid_h3.json"))
        with mock.patch.object(ra, "measure_speech", return_value=self.speech), \
                mock.patch.object(ra, "burned_text", return_value=[]):
            out = ra.voice_ads(self.cp, self.job, "E01", ra.ad_segment(self.job, "E01"), state.parent,
                               json.loads(state.read_text(encoding="utf-8"))["spec"], {}, hv=hv, sleep=lambda s: None)
        self.assertEqual(len(hv.created), 1)  # fetched, not bought again
        self.assertIn("clip", out["mid"])

    def test_a_paid_take_whose_status_could_not_be_read_is_not_bought_again(self):
        self.broken_then_fetched("query_task")

    def test_a_paid_take_that_could_not_be_downloaded_is_not_bought_again(self):
        self.broken_then_fetched("download_video")

    def test_a_finished_take_without_a_link_is_not_bought_again(self):
        hv = FakeHV(self.take, ["ok"])
        hv.query_task = lambda t: {"remote_status": "completed", "urls": [], "cost": 6.51}
        self.render(hv)
        self.assertEqual((len(hv.created), self.attempts()[-1]["status"]), (1, "UNRESOLVED"))

    def test_a_short_network_fault_while_polling_is_waited_out(self):
        hv = FakeHV(self.take, ["ok"])
        real, left = hv.query_task, [OSError("reset"), OSError("reset")]
        hv.query_task = lambda t: (_ for _ in ()).throw(left.pop()) if left else real(t)
        rec = self.render(hv)
        self.assertEqual((len(hv.created), rec["mid"]["voice"]["status"]), (1, "VOICE_OVER"))

    def test_voice_over_mid_static_end_real_ad_seconds(self):
        hv = FakeHV(self.take, ["ok"])
        rec = self.render(hv)
        self.assertEqual(rec["status"], "APPLIED", rec.get("error"))
        self.assertEqual(len(hv.created), 1)                        # only the placement with a line
        req = hv.created[0]["input"]
        self.assertEqual((req["duration"], req["resolution"], req["aspect_ratio"]), (6, "480p", "9:16"))
        self.assertEqual(req["audio_urls"], [])                     # synthetic, no drama voice yet: prompt gender
        self.assertIn("woman", req["prompt"])
        self.assertEqual(rec["mid"]["voice"]["status"], "VOICE_OVER")
        self.assertAlmostEqual(rec["mid"]["seconds"], 6.58, delta=0.06)
        self.assertNotIn("voice", rec["end"])                       # end has no line: the static 5 s card
        self.assertAlmostEqual(rec["ad_seconds"], 6.58 + 5.0, delta=0.1)
        self.assertAlmostEqual(rec["seconds"], rec["drama_seconds"] + rec["ad_seconds"], delta=0.35)
        self.assertEqual(rec["copy"]["mid"]["texts"]["timer"], "7s · 剧情马上继续")
        self.assertEqual(rec["ad_credits"], 6.51)
        rows = [json.loads(x) for x in (self.runtime / "series" / ra.LEDGER).read_text().splitlines()]
        self.assertEqual((rows[0]["task_id"], rows[0]["credits"], rows[0]["status"]), ("tsk_1", 6.51, "ACCEPTED"))
        again = self.render(FakeHV(self.take, ["ok"]))
        self.assertTrue(again.get("cached"))

    def test_line_too_long_falls_back_without_retry(self):
        hv = FakeHV(self.take, ["ok", "ok"])
        rec = self.render(hv, speech={**self.speech, "end": 8.4})
        self.assertEqual(rec["status"], "APPLIED", rec.get("error"))
        self.assertEqual(len(hv.created), 1)
        self.assertEqual(rec["mid"]["voice"]["status"], "STATIC_FALLBACK")
        self.assertIn("ad_line_too_long", rec["warnings"])
        self.assertAlmostEqual(rec["ad_seconds"], 10.0, delta=0.05)

    def test_failure_retried_once_then_static(self):
        hv = FakeHV(self.take, ["fail", "fail", "ok"])
        rec = self.render(hv)
        self.assertEqual(len(hv.created), 2)
        self.assertEqual(rec["mid"]["voice"]["status"], "STATIC_FALLBACK")
        self.assertTrue(any(w.startswith("AD_VOICE_FALLBACK:mid") for w in rec["warnings"]))

    def test_burned_text_retry_succeeds(self):
        hv = FakeHV(self.take, ["ok", "ok"])
        calls = iter([["0.5:LOGO"], []])
        with mock.patch.dict(os.environ, {"NALU_WORK_ROOT": str(self.work)}), \
                mock.patch.object(ra, "measure_speech", return_value=self.speech), \
                mock.patch.object(ra, "burned_text", side_effect=lambda c, s: next(calls)):
            rec = ra.render(self.cp, self.job, "E01", self.cut, h3=hv, sleep=lambda s: None)
        self.assertEqual(len(hv.created), 2)
        self.assertEqual(rec["mid"]["voice"]["status"], "VOICE_OVER")
        self.assertEqual(rec["ad_credits"], 13.02)

    def test_host_clip_is_the_audio_reference(self):
        clip = _sample(Path(self._tmp.name) / "clip.wav", (0.2, 5.0), 5.5)
        with mock.patch.object(ra, "voice_reference", return_value=(clip, "ROAN_HOST_SAMPLE")):
            hv = FakeHV(self.take, ["ok"])
            rec = self.render(hv)
        self.assertEqual(len(hv.created[0]["input"]["audio_urls"]), 1)
        self.assertIn("<Audio 1>", hv.created[0]["input"]["prompt"])
        self.assertEqual(rec["mid"]["voice"]["audio_ref"], "ROAN_HOST_SAMPLE")


class SubmitterTest(unittest.TestCase):
    def test_host_url_resolves_to_local_bytes(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import submit_giggle_video_manifest_v2 as sub
        with tempfile.TemporaryDirectory() as d:
            runtime = Path(d)
            wav = _write(rv.vdir(runtime) / "s4_x.wav", "pcm")
            rv.register_ref(runtime, "https://files.test/h.wav", wav)
            with mock.patch.dict(os.environ, {"NALU_RUNTIME_ROOT": str(runtime)}):
                self.assertEqual(sub._roan_host_reference("https://files.test/h.wav"), wav)
                self.assertIsNone(sub._roan_host_reference("https://files.test/other.wav"))
                wav.write_text("changed")
                self.assertIsNone(sub._roan_host_reference("https://files.test/h.wav"))  # sha-checked


class PipelineHookTest(unittest.TestCase):
    """nalu_pipeline S4: only the host's character takes the host clip (0 credits, HopsAPI 24 h upload, registry
    row marked with its consent); the casting check learns the host's gender."""

    def setUp(self):
        for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
            if str(_p) not in sys.path:
                sys.path.insert(0, str(_p))
        import nalu_pipeline as npl
        self.npl = npl

    def test_gender_hint_only_fills_a_missing_gender(self):
        fake = SimpleNamespace(gender_hint=lambda rt: ("CHAR-LIN-YUE", "female"))
        contract = {"character_entities": [{"character_id": "CHAR-LIN-YUE"}, {"character_id": "CHAR-ZHAO"},
                                           {"character_id": "CHAR-LIN-YUE", "gender": "male"}]}
        with mock.patch.object(self.npl, "_roan_voice_module", return_value=fake):
            out = self.npl.roan_host_gender_hint(contract)
        self.assertEqual([e.get("gender") for e in out["character_entities"]], ["female", None, "male"])
        self.assertNotIn("gender", contract["character_entities"][0])            # input untouched

    def test_s4_host_clip_replaces_synthesis_for_the_host_only(self):
        npl = self.npl
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            clip = _write(d / "host_ref.wav", "pcm")
            vfolder = d / "series" / "roan_voice"
            vfolder.mkdir(parents=True)
            fake_rv = SimpleNamespace(vdir=lambda rt: vfolder, register_ref=mock.Mock())
            p = SimpleNamespace(voice_upload_dir=d / "uploads")
            p.voice_upload_dir.mkdir()
            task = {"entity_id": "lin_yue", "character_id": "CHAR-LIN-YUE",
                    "request": {"voice_id": "female-shaonv", "text": "x"}}
            host = {"clip": clip, "gender": "female", "consent_id": "vc_1", "job_id": "job_abcdefabcdef"}
            fake_hv = SimpleNamespace(upload_bytes=lambda data, **kw: {"url": "https://files.test/h.wav",
                                                                        "sha256": "a" * 64, "expires_at": "t"})
            with mock.patch.object(npl, "roan_host_voice", side_effect=lambda e, c=None: host if e == "lin_yue" else None), \
                    mock.patch.object(npl, "_roan_voice_module", return_value=fake_rv), \
                    mock.patch.object(npl, "media_seconds", return_value=4.2), \
                    mock.patch.dict(sys.modules, {"hopsapi_video_client": fake_hv}), \
                    mock.patch.dict(os.environ, {"HOPSAPI_API_KEY": "k"}):
                out = npl.s4_generate_one(SimpleNamespace(), p, task)
            self.assertEqual(out["status"], npl.PASS)
            self.assertEqual(out["receipt"]["file_url"], "https://files.test/h.wav")
            self.assertTrue(out["receipt"]["asset_id"].startswith("roan_host_voice:"))
            self.assertEqual(Path(out["wav"]).parent, vfolder)
            fake_rv.register_ref.assert_called_once()
            self.assertFalse(out["steps"][0]["paid"])


if __name__ == "__main__":
    unittest.main()
