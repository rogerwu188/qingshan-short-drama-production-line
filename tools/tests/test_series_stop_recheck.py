"""SERIES_STOP_RECHECK_V1 (焚骨宴 box .11, 2026-12-10): the tick checked SERIES_DONE before the between-episode
engine update; SERIES_DONE / PAUSED written while the update ran did not stop E09 from opening at 17:19Z.  The stop
markers are read again right before the new Codex session starts."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[2]
_SCRIPTS = _ROOT / "skills" / "nalu-claude-code" / "scripts"
for _p in (_SCRIPTS, _ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import codex_production as cp  # noqa: E402


class StopMarkerRecheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.runtime = Path(self.tmp.name)
        (self.runtime / "series").mkdir()
        (self.runtime / "briefs").mkdir()
        (self.runtime / "briefs" / "E08_DISPATCH.md").write_text("派单\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, marker_during_update: str | None):
        fleet = mock.MagicMock()

        def update(*_a, **_k):
            if marker_during_update:
                (self.runtime / "series" / marker_during_update).write_text("", encoding="utf-8")
            return True, {"before": "a", "after": "b"}, None
        fleet.scripted_update.side_effect = update
        started = mock.MagicMock(return_value={"status": "STARTED"})
        with mock.patch.object(cp, "roots", return_value=(_ROOT, self.runtime)), \
                mock.patch.object(cp, "run_dir", return_value=self.runtime / "nope"), \
                mock.patch.object(cp, "note"), mock.patch.object(cp, "start", started), \
                mock.patch.object(cp, "next_episode_brief_template", return_value="{nxt}"), \
                mock.patch.dict(sys.modules, {"fleet_sync": fleet}):
            out = cp.start_next_episode("E08")
        return out, started

    def test_series_done_written_during_the_update_stops_the_next_episode(self):
        for marker in ("SERIES_DONE", "PAUSED"):
            for name in ("SERIES_DONE", "PAUSED"):
                (self.runtime / "series" / name).unlink(missing_ok=True)
            out, started = self._run(marker)
            self.assertEqual((out["status"], out["reason"]), ("NOT_STARTED", marker))
            started.assert_not_called()

    def test_a_marker_present_up_front_skips_the_update_too(self):
        (self.runtime / "series" / "SERIES_DONE").write_text("", encoding="utf-8")
        out, started = self._run(None)
        self.assertEqual(out["reason"], "SERIES_DONE")
        started.assert_not_called()

    def test_without_a_marker_the_next_episode_starts(self):
        out, started = self._run(None)
        self.assertEqual(out["status"], "STARTED")
        started.assert_called_once()


if __name__ == "__main__":
    unittest.main()
