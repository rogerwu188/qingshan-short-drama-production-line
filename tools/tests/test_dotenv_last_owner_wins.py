"""The engine .env of a re-used ROAN box holds one NALU_LINE_OWNER_ID per order: the last one is in force (0430 E01)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "skills" / "nalu-claude-code" / "scripts"))

import codex_production as cp  # noqa: E402


class LastOwner(unittest.TestCase):
    def test_last_assignment_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text("NALU_LINE_OWNER_ID=roan:first\nX=1\nexport NALU_LINE_OWNER_ID='roan:now'\n")
            with mock.patch.object(cp, "roots", return_value=(root, root)), \
                    mock.patch.dict("os.environ", {"NALU_LINE_OWNER_ID": ""}):
                self.assertEqual(cp.line_owner_id(), "roan:now")
                self.assertEqual(cp._dotenv("NOT_THERE"), "")


if __name__ == "__main__":
    unittest.main()
