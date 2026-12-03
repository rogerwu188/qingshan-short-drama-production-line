"""0899 E26: a keyframe whose listener is visible must not call the listener off-screen."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT, ROOT / "tools", ROOT / "lines/nalu/runtime/tools"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from tools import camera_grammar_policy as cgp  # noqa: E402
import build_keyframe_manifest as bkm  # noqa: E402


class KeyframeListenerInFrameTest(unittest.TestCase):
    role = {"dialogue_speaker_id": "A", "dialogue_listener_id": "B", "dialogue_speaker": "阿七",
            "dialogue_listener": "阿禾"}
    spec = {"dialogue": "阿七：别动。"}

    def test_visible_listener_is_not_offscreen(self):
        line = bkm.keyframe_eyeline({}, self.role, self.spec, ["A", "B"], {"character_entities": []})
        self.assertNotIn("画外", line)
        self.assertIn("同在画内", line)
        self.assertIn("not looking into the lens", line)

    def test_absent_listener_stays_offscreen(self):
        line = bkm.keyframe_eyeline({}, self.role, self.spec, ["A"], {"character_entities": []})
        self.assertIn("看着画外的阿禾", line)

    def test_default_signature_unchanged(self):
        self.assertIn("画外", cgp.keyframe_eyeline_line("阿七", "left", "阿禾"))
        self.assertIn("画外", cgp.keyframe_eyeline_line("阿七", "left", "", listener_in_frame=True))


if __name__ == "__main__":
    unittest.main()
