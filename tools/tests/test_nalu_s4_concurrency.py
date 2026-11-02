"""S4 voices: every speaking character's reference is generated concurrently.

The S4 loop used to generate, normalize and upload one character at a time, each
waiting for the speech provider to poll its task to completion (2 s interval, up
to 300 s).  N characters therefore cost N sequential waits on independent work.

What must stay true: results are applied in the input order, a failing character
blocks the stage instead of being skipped silently, and each task reserves only
its own 2 credits (the old serial guard charged `2 x remaining`, which assumed
later characters were not yet guarded).
"""

from __future__ import annotations

import json
import copy
import os
import sys
import threading
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[2]
NALU_TOOLS = REPO / "lines" / "nalu" / "runtime" / "tools"
for _path in (str(REPO), str(NALU_TOOLS)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import nalu_pipeline  # noqa: E402  (runtime tools dir added above)
import bootstrap_voice_references  # noqa: E402


class _FakePaths:
    def __init__(self, root: Path):
        self.scope = {"scope_id": "E99"}
        self.voice_upload_dir = root / "uploads"
        self.voice_upload_dir.mkdir(parents=True, exist_ok=True)


class _FakeCtx:
    def __init__(self, root: Path, *, workers: int = 4, behaviour: dict | None = None):
        self.episode = "E99"
        self.max_parallel = workers
        self.say = lambda *_a, **_k: None
        self.planned_commands: list[dict] = []
        self.reserved: list[int] = []
        self.behaviour = behaviour or {}
        self.target_wav: dict[str, Path] = {}

    def paid_step(self, argv, *, name, sid, planned_credits, note=""):
        self.reserved.append(planned_credits)
        entity = name.rsplit("_", 1)[-1]
        action = self.behaviour.get(entity, "pass")
        mp3 = Path(argv[argv.index("--output-dir") + 1]) / argv[argv.index("--file-name") + 1]
        if action == "error":
            raise AssertionError(f"{entity} provider exploded")
        if action == "hard_stop":
            return nalu_pipeline.HARD_STOP, {"name": name, "status": nalu_pipeline.HARD_STOP}
        mp3.parent.mkdir(parents=True, exist_ok=True)
        mp3.write_bytes(b"mp3")
        return nalu_pipeline.PASS, {"name": name, "status": nalu_pipeline.PASS, "exit_code": 0}

    def run(self, argv, *, name, paid=False, **_kwargs):
        argv = [str(item) for item in argv]
        if name.startswith("s4_normalize_"):
            # the real command's last argument is the normalization target wav
            wav = Path(argv[-1])
            wav.parent.mkdir(parents=True, exist_ok=True)
            wav.write_bytes(b"wav")
        elif name.startswith("s4_upload_"):
            out = Path(argv[argv.index("--out") + 1])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps({"asset_id": "asset-1", "duration": 3.0}), encoding="utf-8")
        return {"name": name, "exit_code": 0}


def _task(root: Path, entity: str) -> dict:
    return {
        "entity_id": entity,
        "character": entity,
        "request": {
            "text": "台词",
            "voice_id": "v1",
            "voice_name": "voice",
            "emotion": "calm",
            "speed": "1.0",
            "output_mp3": str(root / "mp3" / f"{entity}.mp3"),
        },
        "post_generation_normalization": {
            "target_wav": str(root / "wav" / f"{entity}.wav"),
            "command": ["ffmpeg", str(root / "mp3" / f"{entity}.mp3"),
                        str(root / "wav" / f"{entity}.wav")],
        },
    }


class S4ConcurrencyTest(unittest.TestCase):
    def setUp(self):
        import tempfile

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.p = _FakePaths(self.root)

    def test_characters_are_generated_concurrently(self):
        barrier = threading.Barrier(3, timeout=4.0)
        ctx = _FakeCtx(self.root, workers=3)
        original = ctx.paid_step

        def synced(*args, **kwargs):
            result = original(*args, **kwargs)
            barrier.wait()  # a serial loop deadlocks here and fails the test
            return result

        ctx.paid_step = synced
        todo = [_task(self.root, entity) for entity in ("CH-A", "CH-B", "CH-C")]
        outcomes = nalu_pipeline.s4_generate_all(ctx, self.p, todo)
        self.assertEqual([row["status"] for row in outcomes], ["PASS"] * 3)

    def test_outcomes_keep_the_todo_order(self):
        ctx = _FakeCtx(self.root, workers=3)
        todo = [_task(self.root, entity) for entity in ("CH-A", "CH-B", "CH-C")]
        outcomes = nalu_pipeline.s4_generate_all(ctx, self.p, todo)
        self.assertEqual([row["entity"] for row in outcomes], ["CH-A", "CH-B", "CH-C"])

    def test_each_task_reserves_only_its_own_two_credits(self):
        ctx = _FakeCtx(self.root, workers=3)
        todo = [_task(self.root, entity) for entity in ("CH-A", "CH-B", "CH-C")]
        nalu_pipeline.s4_generate_all(ctx, self.p, todo)
        self.assertEqual(ctx.reserved, [2, 2, 2],
                         "a concurrent run must not charge 2 x remaining per task")

    def test_a_hard_stop_is_reported_not_swallowed(self):
        ctx = _FakeCtx(self.root, workers=2, behaviour={"CH-B": "hard_stop"})
        todo = [_task(self.root, entity) for entity in ("CH-A", "CH-B")]
        outcomes = nalu_pipeline.s4_generate_all(ctx, self.p, todo)
        self.assertEqual(outcomes[1]["status"], nalu_pipeline.HARD_STOP)
        self.assertIn("BUDGET_HARD_STOP_S4:CH-B", outcomes[1]["blockers"])

    def test_workers_one_keeps_the_serial_path(self):
        ctx = _FakeCtx(self.root, workers=1)
        todo = [_task(self.root, entity) for entity in ("CH-A", "CH-B")]
        outcomes = nalu_pipeline.s4_generate_all(ctx, self.p, todo)
        self.assertEqual([row["entity"] for row in outcomes], ["CH-A", "CH-B"])

    def test_stage_preserves_later_successes_after_a_parallel_hard_stop(self):
        from unittest.mock import Mock
        payload = self.root / "payloads.json"
        entities = ("CH-A", "CH-B", "CH-C", "CH-D")
        tasks = [_task(self.root, entity) for entity in entities]
        payload.write_text(json.dumps({"tasks": tasks}))
        registry = self.root / "registry.json"
        registry.write_text('{}')
        p = SimpleNamespace(speech_payloads=payload, voice=self.root,
                            scope={"voice_registry": registry,
                                   "voice_catalog": self.root / "absent_catalog.json"})
        ctx = SimpleNamespace(p=p, episode="E99", say=lambda *_: None,
                              budget_check=Mock(return_value={"exit_code": 0}))
        outcomes = []
        for task, status in zip(tasks, (nalu_pipeline.PASS, nalu_pipeline.HARD_STOP,
                                        nalu_pipeline.PASS, nalu_pipeline.BLOCKED)):
            entity = task["entity_id"]
            outcomes.append({"entity": entity, "status": status, "task": task,
                             "wav": self.root / f"{entity}.wav", "receipt": {"asset_id": entity},
                             "receipt_path": str(self.root / f"{entity}.receipt.json"),
                             "steps": [{"name": entity, "status": status}],
                             "blockers": [] if status == nalu_pipeline.PASS else [status + ":" + entity]})
        with patch.object(nalu_pipeline, "episode_video_model", return_value="MiniMax-H3"), \
             patch.object(nalu_pipeline, "s4_generate_all", return_value=outcomes), \
             patch.object(nalu_pipeline, "write_voice_registry_row") as write_registry, \
             patch.object(nalu_pipeline, "s4_validate_voice_cast") as cast_gate:
            result = nalu_pipeline.stage_s4(ctx)
        self.assertEqual(result.status, nalu_pipeline.HARD_STOP)
        self.assertEqual([call.args[1] for call in write_registry.call_args_list], ["CH-A", "CH-C"])
        self.assertEqual(result.details["completed_or_reused"], ["CH-A", "CH-C"])
        self.assertEqual(result.details["not_completed"], ["CH-B", "CH-D"])
        self.assertEqual(len(result.details["outcomes"]), 4)
        self.assertEqual([step["name"] for step in result.steps[1:]], list(entities))
        self.assertIn(str(self.root / "CH-C.receipt.json"), result.receipts)
        self.assertEqual(result.blockers, [nalu_pipeline.HARD_STOP + ":CH-B", nalu_pipeline.BLOCKED + ":CH-D"])
        cast_gate.assert_not_called()


class S4VoiceIdentityWiringTest(unittest.TestCase):
    """Offline identity binding and retry/reuse; no provider call is needed."""

    def setUp(self):
        import tempfile

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.wav = self.root / "reference.wav"
        self.wav.write_bytes(b"fixture-registered-reference")

    def task(self, character_id="CHAR-E99-GOLD-ARMORED-MAN"):
        brief = {"entity_id": "e99_gold_armored_man", "name": "Fixture Speaker",
                 "sample_text": "这是参考音，不是剧本对白。", "emotion": "neutral", "speed": 1.0}
        if character_id is not None:
            brief["character_id"] = character_id
        return bootstrap_voice_references.build_task_payload(
            brief, episode="E99", output_root=self.root,
            voice={"voice_id": "fixture-voice", "voice_name": "Fixture Voice"})

    def registry(self, entity="e99_gold_armored_man", **updates):
        row = {"entity_id": entity, "status": "LOCKED_PRODUCTION_READY",
               "remote_asset_id": "fixture-asset", "remote_url": "https://example.invalid/voice.wav",
               "local_reference": str(self.wav), "local_sha256": nalu_pipeline.sha256_file(self.wav)}
        row.update(updates)
        return {"major_roles": [row]}

    def test_payload_preserves_exact_authored_character_id(self):
        for cid in ("CHAR-E99-GOLD-ARMORED-MAN", "CHAR-E99-APPRENTICE", "custom_identity"):
            with self.subTest(character_id=cid):
                self.assertEqual(self.task(cid)["character_id"], cid)

    def test_missing_legacy_character_id_is_not_invented(self):
        self.assertIsNone(self.task(None).get("character_id"))

    def test_writer_receives_canonical_id_without_a_preseeded_row(self):
        registry_path = self.root / "voice_registry.json"
        ctx = SimpleNamespace(p=SimpleNamespace(scope={"voice_registry": registry_path}),
                              episode="E99", paid_order=None, say=lambda *_: None)
        with patch.object(nalu_pipeline, "ctx_language_locale", return_value="zh-CN"):
            nalu_pipeline.write_voice_registry_row(
                ctx, "e99_gold_armored_man", self.task(), self.wav,
                {"asset_id": "fixture-asset", "file_url": "https://example.invalid/voice.wav", "duration": 4})
        row = json.loads(registry_path.read_text())["major_roles"][0]
        self.assertEqual(row["character_id"], "CHAR-E99-GOLD-ARMORED-MAN")

    def test_namespaced_multiword_voice_is_removed_from_s4_todo(self):
        already = nalu_pipeline.locked_voice_entities(self.registry(), require_public_url=True)
        self.assertEqual(already["xuanyuan"]["remote_asset_id"], "fixture-asset")
        todo = [task for task in [self.task()]
                if nalu_pipeline.canonical_voice_entity(task["entity_id"]) not in already]
        self.assertEqual(todo, [])

    def test_old_aliases_and_multiword_aliases_still_resolve(self):
        for entity, expected in (("chenji", "chenji"), ("yao_taiyi", "yao_taiyi"),
                                 ("e99_baili_junzhu", "baili"), ("e99_apprentice", "apprentice")):
            with self.subTest(entity=entity):
                self.assertIn(expected, nalu_pipeline.locked_voice_entities(self.registry(entity)))

    def test_pending_missing_asset_and_mismatched_bytes_do_not_get_aliases(self):
        for updates in ({"status": "PENDING_GENERATION"}, {"remote_asset_id": None},
                        {"local_sha256": "not-the-actual-sha"},
                        {"local_reference": str(self.root / "absent.wav")}):
            with self.subTest(updates=updates):
                self.assertEqual(nalu_pipeline.locked_voice_entities(self.registry(**updates)), {})

    def test_h3_requires_https_while_sd2_keeps_registered_id_path(self):
        registry = self.registry(remote_url=None)
        self.assertEqual(nalu_pipeline.locked_voice_entities(registry, require_public_url=True), {})
        self.assertIn("xuanyuan", nalu_pipeline.locked_voice_entities(registry, require_public_url=False))

    def test_reused_references_still_run_real_cast_gate_and_never_regenerate(self):
        from unittest.mock import Mock
        payload = self.root / "payloads.json"
        payload.write_text(json.dumps({"tasks": [{"entity_id": "a"}]}))
        registry = self.root / "registry.json"
        registry.write_text('{}')
        p = SimpleNamespace(speech_payloads=payload, voice=self.root,
                            contract=self.root / 'contract.json',
                            scope={'voice_registry': registry, 'voice_cast': self.root/'cast.json',
                                   'voice_catalog': self.root/'absent_catalog.json'})
        for code, expected in ((0, nalu_pipeline.PASS), (1, nalu_pipeline.BLOCKED),
                               (3, nalu_pipeline.BLOCKED)):
            with self.subTest(exit_code=code):
                ctx=SimpleNamespace(p=p, episode='EXX', say=lambda *_:None,
                                    run=Mock(return_value={'exit_code':code,'stdout_tail':'measured result'}))
                with patch.object(nalu_pipeline,'episode_video_model',return_value='MiniMax-H3'), \
                     patch.object(nalu_pipeline,'locked_voice_entities',return_value={'a':{}}), \
                     patch.object(nalu_pipeline,'s4_generate_all') as generate, \
                     patch.object(nalu_pipeline,'s4_voice_over') as vo:
                    result=nalu_pipeline.stage_s4(ctx)
                self.assertEqual(result.status,expected)
                generate.assert_not_called()
                ctx.run.assert_called_once()
                self.assertEqual(ctx.run.call_args.kwargs['name'],'s4_build_voice_cast')
                self.assertEqual(vo.call_count, 1 if code==0 else 0)


class S4ExplicitRevisionTest(unittest.TestCase):
    """Real bootstrap -> S4 selection -> provider transaction -> registry wiring, offline."""

    def setUp(self):
        import tempfile
        from unittest.mock import Mock
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cid = "CHAR-E41-SHIZI"
        self.old = self.root / "original.wav"
        self.old.write_bytes(b"original-complete-reference")
        self.original_sha = nalu_pipeline.sha256_file(self.old)
        self.p = SimpleNamespace(voice=self.root / "voice", voice_upload_dir=self.root / "uploads",
                                 contract=self.root / "contract.json", speech_payloads=self.root / "payloads.json",
                                 scope={"scope_id": "TEST", "voice_registry": self.root / "registry.json",
                                        "voice_catalog": self.root / "catalog.json", "voice_cast": self.root / "cast.json"})
        self.p.contract.write_text(json.dumps({"character_entities": [{"character_id": self.cid}]}))
        self.order = {"id": "ORDER-TEST", "seq": 17, "orders_file_sha256": "a" * 64}
        self.request = {"episode": "E99", "revision": "r2", "mode": "REFRESH_SAME_VOICE",
                        "character_id": self.cid, "previous_reference_sha256": self.original_sha,
                        "previous_voice_id": "original-voice", "voice_id": "original-voice",
                        "order_seq": 17, "order_id": "ORDER-TEST"}
        self.brief = {"entity_id": "e41_shizi", "character_id": self.cid, "name": "Fixture Speaker",
                      "sample_text": "这是完整中性参考音，不是剧情对白。", "emotion": "neutral", "speed": 1.0}
        self.ctx = SimpleNamespace(p=self.p, episode="E99", paid_order=self.order,
                                   paid_enabled=True, dry=False, say=lambda *_: None, max_parallel=4,
                                   planned_commands=[], budget_check=Mock(return_value={"exit_code": 0}),
                                   paid_step=Mock(), run=Mock(return_value={"exit_code": 0}))
        self.registry = {"major_roles": [{"entity_id": "shizi", "character_id": self.cid,
                         "status": "LOCKED_PRODUCTION_READY", "remote_asset_id": "old-asset",
                         "remote_url": "https://example.invalid/old.wav", "local_reference": str(self.old),
                         "local_sha256": self.original_sha, "generation_voice_id": "original-voice",
                         "current_episode_qa": {"status": "PASS", "sha": self.original_sha}}]}
        self.save_registry()
        self.txn_patch = patch.object(nalu_pipeline, "AUDIO_TRANSACTION_ROOT", self.root / "transactions")
        self.txn_patch.start()
        self.addCleanup(self.txn_patch.stop)

    def save_registry(self):
        self.p.scope["voice_registry"].write_text(json.dumps(self.registry))

    def task(self, request=None):
        request = self.request if request is None else request
        voice = {"voice_id": request["voice_id"], "voice_name": "Fixture", "reference_revision": request}
        return bootstrap_voice_references.build_task_payload(
            self.brief, episode="E99", output_root=self.p.voice / "references", voice=voice)

    def info(self, task=None):
        return nalu_pipeline.s4_revision_info(self.ctx, self.p, task or self.task(), self.registry)

    def stage_inputs(self, task):
        self.p.scope["voice_catalog"].write_text(json.dumps({"voices": {"shizi": {
            "voice_id": task["request"]["voice_id"], "reference_revision": task["reference_revision"]}}}))
        self.p.speech_payloads.write_text(json.dumps({"tasks": [task]}))

    def apply(self, task=None):
        task = task or self.task()
        wav = Path(task["post_generation_normalization"]["target_wav"])
        wav.parent.mkdir(parents=True, exist_ok=True)
        wav.write_bytes(b"new-complete-reference")
        with patch.object(nalu_pipeline, "ctx_language_locale", return_value="zh-CN"):
            nalu_pipeline.write_voice_registry_row(self.ctx, task["entity_id"], task, wav,
                {"asset_id": "new-asset", "file_url": "https://example.invalid/new.wav", "duration": 5})
        self.registry = json.loads(self.p.scope["voice_registry"].read_text())
        return self.registry["major_roles"][0]

    def test_bootstrap_versions_paths_and_carries_exact_request(self):
        task = self.task()
        self.assertEqual(task["reference_revision"], self.request)
        self.assertIn(f"revisions/{self.cid}/r2/", task["request"]["output_mp3"])
        self.assertEqual(task["post_generation_normalization"]["command"][-1],
                         task["post_generation_normalization"]["target_wav"])
        self.assertEqual(self.info(task)["status"], "PENDING")

    def test_historical_request_does_not_reroll_next_episode(self):
        task = bootstrap_voice_references.build_task_payload(self.brief, episode="E100",
            output_root=self.root, voice={"voice_id": "original-voice", "reference_revision": self.request})
        self.assertNotIn("reference_revision", task)
        self.assertTrue(task["request"]["output_mp3"].endswith("portable-v1.mp3"))

    def test_active_revision_invalidates_s4_cache_but_past_request_does_not(self):
        self.p.editorial = self.root / "absent_editorial.json"
        self.assertIsNone(nalu_pipeline.fp_s4(self.ctx))
        self.stage_inputs(self.task())
        first = nalu_pipeline.fp_s4(self.ctx)
        self.assertTrue(first)
        catalog = json.loads(self.p.scope["voice_catalog"].read_text())
        catalog["voices"]["shizi"]["reference_sample"] = {"text": "changed"}
        self.p.scope["voice_catalog"].write_text(json.dumps(catalog))
        self.assertNotEqual(first, nalu_pipeline.fp_s4(self.ctx))
        self.ctx.episode = "E100"
        self.assertIsNone(nalu_pipeline.fp_s4(self.ctx))

    def test_invalid_revision_fields_are_rejected_offline(self):
        for update in ({"revision": "../r2"}, {"character_id": "wrong"},
                       {"previous_reference_sha256": "bad"}, {"order_seq": True},
                       {"mode": "RECAST"}, {"order_id": ""}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                self.task({**self.request, **update})

    def test_wrong_order_sha_voice_and_unknown_character_fail_before_paid_step(self):
        cases = [({"order_seq": 18}, "CURRENT_ORDER"), ({"order_id": "another"}, "CURRENT_ORDER"),
                 ({"previous_reference_sha256": "b" * 64}, "PREVIOUS_SHA"),
                 ({"previous_voice_id": "other", "voice_id": "other"}, "PREVIOUS_VOICE_ID")]
        for update, error in cases:
            with self.subTest(update=update):
                result = nalu_pipeline.s4_generate_one(self.ctx, self.p, self.task({**self.request, **update}))
                self.assertEqual(result["status"], "BLOCKED")
                self.assertIn(error, result["blockers"][0])
        self.p.contract.write_text(json.dumps({"character_entities": []}))
        result = nalu_pipeline.s4_generate_one(self.ctx, self.p, self.task())
        self.assertIn("UNKNOWN_CHARACTER", result["blockers"][0])
        self.ctx.paid_step.assert_not_called()

    def test_changed_previous_bytes_and_duplicate_canonical_rows_are_rejected(self):
        self.old.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "REFERENCE_BYTES"):
            self.info()
        self.old.write_bytes(b"original-complete-reference")
        self.registry["major_roles"].append({**self.registry["major_roles"][0], "entity_id": "e41_shizi"})
        with self.assertRaisesRegex(ValueError, "AMBIGUOUS"):
            self.info()

    def test_recast_only_new_role_and_keep_same_identity(self):
        task = self.task({**self.request, "mode": "RECAST", "voice_id": "new-voice"})
        with self.assertRaisesRegex(ValueError, "ESTABLISHED_CHARACTER_RECAST"):
            self.info(task)
        self.registry["major_roles"][0]["episode_first_locked"] = "E99"
        self.save_registry()
        self.assertEqual(self.info(task)["status"], "PENDING")
        row = self.apply(task)
        self.assertEqual(row["voice_id"], "new-voice")
        self.assertEqual(row["generation_voice_id"], "new-voice")
        self.assertEqual(row["character_id"], self.cid)
        self.assertEqual(row["episode_first_locked"], "E99")

    def test_same_id_refresh_preserves_legacy_entity_and_first_lock_history(self):
        self.registry["major_roles"][0]["episode_first_locked"] = "E41"
        self.save_registry()
        row = self.apply()
        self.assertEqual(len(self.registry["major_roles"]), 1)
        self.assertEqual(row["entity_id"], "shizi")
        self.assertEqual(row["episode_first_locked"], "E41")
        self.assertEqual(row["generation_voice_id"], "original-voice")
        self.assertNotIn("current_episode_qa", row)
        self.assertEqual(row["reference_revision_history"][0]["previous_reference"]["local_sha256"], self.original_sha)
        self.assertEqual(nalu_pipeline.sha256_file(self.old), self.original_sha)

    def test_refresh_does_not_invent_missing_legacy_first_lock_stamp(self):
        self.assertNotIn("episode_first_locked", self.apply())

    def test_dictionary_registry_alias_is_updated_in_place(self):
        row = self.registry["major_roles"][0]
        self.registry["major_roles"] = {"legacy-key": row}
        self.save_registry()
        task = self.task()
        wav = Path(task["post_generation_normalization"]["target_wav"])
        wav.parent.mkdir(parents=True, exist_ok=True)
        wav.write_bytes(b"new")
        with patch.object(nalu_pipeline, "ctx_language_locale", return_value="zh-CN"):
            nalu_pipeline.write_voice_registry_row(self.ctx, "e41_shizi", task, wav,
                {"asset_id": "asset", "file_url": "https://example.invalid/new.wav", "duration": 4})
        registry = json.loads(self.p.scope["voice_registry"].read_text())
        self.assertEqual(list(registry["major_roles"]), ["legacy-key"])
        self.assertEqual(registry["major_roles"]["legacy-key"]["entity_id"], "shizi")

    def test_bound_revision_rejects_changed_text_speed_emotion_voice_and_old_sha(self):
        info = self.info()
        nalu_pipeline.s4_bind_revision(info)
        for field, value in (("text", "另一个参考文本"), ("speed", 1.1), ("emotion", "happy")):
            task = self.task()
            task["request"][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "DIFFERENT_REQUEST"):
                self.info(task)
        for change in ({"previous_reference_sha256": "b" * 64},
                       {"mode": "RECAST", "voice_id": "new-voice"}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "DIFFERENT_REQUEST"):
                self.info(self.task({**self.request, **change}))

    def test_binding_conflict_is_serialized_and_not_in_budget_transaction_tree(self):
        from concurrent.futures import ThreadPoolExecutor
        info = self.info()
        other = copy.deepcopy(info)
        other["binding"]["request"]["text"] = "different"
        def bind(value):
            try:
                nalu_pipeline.s4_bind_revision(value)
                return "bound"
            except ValueError:
                return "refused"
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(bind, [info, other]))
        self.assertEqual(sorted(outcomes), ["bound", "refused"])
        self.assertFalse((self.root / "transactions").exists())

    def test_completed_revision_is_reused_without_another_post_or_history_entry(self):
        task = self.task()
        self.apply(task)
        self.assertEqual(self.info(task)["status"], "APPLIED")
        result = nalu_pipeline.s4_generate_one(self.ctx, self.p, task)
        self.assertTrue(result["reused_revision"])
        self.ctx.paid_step.assert_not_called()
        self.apply(task)
        self.assertEqual(len(self.registry["major_roles"][0]["reference_revision_history"]), 1)

    def test_bound_revision_retains_original_digest_after_inbox_append(self):
        info = self.info()
        nalu_pipeline.s4_bind_revision(info)
        original_bytes = info["binding_path"].read_bytes()
        self.ctx.paid_order = {**self.order, "orders_file_sha256": "b" * 64}
        resumed = self.info()
        self.assertEqual(resumed["digest"], info["digest"])
        self.assertEqual(resumed["binding"], info["binding"])
        nalu_pipeline.s4_bind_revision(resumed)
        self.assertEqual(info["binding_path"].read_bytes(), original_bytes)
        self.ctx.paid_step.assert_not_called()

    def test_completed_reference_survives_inbox_append_without_repost(self):
        info = self.info()
        nalu_pipeline.s4_bind_revision(info)
        self.apply()
        self.ctx.paid_order = {**self.order, "orders_file_sha256": "b" * 64}
        self.assertEqual(self.info()["status"], "APPLIED")
        result = nalu_pipeline.s4_generate_one(self.ctx, self.p, self.task())
        self.assertTrue(result["reused_revision"])
        self.ctx.paid_step.assert_not_called()
        self.assertEqual(len(self.registry["major_roles"][0]["reference_revision_history"]), 1)

    def test_inbox_append_does_not_allow_request_or_authority_mutation(self):
        nalu_pipeline.s4_bind_revision(self.info())
        self.ctx.paid_order = {**self.order, "orders_file_sha256": "b" * 64}
        task = self.task()
        task["request"]["text"] = "Changed content"
        with self.assertRaisesRegex(ValueError, "DIFFERENT_REQUEST"):
            self.info(task)
        self.ctx.paid_order = {**self.order, "seq": 18, "orders_file_sha256": "b" * 64}
        with self.assertRaisesRegex(ValueError, "CURRENT_ORDER"):
            self.info()

    def test_changed_scope_or_malformed_inbox_provenance_stays_rejected(self):
        nalu_pipeline.s4_bind_revision(self.info())
        self.p.scope["scope_id"] = "OTHER"
        with self.assertRaisesRegex(ValueError, "DIFFERENT_REQUEST"):
            self.info()
        self.p.scope["scope_id"] = "TEST"
        self.ctx.paid_order = {**self.order, "orders_file_sha256": ""}
        with self.assertRaisesRegex(ValueError, "DIFFERENT_REQUEST"):
            self.info()

    def test_same_applied_revision_parameter_change_is_refused(self):
        self.apply()
        task = self.task()
        task["request"]["text"] = "mutated"
        with self.assertRaisesRegex(ValueError, "APPLIED_WITH_DIFFERENT_REQUEST"):
            self.info(task)

    def test_old_revision_cannot_be_reactivated_after_a_later_revision(self):
        row = self.apply()
        r3 = {**self.request, "revision": "r3", "previous_reference_sha256": row["local_sha256"]}
        self.apply(self.task(r3))
        with self.assertRaisesRegex(ValueError, "SUPERSEDED_CANNOT_REACTIVATE"):
            self.info()

    def test_stage_validates_entire_batch_before_any_generation(self):
        from unittest.mock import Mock
        task = self.task({**self.request, "order_seq": 18})
        self.stage_inputs(task)
        with patch.object(nalu_pipeline, "episode_video_model", return_value="MiniMax-H3"), \
             patch.object(nalu_pipeline, "s4_generate_all") as generate:
            result = nalu_pipeline.stage_s4(self.ctx)
        self.assertEqual(result.status, "BLOCKED")
        self.assertIn("CURRENT_ORDER", result.blockers[0])
        generate.assert_not_called()
        self.ctx.budget_check.assert_not_called()

    def test_stage_explicit_revision_overrides_reuse_without_changing_old_row(self):
        task = self.task()
        self.stage_inputs(task)
        before = self.p.scope["voice_registry"].read_bytes()
        with patch.object(nalu_pipeline, "episode_video_model", return_value="MiniMax-H3"), \
             patch.object(nalu_pipeline, "s4_generate_all", return_value=[{
                 "entity": task["entity_id"], "status": "DRY_PLANNED", "dry": True,
                 "norm_argv": ["offline-normalize"], "upload_argv": ["offline-upload"]}]) as generate:
            result = nalu_pipeline.stage_s4(self.ctx)
        self.assertEqual(result.status, nalu_pipeline.DRY)
        self.assertEqual(generate.call_args.args[2], [task])
        self.assertEqual(self.p.scope["voice_registry"].read_bytes(), before)
        self.assertFalse((self.p.voice / "revision_requests").exists())

    def test_stale_payload_cannot_hide_removed_or_changed_catalog_request(self):
        task = self.task()
        self.stage_inputs(task)
        self.p.scope["voice_catalog"].write_text('{}')
        self.p.speech_payloads.write_text(json.dumps({"tasks": [task]}))
        with patch.object(nalu_pipeline, "episode_video_model", return_value="MiniMax-H3"), \
             patch.object(nalu_pipeline, "s4_generate_all") as generate:
            result = nalu_pipeline.stage_s4(self.ctx)
        self.assertEqual(result.blockers, ["VOICE_REVISION_NOT_IN_CURRENT_CATALOG"])
        generate.assert_not_called()

    def test_completed_revision_real_stage_remeasures_cast_without_generation(self):
        task = self.task()
        self.apply(task)
        self.stage_inputs(task)
        with patch.object(nalu_pipeline, "episode_video_model", return_value="MiniMax-H3"), \
             patch.object(nalu_pipeline, "s4_generate_all") as generate, \
             patch.object(nalu_pipeline, "s4_voice_over"):
            result = nalu_pipeline.stage_s4(self.ctx)
        self.assertEqual(result.status, "PASS")
        generate.assert_not_called()
        self.assertEqual(self.ctx.run.call_args.kwargs["name"], "s4_build_voice_cast")

    def test_real_provider_transaction_is_versioned_and_resumes_after_pre_registry_crash(self):
        from tools import storyclaw_audio_provider as provider
        task = self.task()
        old_txn = self.root / "transactions/TEST/E99/speech/e41_shizi.json"
        old_txn.parent.mkdir(parents=True)
        old_txn.write_bytes(b"historical-transaction-must-not-change")
        env = {"GIGGLE_API_KEY": "OFFLINE-TEST-NOT-A-KEY", "NALU_PAID_CONFIG_LOCK": "1",
               "NALU_PAID_AUTHORIZATION_REF": "ORDER-TEST", "NALU_PAID_ORDER_SEQ": "17",
               "NALU_SUPERVISOR_ORDERS_SHA256": "a" * 64}
        paid_calls = []
        def paid(argv, **kwargs):
            argv = list(map(str, argv))
            paid_calls.append((argv, kwargs))
            result = provider.generate_speech(argv[3], argv[argv.index("--output-dir") + 1],
                voice_id=argv[argv.index("--voice-id") + 1], emotion="neutral", speed=1,
                transaction=argv[argv.index("--transaction") + 1],
                file_name=argv[argv.index("--file-name") + 1], paid=True,
                poll_interval_seconds=2, timeout_seconds=10)
            self.assertTrue(result["ok"])
            return "PASS", {"exit_code": 0}
        def download(url, destination, *, overwrite):
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(b"provider-mp3")
            return {"path": str(destination), "size": destination.stat().st_size,
                    "sha256": provider._sha256_file(destination), "contentType": "audio/mpeg"}
        fake = _FakeCtx(self.root)
        self.ctx.paid_step = paid
        self.ctx.run = fake.run
        with patch.dict(os.environ, env, clear=True), \
             patch.object(provider, "_api_post", return_value={"data": {"task_id": "offline-task"}}) as post, \
             patch.object(provider, "_api_query", return_value={"data": {"status": "completed", "urls": ["https://example.invalid/audio.mp3"]}}), \
             patch.object(provider, "_download", side_effect=download):
            first = nalu_pipeline.s4_generate_one(self.ctx, self.p, task)
            second = nalu_pipeline.s4_generate_one(self.ctx, self.p, task)
        self.assertEqual(first["status"], "PASS")
        self.assertEqual(second["status"], "PASS")
        self.assertEqual(post.call_count, 1)
        self.assertEqual(old_txn.read_bytes(), b"historical-transaction-must-not-change")
        txn = self.root / f"transactions/TEST/E99/speech/revisions/{self.cid}/r2.json"
        self.assertEqual(json.loads(txn.read_text())["task_id"], "offline-task")
        self.assertTrue(first["receipt_path"].endswith(f"{self.cid}_r2_giggle_asset.json"))
        self.assertEqual([k["planned_credits"] for _, k in paid_calls], [2, 2])


if __name__ == "__main__":
    unittest.main()
