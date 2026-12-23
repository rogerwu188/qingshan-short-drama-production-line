"""ASR_UNITS_EPISODE_LANGUAGE_V1 (device 10.1.101.23 E01 CODE_BLOCKER 2026-12-23): review_fill/asr_units.py
transcribes in the episode's dialogue language, not always zh, and a stale zh transcript is not reused."""
from __future__ import annotations

import importlib.util
import json
import sys
import types
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "lines" / "nalu" / "runtime" / "tools" / "review_fill" / "asr_units.py"


def _load():
    spec = importlib.util.spec_from_file_location("asr_units_under_test", SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Seg:
    def __init__(self, text):
        self.start, self.end, self.text = 0.0, 1.0, text


class AsrUnitsLanguageTest(unittest.TestCase):
    def setUp(self):
        self.mod = _load()
        self.tmp = TemporaryDirectory()
        self.rt = Path(self.tmp.name) / "runtime"
        (self.rt / "briefs").mkdir(parents=True)
        (self.rt / "briefs" / "E01_PRODUCTION_BRIEF.json").write_text(json.dumps({"dialogue_language": "en"}))

    def tearDown(self):
        self.tmp.cleanup()

    def test_order_flag_brief_project_default(self):
        r = self.mod.resolve_language
        self.assertEqual(r("es", "/w/E01/videos", runtime=str(self.rt)), "es")
        self.assertEqual(r("", "/w/workflow/nalu/E01/qa/videos", runtime=str(self.rt)), "en")
        self.assertEqual(r("", "/w/videos", episode="E01", runtime=str(self.rt)), "en")
        self.assertEqual(r("", "/w/E02/videos", runtime=str(self.rt)), "zh")
        (self.rt / "qingshan.json").write_text(json.dumps({"project": {"language": "ko"}}))
        self.assertEqual(r("", "/w/E02/videos", runtime=str(self.rt)), "ko")
        self.assertEqual(r("", "/w/E01/videos", runtime=""), "zh")

    def test_transcribes_in_brief_language_and_drops_stale_zh(self):
        calls = []

        class FakeModel:
            def __init__(self, *a, **k):
                pass

            def transcribe(self, v, language=None, vad_filter=None):
                calls.append(language)
                return [_Seg("Hello there")], None

        fake = types.ModuleType("faster_whisper")
        fake.WhisperModel = FakeModel
        vids = Path(self.tmp.name) / "E01" / "videos"
        vids.mkdir(parents=True)
        (vids / "VU-002.mp4").write_bytes(b"x")
        out = Path(self.tmp.name) / "asr.json"
        out.write_text(json.dumps({"VU-002": [{"start": 0, "end": 1, "text": "哈喽"}]}))  # pre-fix zh transcript
        old = sys.modules.get("faster_whisper")
        sys.modules["faster_whisper"] = fake
        import os
        prev = os.environ.get("NALU_RUNTIME_ROOT")
        os.environ["NALU_RUNTIME_ROOT"] = str(self.rt)
        try:
            self.mod.main(["--videos", str(vids), "--out", str(out)])
            self.mod.main(["--videos", str(vids), "--out", str(out)])  # second run reuses the en transcript
        finally:
            if old is None:
                sys.modules.pop("faster_whisper", None)
            else:
                sys.modules["faster_whisper"] = old
            if prev is None:
                os.environ.pop("NALU_RUNTIME_ROOT", None)
            else:
                os.environ["NALU_RUNTIME_ROOT"] = prev
        self.assertEqual(calls, ["en"])
        self.assertEqual(json.loads(out.read_text())["VU-002"][0]["text"], "Hello there")
        self.assertEqual(Path(str(out) + ".lang").read_text(), "en")


if __name__ == "__main__":
    unittest.main()
