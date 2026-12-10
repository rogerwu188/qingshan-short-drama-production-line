"""PROVIDER_PRICE_PARITY_V1 (焚骨宴 E08, cluster-2 box .11, 2026-12-10).

The S7 final-fix round runs in an unpaid pipeline process (``--paid=False``): no HOPSAPI_API_KEY in its shell.  The
default provider rule then resolved giggle and ``video_task_credits`` priced six H3 480p oily-face redos at the Giggle
768p planning rate (14 cr/s + 6 = 132-216 per unit instead of 11-17).  Every one exceeded the 105 owner allowance and
went to the redo backlog unfunded.  The paid run resolves the key from the fleet key store, so every stage must plan
with the provider -- and price -- the paid run will use, without the key itself entering the unpaid process.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[2]
for _p in (_ROOT / "lines" / "nalu" / "runtime" / "tools", _ROOT / "tools", _ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nalu_pipeline as npl  # noqa: E402

_PROVIDER_ENVS = ("HOPSAPI_API_KEY", "NALU_VIDEO_PROVIDER", "NALU_IMAGE_PROVIDER",
                  "HOPSAPI_H3_CREDITS_PER_SECOND", "HOPSAPI_H3_480P_CREDITS_PER_SECOND")


def _clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in _PROVIDER_ENVS}


class UnpaidRunPricesTheRealProvider(unittest.TestCase):
    def _run(self, fleet_key: str):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, _clean_env(), clear=True), \
                mock.patch.object(npl, "CONFIG_PATH", Path(tmp) / "no_qingshan.json"), \
                mock.patch.object(npl, "_fleet_hopsapi_key", return_value=fleet_key):
            provider = npl.video_provider_for("MiniMax-H3")
            image = npl.image_provider_info()["provider"]
            cost = npl.video_task_credits("MiniMax-H3", 15, 1, "480p")
            leaked = "HOPSAPI_API_KEY" in os.environ
        return provider, image, cost, leaked

    def test_unpaid_final_fix_prices_a_15s_480p_redo_at_the_hopsapi_rate(self):
        provider, image, cost, leaked = self._run("sk-fleet-test")
        self.assertEqual(provider, "hopsapi")
        self.assertEqual(image, "hopsapi")
        # E08 VU-004: 15 s was priced 216 (Giggle 768p 14/s + 6); HopsAPI 480p is ~1.09/s
        self.assertLessEqual(cost, 20, cost)
        self.assertGreater(cost, 0)
        self.assertFalse(leaked, "the fleet key must not be copied into an unpaid process's environment")

    def test_without_any_key_the_giggle_plan_is_kept(self):
        provider, _image, cost, _leaked = self._run("")
        self.assertEqual(provider, "giggle")
        self.assertEqual(cost, 15 * 14 + 6)

    def test_an_explicit_provider_still_wins(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {**_clean_env(), "NALU_VIDEO_PROVIDER": "giggle"}, clear=True), \
                mock.patch.object(npl, "CONFIG_PATH", Path(tmp) / "no_qingshan.json"), \
                mock.patch.object(npl, "_fleet_hopsapi_key", return_value="sk-fleet-test"):
            self.assertEqual(npl.video_provider_for("MiniMax-H3"), "giggle")

    def test_six_e08_oily_redos_fit_the_owner_allowance(self):
        """The E08 backlog: VU-004 15 s, VU-005 12 s, VU-006 10 s, VU-007 9 s, VU-009 12 s, VU-011 11 s."""
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, _clean_env(), clear=True), \
                mock.patch.object(npl, "CONFIG_PATH", Path(tmp) / "no_qingshan.json"), \
                mock.patch.object(npl, "_fleet_hopsapi_key", return_value="sk-fleet-test"):
            costs = [npl.video_task_credits("MiniMax-H3", s, 1, "480p") for s in (15, 12, 10, 9, 12, 11)]
        self.assertLessEqual(max(costs), 20, costs)
        self.assertLessEqual(sum(costs), 105, costs)


if __name__ == "__main__":
    unittest.main()
