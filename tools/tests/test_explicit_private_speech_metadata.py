from copy import deepcopy
from tools.compile_grouped_seedance_manifest import materialize_role_metadata

def spec():
    return {"action": {"primary_action": "抬眼望离去方向；声音只给自己听。"},
            "role_semantic_disambiguation": {"dialogue_speaker": "姚老头", "dialogue_listener": ""}}

def test_explicit_private_speech_maps_without_mutating_writer_source():
    source = spec(); before = deepcopy(source)
    result = materialize_role_metadata(source, "E67-S02-02")
    assert source == before
    role = result["role_semantic_disambiguation"]
    assert role["dialogue_mode"] == "SELF_DIRECTED_SPEECH"
    assert role["dialogue_listener"] == ""
    assert role["dialogue_mode_source"]["field"] == "action.primary_action"

def test_missing_listener_alone_is_not_self_directed_speech():
    source = spec(); source["action"]["primary_action"] = "低声说话"
    assert "dialogue_mode" not in materialize_role_metadata(source, "S1")["role_semantic_disambiguation"]

def test_declared_listener_and_explicit_mode_are_preserved():
    for key, value in [("dialogue_listener", "陈迹"), ("dialogue_listener_id", "CHAR-CHEN"),
                       ("dialogue_mode", "DIALOGUE")]:
        source = spec(); source["role_semantic_disambiguation"][key] = value
        role = materialize_role_metadata(source, "S1")["role_semantic_disambiguation"]
        assert role.get("dialogue_mode") != "SELF_DIRECTED_SPEECH"
        assert role[key] == value
