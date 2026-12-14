"""BGM_STATEMENT_DEFERRED_V1 (焚骨宴 E12 S7, 2026-12-14): a network failure of the read-only Giggle credit-statement
query no longer blocks S7; a books mismatch or an auth error still does."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "lines/nalu/runtime/tools"), str(ROOT / "tools"), str(ROOT)]

import nalu_pipeline as pipe  # noqa: E402


def test_network_timeout_is_deferred():
    step = {"exit_code": 1, "stderr_tail": "Giggle interface failure; retrying once after 2s\\nNETWORK: The read "
                                          "operation timed out"}
    assert pipe.bgm_statement_network_failure(step)


def test_books_or_auth_failure_still_blocks():
    assert not pipe.bgm_statement_network_failure({"stderr_tail": "FAIL_STATEMENT_PAGE_TOO_SHORT"})
    assert not pipe.bgm_statement_network_failure({"stderr_tail": "HTTP 401 Unauthorized; timed out later"})
    assert not pipe.bgm_statement_network_failure({"stderr_tail": "", "stdout_tail": ""})
