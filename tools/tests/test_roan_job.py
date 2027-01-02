"""ROAN job mode (phase 2, 2026-11-30, roan_job.py): a ROAN brief becomes a new series on one device -- the old
series parked (moved, never deleted), a fresh single-mode runtime, the customer's script as the delivered source,
cast photos for the identity step, X2C off, finished cuts uploaded for the ROAN service, one episode per release."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills" / "nalu-claude-code" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import codex_production as cpm  # noqa: E402
import deployment_mode as dm  # noqa: E402
import engine_restart as er  # noqa: E402
import fleet_sync  # noqa: E402
import roan_job as rj  # noqa: E402

SCRIPT = "Title: The Last Ferry\nScene 1. Pier, dusk. LIN waits.\nLIN: If he is not here by the third horn, I leave.\n"
PHOTO = b"\xff\xd8\xff\xe0" + b"0" * 600


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def payload(**over):
    p = {"job_id": "job_0123456789abcdef", "brief_id": "brf_1", "account": "ra_test_e2e", "language": "zh",
         "title": "The Last Ferry", "episodes": 2, "seconds_per_episode": 90, "released_through": 1,
         "script": {"url": "https://x.test/script.txt", "sha256": sha(SCRIPT.encode()), "filename": "script.pdf"},
         "cast": {"mode": "provided", "members": [
             {"order": 2, "role": "female_lead", "url": "https://x.test/2.jpg", "sha256": sha(PHOTO), "ext": "jpg"},
             {"order": 1, "role": "male_lead", "url": "https://x.test/1.jpg", "sha256": sha(PHOTO), "ext": "jpg"}]},
         "budget_cap_credits": 500}
    p.update(over)
    return p


def opener(url, cap):
    return SCRIPT.encode() if url.endswith(".txt") else PHOTO


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


def _write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class Series:
    """A device with series 《Lost Innocence》 mid E19 (E18 delivered)."""

    def __init__(self, d: Path):
        self.d, self.engine, self.runtime, self.archive = d, d / "engine", d / "runtime", d / "archive"
        e, r = self.engine, self.runtime
        e.mkdir()
        _git(e, "init", "-q")
        _write(e / ".gitignore", "/workflow/*\n")
        _write(e / "README", "x")
        _git(e, "add", "-A")
        _git(e, "commit", "-qm", "c")
        for ep in ("E18", "E19"):
            _write(e / "workflow" / "nalu" / ep / "assembly" / "a.json", "{}")
            _write(e / "workflow" / "claude_writer_agent" / "scripts" / f"{ep}_GENERATION_CONTRACT_v1.json", "{}")
            _write(e / "workflow" / "tasks" / "giggle_video_submit_transactions" / ep / "t.json", "{}")
            _write(r / "claude_code" / ep / "session.json", json.dumps({"engine": "codex", "pid": None}))
        _write(r / "deliverables" / "E18" / "E18_final_9x16.mp4", "v")
        _write(r / "credentials" / "fleet_token", "tok\n")
        _write(r / "credentials" / "llm_provider.json", "{}")
        _write(r / "qingshan.json", json.dumps({"project": {"title": "Lost Innocence", "language": "en-US"}}))
        _write(r / "series" / "CURRENT_EPISODE", "E19\n")
        _write(r / "series" / "PAUSED", "paused\n")

    def env(self):
        return mock.patch.dict(os.environ, {"NALU_ENGINE_ROOT": str(self.engine), "NALU_RUNTIME_ROOT": str(self.runtime),
                                            "NALU_WORK_ROOT": str(self.engine / "workflow" / "nalu"),
                                            "NALU_ARCHIVE_ROOT": str(self.archive)})


class ValidateTest(unittest.TestCase):
    def test_normalises_and_orders_cast(self):
        job = rj.validate(payload())
        self.assertEqual([m["role"] for m in job["cast"]], ["male_lead", "female_lead"])
        self.assertEqual(job["cast"][0]["ext"], ".jpg")
        self.assertEqual(job["script"]["filename"], "script.pdf")

    def test_rejects_bad_input(self):
        for bad in (payload(job_id="x"), payload(account="bob"), payload(language="fr"),
                    payload(script={"url": "http://x/s", "sha256": "0" * 64}), payload(episodes=0),
                    payload(released_through=3), payload(budget_cap_credits=10),
                    payload(cast={"mode": "provided", "members": []})):
            with self.assertRaises(rj.JobError):
                rj.validate(bad)

    def test_video_spec(self):
        self.assertIsNone(rj.validate(payload())["video"])  # no spec: project config (engine default 480p)
        self.assertEqual(rj.validate(payload(video={"orientation": "portrait", "resolution": "480p"}))["video"],
                         {"orientation": "portrait", "resolution": "480p"})
        self.assertEqual(rj.validate(payload(video={"orientation": "portrait"}))["video"]["resolution"], "768p")
        self.assertEqual(rj.validate_video({"orientation": "portrait", "resolution": "768P"})["resolution"], "768p")
        self.assertEqual(rj.validate_video({"orientation": "landscape", "resolution": "480p"}),
                         {"orientation": "landscape", "resolution": "480p"})  # owner 2026-12-02: landscape supported
        for bad, code in (({"orientation": "square", "resolution": "768p"}, "VIDEO_ORIENTATION_NOT_SUPPORTED"),
                          ({"orientation": "portrait", "resolution": "1080p"}, "VIDEO_RESOLUTION_NOT_SUPPORTED"),
                          ("768p", "BAD_VIDEO_SPEC")):
            with self.assertRaisesRegex(rj.JobError, code):
                rj.validate(payload(video=bad))

    def test_download_checks_sha(self):
        with tempfile.TemporaryDirectory() as d:
            job = rj.validate(payload())
            files = rj.download_assets(job, Path(d), opener)
            self.assertEqual(files["script"].read_text(), SCRIPT)
            with self.assertRaisesRegex(rj.JobError, "SHA256_MISMATCH:script"):
                rj.download_assets(rj.validate(payload(script={"url": "https://x/s.txt", "sha256": "1" * 64})),
                                   Path(d) / "b", opener)


class CastExtrasTest(unittest.TestCase):
    """DRAMA-IP-1 cast extension (2026-12-03): name / is_host / relation / photos[]; the old shape still works."""
    PHOTO2 = b"\xff\xd8\xff\xe0" + b"1" * 600

    def opener2(self, url, cap):
        return self.PHOTO2 if url.endswith("/1b.jpg") else opener(url, cap)

    def extended(self):
        members = [
            {"order": 1, "role": "male_lead", "url": "https://x.test/1.jpg", "sha256": sha(PHOTO), "ext": "jpg",
             "name": "Old Gao", "is_host": True, "relation": "self",
             "photos": [{"url": "https://x.test/1b.jpg", "sha256": sha(self.PHOTO2), "ext": "jpg"},
                        {"url": "https://x.test/1c.jpg", "sha256": "f" * 64, "ext": "jpg"},   # fails sha: dropped
                        {"url": "http://x.test/bad.jpg", "sha256": "e" * 64, "ext": "jpg"},   # not https: dropped
                        {"url": "https://x.test/1.jpg", "sha256": sha(PHOTO), "ext": "jpg"}]},  # = primary
            {"order": 2, "role": "female_lead", "url": "https://x.test/2.jpg", "sha256": sha(PHOTO), "ext": "jpg",
             "is_host": True, "name": "Mei"}]
        return payload(episodes=1, released_through=1, cast={"mode": "provided", "members": members},
                       theme="suspense", purpose="host_ip", ai_casting_for_rest=True,
                       ad={"placements": ["end"], "segments_by_episode": {"E01": {"room_code": "1092"}}})

    def test_extended_members_validate_download_install_and_dispatch(self):
        job = rj.validate(self.extended())
        lead, second = job["cast"]
        self.assertEqual((lead["name"], lead["is_host"], lead["relation"]), ("Old Gao", True, "self"))
        self.assertEqual(len(lead["photos"]), 2)
        self.assertNotIn("is_host", second)                       # only order 1 is the host
        self.assertEqual((job["purpose"], job["theme"], job["ai_casting_for_rest"]), ("host_ip", "suspense", True))
        self.assertEqual(job["ad"]["segments_by_episode"]["E01"]["room_code"], "1092")
        with tempfile.TemporaryDirectory() as d:
            files = rj.download_assets(job, Path(d) / "stage", self.opener2)
            self.assertIn("cast_1_2", files)
            self.assertNotIn("cast_1_3", files)                   # a bad extra photo never fails the order
            rt = Path(d) / "rt"
            out = rj.install_sources(ROOT, rt, job, files, dict(os.environ))
            row = out["cast_files"][0]
            self.assertEqual(row["name"], "Old Gao")
            self.assertEqual([Path(p).name for p in row["more_photos"]], ["male_lead_2.jpg"])
            job["cast_files"] = out["cast_files"]
            text = rj.dispatch_text(job, rt)
            self.assertIn("直播间主播本人", text)
            self.assertIn("演剧本角色「Old Gao」", text)
            self.assertIn("male_lead_2.jpg", text)
            self.assertIn("SD-TEST-1", text)

    def test_old_single_photo_shape_unchanged(self):
        job = rj.validate(payload())
        self.assertEqual(set(job["cast"][0]), {"order", "role", "url", "sha256", "ext"})
        for key in ("theme", "purpose", "ad", "ai_casting_for_rest"):
            self.assertNotIn(key, job)


class ParkTest(unittest.TestCase):
    def test_park_moves_the_whole_series_never_deletes(self):
        with tempfile.TemporaryDirectory() as d:
            s = Series(Path(d))
            with s.env(), mock.patch.object(er, "stop_episode", return_value={"stopped": [{"pid": 1}]}) as stop:
                out = rj.park_series(s.engine, s.runtime, reason="test")
            stop.assert_called_once_with(s.runtime, "E19")
            arch = Path(out["archive"])
            self.assertEqual(out["episodes"], ["E18", "E19"])
            self.assertEqual(out["series_title"], "Lost Innocence")
            self.assertEqual(out["move_failed"], [])
            self.assertFalse(s.runtime.exists())
            self.assertTrue((arch / "runtime/deliverables/E18/E18_final_9x16.mp4").is_file())
            self.assertTrue((arch / "engine/workflow/nalu/E19/assembly/a.json").is_file())
            self.assertTrue((arch / "engine/workflow/claude_writer_agent/scripts/E18_GENERATION_CONTRACT_v1.json").is_file())
            self.assertTrue((arch / "engine/workflow/tasks/giggle_video_submit_transactions/E19/t.json").is_file())
            self.assertFalse((s.engine / "workflow/nalu/E18").exists())
            self.assertTrue((s.engine / "README").is_file())
            manifest = json.loads((arch / "manifest.json").read_text())
            self.assertIn("restore_hint", manifest)
            self.assertTrue(all(r["status"] == "MOVED" for r in manifest["moved"]))


class FreshRuntimeTest(unittest.TestCase):
    """The real bootstrap + fixups of this engine checkout, into a temporary runtime."""

    def test_fresh_runtime_single_mode_language_title_credentials(self):
        with tempfile.TemporaryDirectory() as d:
            parked = Path(d) / "parked"
            _write(parked / "credentials" / "fleet_token", "tok")
            rt = Path(d) / "rt"
            job = rj.validate(payload(language="en"))
            env = {**os.environ, "NALU_RUNTIME_ROOT": str(rt)}
            out = rj.fresh_runtime(ROOT, rt, parked, job, env)
            self.assertEqual((out["bootstrap_rc"], out["fixups_rc"]), (0, 0))
            self.assertEqual(out["credentials"], ["fleet_token"])
            cfg = json.loads((rt / "qingshan.json").read_text())
            self.assertEqual(cfg["project"]["language"], "en-US")
            self.assertEqual(cfg["project"]["title"], "The Last Ferry")
            self.assertEqual(cfg["generation"]["budget_cap_credits_per_episode"], 500)
            self.assertEqual(dm.resolve(rt)["mode"], "single")
            self.assertTrue((rt / ".nalu_setup_owner").is_file())
            self.assertTrue((rt / "runtime" / "character_sources").is_dir())

    def test_fresh_runtime_writes_the_order_resolution_only_when_given(self):
        tools = str(ROOT / "lines/nalu/runtime/tools")
        if tools not in sys.path:
            sys.path.insert(0, tools)
        import nalu_video_model as nvm  # noqa: PLC0415
        with tempfile.TemporaryDirectory() as d:
            for video, want, written in ((None, "480p", False),
                                         ({"orientation": "portrait", "resolution": "768p"}, "768p", True),
                                         ({"orientation": "portrait", "resolution": "480p"}, "480p", True),
                                         ({"orientation": "landscape", "resolution": "480p"}, "480p", True)):
                rt = Path(d) / f"rt_{want}_{written}"
                job = rj.validate(payload(video=video))
                env = {**os.environ, "NALU_RUNTIME_ROOT": str(rt)}
                out = rj.fresh_runtime(ROOT, rt, None, job, env)
                cfg = json.loads((rt / "qingshan.json").read_text())
                self.assertEqual("h3_resolution" in cfg["generation"], written)
                self.assertEqual(out.get("h3_resolution"), want if written else None)
                aspect = {"landscape": "16:9", "portrait": "9:16"}.get((video or {}).get("orientation"))
                self.assertEqual(cfg["generation"].get("aspect_ratio"), aspect)
                self.assertEqual(out.get("aspect_ratio"), aspect)
                with mock.patch.object(nvm, "config_path", return_value=rt / "qingshan.json"):
                    self.assertEqual(nvm.configured_h3_resolution(), want)  # what S2 locks for a new episode
                    self.assertEqual(nvm.configured_aspect_ratio(), aspect)

    def test_install_sources_writes_delivered_index_and_cast(self):
        with tempfile.TemporaryDirectory() as d:
            rt = Path(d) / "rt"
            job = rj.validate(payload(episodes=1, released_through=1))
            files = rj.download_assets(job, Path(d) / "stage", opener)
            out = rj.install_sources(ROOT, rt, job, files, dict(os.environ))
            src = rt / "sources" / "The_Last_Ferry"
            self.assertEqual((src / "delivered" / "script.txt").read_text(), SCRIPT)
            self.assertEqual(out["intake_rc"], 0, out)
            self.assertTrue((src / "SOURCE_INDEX.json").is_file())
            self.assertEqual([c["role"] for c in out["cast_files"]], ["male_lead", "female_lead"])
            self.assertTrue((src / "cast" / "male_lead.jpg").is_file())
            self.assertEqual(dm.source_check(rt), None if dm.is_single(rt) else None)


class StartJobTest(unittest.TestCase):
    def _cp(self, s: Series):
        started = []

        def starter(ep, brief):
            started.append((ep, brief))
            return {"status": "STARTED", "pid": 42}
        return SimpleNamespace(roots=lambda: (s.engine, s.runtime)), starter, started

    def test_start_parks_bootstraps_dispatches_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            s = Series(Path(d))
            cp, starter, started = self._cp(s)

            def fresh(engine, runtime, parked, job, env):
                runtime.mkdir(parents=True)
                (runtime / "credentials").mkdir()
                dm.write("single", "open", runtime)
                return {"fake": True}

            with s.env(), mock.patch.object(er, "stop_episode", return_value={"stopped": []}), \
                    mock.patch.object(rj, "fresh_runtime", side_effect=fresh), \
                    mock.patch.object(Path, "home", return_value=Path(d) / "home"):
                ok, out = rj.start_job(cp, payload(), opener=opener, starter=starter)
                self.assertTrue(ok, out)
                self.assertEqual(out["status"], "STARTED_JOB")
                self.assertTrue(Path(out["parked"]["archive"]).is_dir())
                self.assertEqual(started[0][0], "E01")
                dispatch = (s.runtime / "briefs" / "E01_DISPATCH.md").read_text()
                for needle in ("target_seconds：**90**", "dialogue_language：`zh`", "X2C 发行关闭", "male_lead",
                               "__SOURCE_PHOTO", "budget_cap：500", "job_0123456789abcdef", "总集数：**2 集**"):
                    self.assertIn(needle, dispatch)
                job = rj.load_job(s.runtime)
                self.assertEqual((job["status"], job["released_through"], job["episodes"]), ("ACTIVE", 1, 2))
                self.assertFalse((s.runtime / "series" / "PAUSED").exists())
                self.assertIn("不发行 X2C", dm.codex_section(s.runtime))
                # the same command again (a re-sent command) does nothing
                ok2, out2 = rj.start_job(cp, payload(), opener=opener, starter=starter)
                self.assertTrue(ok2)
                self.assertEqual(out2["status"], "ALREADY_STARTED")
                self.assertEqual(len(started), 1)
                ok3, out3 = rj.start_job(cp, payload(job_id="job_otherotherother"), opener=opener, starter=starter)
                self.assertFalse(ok3)
                self.assertEqual(out3["error"], "ANOTHER_JOB_ACTIVE")

    def test_video_spec_reaches_dispatch_record_and_report(self):
        with tempfile.TemporaryDirectory() as d:
            s = Series(Path(d))
            cp, starter, started = self._cp(s)
            seen = {}

            def fresh(engine, runtime, parked, job, env):
                seen["video"] = job["video"]
                runtime.mkdir(parents=True)
                dm.write("single", "open", runtime)
                return {}

            with s.env(), mock.patch.object(er, "stop_episode", return_value={"stopped": []}), \
                    mock.patch.object(rj, "fresh_runtime", side_effect=fresh), \
                    mock.patch.object(Path, "home", return_value=Path(d) / "home"):
                ok, out = rj.start_job(cp, payload(video={"orientation": "portrait", "resolution": "768p"}),
                                       opener=opener, starter=starter)
            self.assertTrue(ok, out)
            self.assertEqual(seen["video"]["resolution"], "768p")
            self.assertIn("MiniMax-H3 768p", (s.runtime / "briefs" / "E01_DISPATCH.md").read_text())
            self.assertEqual(rj.report(s.runtime)["video"], {"orientation": "portrait", "resolution": "768p"})
            parked = Path(out["parked"]["archive"]) / "runtime" / "qingshan.json"
            self.assertNotIn("generation", json.loads(parked.read_text()))  # the parked series' config untouched

    def test_landscape_order_starts_a_16x9_job(self):
        with tempfile.TemporaryDirectory() as d:
            s = Series(Path(d))
            cp, starter, started = self._cp(s)
            seen = {}

            def fresh(engine, runtime, parked, job, env):
                seen["video"] = job["video"]
                runtime.mkdir(parents=True)
                dm.write("single", "open", runtime)
                return {}

            with s.env(), mock.patch.object(er, "stop_episode", return_value={"stopped": []}), \
                    mock.patch.object(rj, "fresh_runtime", side_effect=fresh), \
                    mock.patch.object(Path, "home", return_value=Path(d) / "home"):
                ok, out = rj.start_job(cp, payload(video={"orientation": "landscape", "resolution": "480p"}),
                                       opener=opener, starter=starter)
            self.assertTrue(ok, out)
            self.assertEqual(seen["video"]["orientation"], "landscape")
            dispatch = (s.runtime / "briefs" / "E01_DISPATCH.md").read_text()
            self.assertIn("横屏 16:9", dispatch)
            self.assertIn("generation.aspect_ratio", dispatch)

    def test_unknown_orientation_fails_loudly_and_touches_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            s = Series(Path(d))
            cp, starter, started = self._cp(s)
            with s.env(), mock.patch.object(Path, "home", return_value=Path(d) / "home"):
                ok, out = rj.start_job(cp, payload(video={"orientation": "square", "resolution": "768p"}),
                                       opener=opener, starter=starter)
            self.assertFalse(ok)
            self.assertEqual(out["error"], "VIDEO_ORIENTATION_NOT_SUPPORTED:square")
            self.assertIn("VIDEO_ORIENTATION_NOT_SUPPORTED", (s.runtime / "series" / "STATUS.md").read_text())
            self.assertTrue((s.runtime / "series" / "CURRENT_EPISODE").is_file())
            self.assertEqual(started, [])

    def test_bad_download_leaves_the_series_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            s = Series(Path(d))
            cp, starter, started = self._cp(s)
            with s.env(), mock.patch.object(Path, "home", return_value=Path(d) / "home"):
                ok, out = rj.start_job(cp, payload(script={"url": "https://x/s.txt", "sha256": "2" * 64}),
                                       opener=opener, starter=starter)
            self.assertFalse(ok)
            self.assertTrue(out["error"].startswith("SHA256_MISMATCH"))
            self.assertTrue((s.runtime / "series" / "CURRENT_EPISODE").is_file())
            self.assertEqual(started, [])


class DisplayTitleTest(unittest.TestCase):
    def test_en_order_takes_the_scripts_english_title(self):
        job = {"job_id": "job_x1234", "language": "en", "title": "守夜人老高"}
        self.assertEqual(rj.display_title(job, "THE NIGHT GUARD\n\nWritten by X\n中文剧名：《守夜人老高》\n"),
                         "The Night Guard")
        self.assertEqual(rj.display_title(job, "中文剧名：《守夜人老高》\nEnglish title: The Night Guard\n"),
                         "The Night Guard")
        self.assertEqual(rj.display_title(job, "第1集\n老高上班\n"), "守夜人老高")  # nothing better: glyph fallback
        self.assertEqual(rj.display_title({**job, "title": "The Last Ferry"}, "X"), "The Last Ferry")
        self.assertEqual(rj.display_title({**job, "language": "zh"}, "THE NIGHT GUARD"), "守夜人老高")


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        d = Path(self._tmp.name)
        self.engine, self.runtime = d / "engine", d / "runtime"
        self.engine.mkdir()
        rj.write_json(rj.job_path(self.runtime), {"schema": rj.SCHEMA, "job_id": "job_abcdefabcdef", "status": "ACTIVE",
                                                  "episodes": 2, "released_through": 1, "received": [],
                                                  "deliveries": {}})
        log = _write(d / "E01.jsonl", json.dumps(
            {"type": "result", "result": 'NALU_STATUS: {"episode":"E01","state":"FINAL_CUT_READY"}'}) + "\n")
        _write(self.runtime / "claude_code" / "E01" / "session.json", json.dumps({"engine": "codex", "log": str(log)}))
        self.cut = _write(self.runtime / "deliverables" / "E01" / "E01_final_9x16.mp4", "video-bytes")
        self.cp = SimpleNamespace(roots=lambda: (self.engine, self.runtime), alive=lambda pid: False,
                                  parse_log=cpm.parse_log, release_hold=lambda ep: "")
        self.uploads = []

    def tearDown(self):
        self._tmp.cleanup()

    def up(self, cp, path, name):
        self.uploads.append(name)
        return {"url": f"https://files.test/{name}", "expires_at": "2099-01-01T00:00:00Z"}

    def test_uploads_once_then_again_only_when_changed_or_expired(self):
        out = rj.deliver_tick(self.cp, uploader=self.up)
        self.assertEqual(out["episode"], "E01")
        row = rj.load_job(self.runtime)["deliveries"]["E01"]
        self.assertEqual((row["sha256"], row["held"]), (sha(b"video-bytes"), False))
        self.assertTrue(row["url"].startswith("https://files.test/job_abcdefabcdef_E01_"))
        self.assertIsNone(rj.deliver_tick(self.cp, uploader=self.up))
        self.cut.write_text("redo")  # a re-made episode: new bytes, new upload
        self.assertEqual(rj.deliver_tick(self.cp, uploader=self.up)["episode"], "E01")
        self.assertEqual(len(self.uploads), 2)
        job = rj.load_job(self.runtime)
        job["deliveries"]["E01"]["expires_at"] = "2000-01-01T00:00:00Z"
        rj.write_json(rj.job_path(self.runtime), job)
        self.assertEqual(rj.deliver_tick(self.cp, uploader=self.up)["episode"], "E01")   # expired, not received
        job = rj.load_job(self.runtime)
        job["deliveries"]["E01"]["expires_at"] = "2000-01-01T00:00:00Z"
        job["received"] = ["E01"]
        rj.write_json(rj.job_path(self.runtime), job)
        self.assertIsNone(rj.deliver_tick(self.cp, uploader=self.up))                     # received: done

    def test_measured_fields_written_while_held_survive_the_first_upload(self):
        """MEASURED_FIELDS_SURVIVE_UPLOAD_V1: lead_face_score written into deliveries.E01 under hold_delivery is kept."""
        job = rj.load_job(self.runtime)
        job["hold_delivery"] = ["E01"]
        job["deliveries"] = {"E01": {"lead_face_score": 0.41, "lead_face_score_detail": {"frames": 90}}}
        rj.write_json(rj.job_path(self.runtime), job)
        self.assertIsNone(rj.deliver_tick(self.cp, uploader=self.up))
        job = rj.load_job(self.runtime)
        job["hold_delivery"] = []
        rj.write_json(rj.job_path(self.runtime), job)
        self.assertEqual(rj.deliver_tick(self.cp, uploader=self.up)["episode"], "E01")
        row = rj.load_job(self.runtime)["deliveries"]["E01"]
        self.assertEqual((row["lead_face_score"], row["lead_face_score_detail"], row["sha256"]),
                         (0.41, {"frames": 90}, sha(b"video-bytes")))
        self.assertTrue(row["url"])

    def test_finished_job_redelivers_only_its_open_remake_with_extras(self):
        """REDELIVERY_SCOPE_V1: a STOPPED job uploads nothing; an OPEN redelivery uploads that episode once as the new
        version with its extras, then closes (job_da7519b5 E01 v2, 2026-12-25)."""
        job = rj.load_job(self.runtime)
        job.update(status="STOPPED", received=["E01"],
                   deliveries={"E01": {"sha256": "old", "url": "https://files.test/old", "attempt": 1}})
        rj.write_json(rj.job_path(self.runtime), job)
        self.assertEqual(rj.active(self.runtime), {})
        self.assertIsNone(rj.deliver_tick(self.cp, uploader=self.up))
        job["redelivery"] = {"episode": "E01", "version": 2, "status": "OPEN", "extras": {"lead_face_score": 0.5}}
        job["hold_delivery"] = ["E01"]
        rj.write_json(rj.job_path(self.runtime), job)
        self.assertTrue(rj.active(self.runtime))
        self.assertIsNone(rj.deliver_tick(self.cp, uploader=self.up))   # held until the maintainer releases it
        job["hold_delivery"] = []
        rj.write_json(rj.job_path(self.runtime), job)
        self.assertEqual(rj.deliver_tick(self.cp, uploader=self.up)["episode"], "E01")
        job = rj.load_job(self.runtime)
        row = job["deliveries"]["E01"]
        self.assertEqual((row["version"], row["lead_face_score"], row["attempt"], row["sha256"]),
                         (2, 0.5, 2, sha(b"video-bytes")))
        self.assertEqual(job["redelivery"]["status"], "DELIVERED")
        self.assertEqual(rj.active(self.runtime), {})
        self.assertIsNone(rj.deliver_tick(self.cp, uploader=self.up))
        self.assertEqual(len(self.uploads), 1)
        self.assertEqual(rj.report(self.runtime)["redelivery"]["status"], "DELIVERED")

    def test_a_stopped_job_never_opens_a_next_episode_or_publishes(self):
        job = rj.load_job(self.runtime)
        job.update(status="STOPPED", episodes=1, released_through=1,
                   redelivery={"episode": "E01", "status": "DELIVERED"})
        rj.write_json(rj.job_path(self.runtime), job)
        self.assertEqual(rj.next_episode_gate(self.runtime, "E01"), "ROAN_JOB_STOPPED")
        with mock.patch.dict(os.environ, {"NALU_ENGINE_ROOT": str(self.engine), "NALU_RUNTIME_ROOT": str(self.runtime)}):
            self.assertIsNone(cpm.publish_next())
        rj.job_path(self.runtime).unlink()
        self.assertEqual(rj.next_episode_gate(self.runtime, "E01"), "")

    def test_hold_delivery_keeps_a_finished_cut_on_the_box(self):
        job = rj.load_job(self.runtime)
        job["hold_delivery"] = ["E01"]
        rj.write_json(rj.job_path(self.runtime), job)
        self.assertIsNone(rj.deliver_tick(self.cp, uploader=self.up))
        self.assertEqual((self.uploads, rj.load_job(self.runtime)["deliveries"]), ([], {}))
        job["hold_delivery"] = []
        rj.write_json(rj.job_path(self.runtime), job)
        self.assertEqual(rj.deliver_tick(self.cp, uploader=self.up)["episode"], "E01")

    def test_held_episode_delivers_its_assembly_cut_flagged(self):
        self.cut.unlink()
        work = self.engine / "workflow" / "nalu"
        _write(work / "E01" / "assembly" / "E01_final_candidate_9x16.mp4", "held")
        self.cp.release_hold = lambda ep: "RELEASE_HELD:BURN_UNRESOLVED"
        with mock.patch.dict(os.environ, {"NALU_WORK_ROOT": str(work)}):
            out = rj.deliver_tick(self.cp, uploader=self.up)
        self.assertTrue(out["held"])

    def test_no_job_no_delivery_and_x2c_off_with_job(self):
        self.assertIsNotNone(rj.active(self.runtime))
        with mock.patch.dict(os.environ, {"NALU_ENGINE_ROOT": str(self.engine), "NALU_RUNTIME_ROOT": str(self.runtime)}):
            self.assertIsNone(cpm.publish_next())
        rj.job_path(self.runtime).unlink()
        self.assertIsNone(rj.deliver_tick(self.cp, uploader=self.up))

    def test_wrong_title_is_redrawn_before_redelivery(self):
        """SD-BUG-1: an en job whose cards drew the Chinese title gets them redrawn and the new sha uploaded."""
        job = rj.load_job(self.runtime)
        job.update(language="en", title="守夜人老高")
        rj.write_json(rj.job_path(self.runtime), job)
        _write(self.runtime / "sources" / rj.slug("守夜人老高") / "delivered" / "script.txt",
               "THE NIGHT GUARD\n\n中文剧名：《守夜人老高》\nEpisode 1\n")
        _write(self.runtime / "briefs" / "E01_PRODUCTION_BRIEF.json", json.dumps({"title": "守夜人老高"}))
        self.assertEqual(rj.deliver_tick(self.cp, uploader=self.up, repairer=False)["episode"], "E01")
        calls = []

        def fixer(cp, job, ep, cut, why):
            calls.append((ep, why, job["display_title"]))
            cut.write_text("repaired")
            rj.write_json(rj._assembly(self.engine, ep) / rj.REPAIR_FILE.format(ep=ep),
                          {"status": "APPLIED", "display_title": job["display_title"]})
            return {"status": "APPLIED"}
        with mock.patch.dict(os.environ, {"NALU_WORK_ROOT": str(self.engine / "workflow" / "nalu")}):
            self.assertEqual(rj.deliver_tick(self.cp, uploader=self.up, title_fixer=fixer)["episode"], "E01")
            self.assertIsNone(rj.deliver_tick(self.cp, uploader=self.up, title_fixer=fixer))  # repaired once
        self.assertEqual(calls, [("E01", "BRIEF_TITLE:守夜人老高", "The Night Guard")])
        self.assertEqual(rj.load_job(self.runtime)["deliveries"]["E01"]["sha256"], sha(b"repaired"))
        self.assertEqual(len(self.uploads), 2)

    def test_failed_redraw_is_retried_up_to_three_attempts(self):
        _write(self.runtime / "briefs" / "E01_PRODUCTION_BRIEF.json", json.dumps({"title": "守夜人老高"}))
        job = {**rj.load_job(self.runtime), "language": "en", "title": "守夜人老高", "display_title": "The Night Guard"}
        rec = rj._assembly(self.engine, "E01") / rj.REPAIR_FILE.format(ep="E01")
        with mock.patch.dict(os.environ, {"NALU_WORK_ROOT": str(self.engine / "workflow" / "nalu")}):
            rj.write_json(rec, {"status": "FAILED", "display_title": "The Night Guard"})  # pre-attempts record = 1
            self.assertTrue(rj.title_repair_needed(self.engine, self.runtime, job, "E01"))
            rj.write_json(rec, {"status": "FAILED", "display_title": "The Night Guard", "attempts": 3})
            self.assertEqual(rj.title_repair_needed(self.engine, self.runtime, job, "E01"), "")

    def test_right_title_is_not_redrawn(self):
        _write(self.runtime / "briefs" / "E01_PRODUCTION_BRIEF.json", json.dumps({"title": "The Last Ferry"}))
        job = rj.load_job(self.runtime)
        job.update(language="zh", title="The Last Ferry", display_title="The Last Ferry")
        self.assertEqual(rj.title_repair_needed(self.engine, self.runtime, job, "E01"), "")
        _write(self.engine / "workflow" / "nalu" / "E01" / "assembly" / "E01_endcard_3s_9x16.json",
               json.dumps({"title": "The Last Ferry"}))
        with mock.patch.dict(os.environ, {"NALU_WORK_ROOT": str(self.engine / "workflow" / "nalu")}):
            self.assertEqual(rj.title_repair_needed(self.engine, self.runtime, job, "E01"), "")
            job["display_title"] = "Another"
            self.assertTrue(rj.title_repair_needed(self.engine, self.runtime, job, "E01").startswith("CARD_TITLE"))

    def test_release_gate_and_commands(self):
        self.assertEqual(rj.next_episode_gate(self.runtime, "E01"), "ROAN_WAITING_RELEASE:E02")
        ok, out = rj.release(self.cp, {"job_id": "job_abcdefabcdef", "released_through": 2, "received": ["E01"]})
        self.assertTrue(ok, out)
        self.assertEqual(rj.next_episode_gate(self.runtime, "E01"), "")
        self.assertEqual(rj.next_episode_gate(self.runtime, "E02"), "ROAN_JOB_ALL_EPISODES_PRODUCED")
        self.assertEqual(rj.report(self.runtime)["received"], ["E01"])
        self.assertFalse(rj.release(self.cp, {"job_id": "job_nopenopenope", "released_through": 2})[0])
        with mock.patch.object(er, "stop_episode", return_value={"stopped": []}), \
                mock.patch.object(er, "current_episode", return_value="E02"):
            ok, out = fleet_sync.run_command(SimpleNamespace(roots=self.cp.roots, current_episode=lambda: "E02"),
                                             {"type": "roan_job_stop", "payload": {"job_id": "job_abcdefabcdef"}})[:2]
        self.assertTrue(ok, out)
        self.assertEqual(rj.load_job(self.runtime)["status"], "STOPPED")
        self.assertTrue((self.runtime / "series" / "PAUSED").is_file())
        # a stopped job keeps its runtime a ROAN runtime: no next episode (0216, 2026-12-25: an "E02" of a 1-episode order)
        self.assertEqual(rj.next_episode_gate(self.runtime, "E01"), "ROAN_JOB_STOPPED")


    def test_tick_goes_on_from_a_received_episode_whose_codex_turn_stopped(self):
        """Everyday finds E02: finished by hand and delivered, its last turn still says BLOCKED."""
        _write(self.runtime / "series" / "CURRENT_EPISODE", "E01\n")
        log = self.runtime / "claude_code" / "E01" / "log.jsonl"
        _write(log, json.dumps({"type": "result", "result": 'NALU_STATUS: {"episode":"E01","state":"BLOCKED"}'}) + "\n")
        _write(self.runtime / "claude_code" / "E01" / "session.json",
               json.dumps({"engine": "codex", "log": str(log), "codex_thread_id": "t"}))
        job = rj.load_job(self.runtime)
        job["released_through"] = 2
        rj.write_json(rj.job_path(self.runtime), job)
        env = {"NALU_ENGINE_ROOT": str(self.engine), "NALU_RUNTIME_ROOT": str(self.runtime)}
        with mock.patch.dict(os.environ, env), mock.patch.object(rj, "deliver_tick", return_value=None), \
                mock.patch.object(cpm, "engine_modification", return_value=None), \
                mock.patch.object(cpm, "blocked_recheck", return_value=None), \
                mock.patch.object(cpm, "resume", return_value={"status": "STARTED"}) as resume, \
                mock.patch.object(cpm, "start_next_episode",
                                  return_value={"status": "STARTED", "episode": "E02"}) as nxt:
            cpm.tick(system=True)
            nxt.assert_not_called()  # not received yet: BLOCKED stays BLOCKED
            job["received"] = ["E01"]
            rj.write_json(rj.job_path(self.runtime), job)
            out = cpm.tick(system=True)
        nxt.assert_called_once_with("E01")
        resume.assert_not_called()
        self.assertEqual((out["reason"], out["state_from_codex"]), ("NEXT_EPISODE_STARTED", "BLOCKED"))


class PausedRestartTest(unittest.TestCase):
    def test_finish_on_a_paused_line_archives_but_does_not_start(self):
        with tempfile.TemporaryDirectory() as d:
            rt = Path(d) / "rt"
            _write(rt / "series" / "PAUSED", "p")
            er.save_restart(rt, {"episode": "E19", "pin": "a" * 40, "phase": "ARCHIVED", "archive": "/x"})
            with mock.patch.object(er, "start_fresh") as start:
                out = er.finish(Path(d), rt, "E19", "a" * 40)
            start.assert_not_called()
            self.assertEqual(out["phase"], "ARCHIVED_PAUSED")
            self.assertEqual(er.pending_restart(rt, "E19")["pin"], "a" * 40)
            (rt / "series" / "PAUSED").unlink()
            with mock.patch.object(er, "start_fresh", return_value={"status": "STARTED"}), \
                    mock.patch.object(er, "engine_sha", return_value="a" * 40):
                self.assertEqual(er.finish(Path(d), rt, "E19", "a" * 40)["phase"], "STARTED")
            self.assertIsNone(er.pending_restart(rt, "E19"))

    def test_tick_starts_a_paused_restart_only_when_the_episode_was_emptied(self):
        with tempfile.TemporaryDirectory() as d:
            rt, eng = Path(d) / "rt", Path(d) / "eng"
            _write(rt / "series" / "CURRENT_EPISODE", "E19\n")
            er.save_restart(rt, {"episode": "E19", "pin": "b" * 40, "phase": "ARCHIVED", "archive": "/x"})
            env = {"NALU_ENGINE_ROOT": str(eng), "NALU_RUNTIME_ROOT": str(rt)}
            with mock.patch.dict(os.environ, env), mock.patch.object(er, "finish", return_value={"phase": "STARTED"}) as fin:
                self.assertEqual(cpm.finish_paused_restart()["phase"], "STARTED")
                _write(rt / "claude_code" / "E19" / "session.json", "{}")
                self.assertIsNone(cpm.finish_paused_restart())
            self.assertEqual(fin.call_count, 1)


if __name__ == "__main__":
    unittest.main()
