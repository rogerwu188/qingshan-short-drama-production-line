"""焚骨宴 E05 / E06 (box .11, 2026-12-07): S3 paid to redraw recurring and off-screen characters every episode.

* E06 drew 晚翠 / 秋雁 / 春桃 (no shot in E06) and re-drew 主母 / 春杏 (locked since earlier episodes); E05 re-drew ten
  locked cards, seven of them for characters with no shot.  The cross-character distinctness pass kept its
  "once per card" rule in the episode's own policy file, so every episode started over, and it picked the character
  with the LEAST screen time -- an absent one -- to redraw.
* Now: an absent character gets no S3 work (no card, no views, no sheet), the distinctness pass never redraws an
  absent character's card, a card redrawn in an earlier episode is never redrawn again, an off-screen character's
  review REJECT never demotes its LOCKED series card, and every character that does get new cards says why.
Offline."""
from __future__ import annotations

import hashlib
import importlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lines/nalu/runtime/tools"))

import bootstrap_identity_cards as boot  # noqa: E402
import character_distinctness as cd  # noqa: E402
import character_reference_sheet as sheet  # noqa: E402
import nalu_pipeline as pipeline  # noqa: E402

SCHEMA = "ai_drama.production_asset_library.v1"


def contract(*present: str, entities: tuple[str, ...] = ()) -> dict:
    ids = sorted(set(present) | set(entities))
    return {"character_entities": [{"character_id": cid, "canonical_name": cid.split("-")[-1]} for cid in ids],
            "shots": [{"shot_id": "S1", "prompt_spec": {"cast": [{"character_id": cid} for cid in present]}}]}


def _write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data) if not isinstance(data, str) else data, encoding="utf-8")
    return path


class BootstrapAbsentTests(unittest.TestCase):
    SUBJECTS = [{"subject_id": cid, "kind": "CHARACTER"} for cid in ("CHAR-ASHI", "CHAR-WANCUI", "CHAR-QIUYAN")] \
        + [{"subject_id": "PROP-LEDGER", "kind": "PROP"}]

    def test_absent_characters_are_skipped_props_never(self):
        doc = contract("CHAR-ASHI", entities=("CHAR-WANCUI", "CHAR-QIUYAN"))
        self.assertEqual(boot.absent_character_subjects(self.SUBJECTS, doc), {"CHAR-WANCUI", "CHAR-QIUYAN"})
        # an unreadable contract fails closed: everyone is planned
        self.assertEqual(boot.absent_character_subjects(self.SUBJECTS, {"shots": []}), set())

    def test_every_new_card_says_why(self):
        reqs = {"assets": {"characters": [
            {"asset_id": "CHAR-LIU", "first_use_episode": 6},
            {"asset_id": "CHAR-WANCUI", "first_use_episode": 4},
            {"asset_id": "CHAR-ZHUMU", "first_use_episode": 2,
             "reuse": {"status": "REUSED_FROM_PRIOR_LIBRARY"}}]}}
        with tempfile.TemporaryDirectory() as tmp:
            prompts = Path(tmp) / "prompts"
            prompts.mkdir()
            planned = [{"subject_id": c, "kind": "CHARACTER"} for c in ("CHAR-LIU", "CHAR-WANCUI", "CHAR-ZHUMU")]
            out = boot.card_generation_reasons(planned, reqs, prompts, "E06")
            self.assertEqual(out, {"CHAR-LIU": "NEW_CHARACTER", "CHAR-WANCUI": "RECURRING_NOT_LOCKED_IN_SERIES",
                                   "CHAR-ZHUMU": "LOCKED_ARTIFACTS_NOT_VERIFIED"})
            _write(prompts.parent / cd.POLICY_NAME, {"regenerations": {"CHAR-LIU": {"block": "x"}}})
            self.assertEqual(boot.card_generation_reasons(planned[:1], reqs, prompts, "E06"),
                             {"CHAR-LIU": "DISTINCTNESS_REGENERATION"})

    def test_reference_sheet_of_an_absent_character_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(sheet, "active", return_value=True):
            rows, deferred, skipped = sheet.plan_rows(
                contract("CHAR-ASHI", entities=("CHAR-WANCUI",)), {"assets": {"characters": {}}}, episode="E06",
                prompt_dir=Path(tmp) / "prompts", plates_dir=Path(tmp) / "plates", new_subject_ids=set(),
                render_style="live_action", skip_subject_ids={"CHAR-WANCUI"})
        self.assertIn({"id": sheet.sheet_id("CHAR-WANCUI", None), "subject_id": "CHAR-WANCUI",
                       "view": sheet.SHEET_VIEW, "reason": "ABSENT_FROM_EPISODE"}, skipped)
        self.assertFalse([r for r in rows + deferred if r.get("subject_id") == "CHAR-WANCUI"])


class DistinctnessSeriesOnceTests(unittest.TestCase):
    """The pipeline hook with three LOCKED series cards that look alike."""

    def _ctx(self, tmp: Path, contract_doc: dict, earlier: dict | None = None):
        rt = tmp / "preproduction"
        pre = rt / "E06"
        identity = tmp / "identity"
        plates = identity / "plates"
        plates.mkdir(parents=True)
        cids = ("CHAR-ASHI", "CHAR-ZHUMU", "CHAR-WANCUI")
        _write(pre / "asset_requirements.json", {"assets": {"characters": [
            {"asset_id": cid, "specification": {"canonical_name": cid, "sex": "女", "apparent_age_range": "30-40"}}
            for cid in cids]}})
        (pre / "prompts").mkdir(parents=True)
        for cid in cids:  # the authored card prompt of an earlier episode (needed to re-design a locked card)
            _write(rt / "E02" / "prompts" / f"E02-{cid}.txt", "card")
        if earlier:
            _write(rt / "E05" / cd.POLICY_NAME, {"regenerations": earlier})
        library = {"assets": {"characters": {}}}
        for cid in cids:
            plate = _write(tmp / "series" / f"{cid}.png", cid)
            library["assets"]["characters"][cid] = {
                "status": "LOCKED", "qa": {"status": "PASS"},
                "artifacts": [{"path": str(plate), "canonical_identity_reference": True}]}
        lib_path = _write(tmp / "asset_library.json", library)
        c_path = _write(tmp / "contract.json", contract_doc)
        p = SimpleNamespace(identity=identity, identity_harvest_dir=plates, asset_requirements=pre /
                            "asset_requirements.json", prompt_dir=pre / "prompts", rt_pre=pre, contract=c_path,
                            scope={"asset_library": str(lib_path)})
        ctx = SimpleNamespace(p=p, episode="E06", paid_enabled=True, render_style="live_action", say=lambda *_: None)
        return ctx, library

    def _run(self, ctx, library):
        vec = {"CHAR-ASHI": [1.0, 0.0], "CHAR-ZHUMU": [0.8, 0.6], "CHAR-WANCUI": [0.75, 0.66]}
        embed = (lambda path: [vec[Path(path).stem]], cd._cos)
        with mock.patch.object(pipeline, "kb_events", return_value={}), \
                mock.patch.object(pipeline, "s3_s6_started", return_value=False), \
                mock.patch.object(pipeline, "s3_premodern_period", return_value=False), \
                mock.patch.object(pipeline, "s3_screen_time", return_value={"CHAR-ASHI": 60.0, "CHAR-ZHUMU": 9.0}), \
                mock.patch.object(pipeline, "ctx_render_style", return_value="live_action"):
            return pipeline.s3_character_distinctness(ctx, SimpleNamespace(receipts=[]), [], library=library,
                                                     embedder=embed)

    def test_absent_character_is_never_redrawn(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, library = self._ctx(Path(tmp), contract("CHAR-ASHI", "CHAR-ZHUMU", entities=("CHAR-WANCUI",)))
            report = self._run(ctx, library)
        self.assertNotIn("CHAR-WANCUI", [r["subject_id"] for r in report.get("regenerate") or []], report)
        self.assertIn("CHAR-WANCUI", report["absent_never_regenerated"])

    def test_card_redrawn_in_an_earlier_episode_is_not_redrawn_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, library = self._ctx(Path(tmp), contract("CHAR-ASHI", "CHAR-ZHUMU", "CHAR-WANCUI"),
                                     earlier={"CHAR-ZHUMU": {"pairs": ["CHAR-ASHI|CHAR-ZHUMU"], "block": "b"},
                                              "CHAR-WANCUI": {"pairs": ["CHAR-ASHI|CHAR-WANCUI"], "block": "b"}})
            report = self._run(ctx, library)
            self.assertEqual(report.get("regenerate"), [], report)
            self.assertEqual(report["regenerated_in_earlier_episodes"], ["CHAR-WANCUI", "CHAR-ZHUMU"])
            self.assertFalse(pipeline.s3_locked_card_redesignable(ctx, "CHAR-ZHUMU", library))
            # nothing was unlocked in the series library
            lib = json.loads(Path(ctx.p.scope["asset_library"]).read_text())
            self.assertEqual({r["status"] for r in lib["assets"]["characters"].values()}, {"LOCKED"})

    def test_regenerating_rounds_survive_the_history_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, library = self._ctx(Path(tmp), contract("CHAR-ASHI", "CHAR-ZHUMU", "CHAR-WANCUI"))
            out = ctx.p.identity / f"{ctx.episode}_{cd.REPORT_SUFFIX}"
            old = [{"evaluated_at": "t0", "status": "REGENERATE", "regenerate": [{"subject_id": "CHAR-X"}]}] \
                + [{"evaluated_at": f"t{i}", "status": "ADVISORY", "regenerate": []} for i in range(1, 12)]
            _write(out, {"history": old})
            report = self._run(ctx, library)
        self.assertEqual(report["history"][0]["evaluated_at"], "t0")
        self.assertEqual(len(report["history"]), 9)


class AbsentRejectKeepsSeriesLockTests(unittest.TestCase):
    def test_offscreen_reject_does_not_unlock_the_series_card(self):
        lock = importlib.import_module("identity_qa_lock")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            plates = {cid: _write(base / f"E06_{cid}.png", cid) for cid in ("CHAR-A", "CHAR-C")}

            def item(cid, verdict):
                path = plates[cid]
                return {"item_id": cid, "verdict": verdict, "answers": {}, "defects": [],
                        "request_item": {"category": "characters", "media": [
                            {"role": "IDENTITY_PLATE", "path": str(path),
                             "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}]}}

            reviews = base / "reviews"
            review = {"kind": "identity", "validation": {"status": "PASS"}, "questionnaire": {},
                      "reviewed_at": "20261207T013621Z", "items": [item("CHAR-A", "PASS"), item("CHAR-C", "REJECT")]}
            review_path = _write(reviews / "E06-identity-20261207T013621Z_submitted.json", review)
            locked_c = {"status": "LOCKED", "qa": {"status": "PASS"}, "artifacts": [{"sha256": "old"}]}
            ep_lib = _write(base / "episode_library.json", {"schema": SCHEMA, "project_id": "SER", "assets": {
                "characters": {"CHAR-A": {"status": "REQUIRED_UNCREATED"}, "CHAR-C": {"status": "NEEDS_REVALIDATION"}}}})
            series = _write(base / "series_library.json", {"schema": SCHEMA, "project_id": "SER", "assets": {
                "characters": {"CHAR-A": {"status": "REQUIRED_UNCREATED"}, "CHAR-C": dict(locked_c)}}})
            reqs = _write(base / "asset_requirements.json",
                          {"assets": {"characters": [{"asset_id": "CHAR-A"}, {"asset_id": "CHAR-C"}]}})
            p = SimpleNamespace(identity_library=ep_lib, asset_library=series, series_id="SER",
                                asset_requirements=reqs, character_registry=base / "reg.json",
                                identity_qa=base / "qa.json", identity=base, character_sources=base,
                                plates=base, scope_id="SER")
            measured = {"method": "INSIGHTFACE_COSINE_V1", "decision": "PASS", "failures": []}
            with mock.patch.object(lock, "QaPaths", return_value=p), \
                    mock.patch.object(lock, "Expectations",
                                      return_value=SimpleNamespace(contract=contract("CHAR-A", entities=("CHAR-C",)))), \
                    mock.patch.object(lock, "build_registry", return_value={"status": "WRITTEN"}), \
                    mock.patch.object(lock, "distinctness_summary", return_value={}), \
                    mock.patch.object(lock, "measure_plate_identity", return_value=measured), \
                    mock.patch.object(lock, "_studio_link", return_value={}), \
                    mock.patch.object(lock, "_identity_acceptance_orders", return_value=([], "")), \
                    mock.patch.object(lock, "carried_review_items", return_value=[]), \
                    mock.patch.object(lock._render_style, "resolve_runtime", return_value="live_action"):
                record = lock.materialise("E06", review, review_path, rights_basis="R")
            series_c = json.loads(series.read_text())["assets"]["characters"]["CHAR-C"]
            episode_c = json.loads(ep_lib.read_text())["assets"]["characters"]["CHAR-C"]
        self.assertEqual(record["absent_not_locked"], ["CHAR-C"])
        self.assertEqual(series_c["status"], "LOCKED")
        self.assertEqual(series_c["provenance"][-1]["event"], "IDENTITY_QA_ABSENT_CHARACTER_KEPT_LOCKED")
        self.assertEqual(episode_c["status"], "QA_FAILED_NOT_LOCKED")  # the episode's own row stays honest


if __name__ == "__main__":
    unittest.main()
