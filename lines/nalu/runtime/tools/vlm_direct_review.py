#!/usr/bin/env python3
"""Answer one still-image vlm_review_protocol request (keyframe / start_frame / action_role) with ONE direct sol call.

Owner 2026-12-10 (Codex cost cut 「都ok」, item 1): the reviewer sub-thread (review_subthread.py) answered these in a
separate ``codex exec`` thread: ~25 model steps, each re-sending the contract, the request and every image opened so
far (E08: 0.5-0.7 credits per request).  The A/B (Codex模型分级AB/结论.md, GPT6.2对比.md) replayed the same
requests, rules, template and JPEG previews as one multimodal call on the same gpt-6.1-sol: identical verdicts on
6/6, no missed P1, -58..61 % credits.  The judgement stays on a sol model (``--model``, default gpt-6.1-sol,
``NALU_REVIEW_DIRECT_MODEL`` overrides with another sol id only).

The model answers only what needs eyes (answers, observed, observation, defects).  The engine fills the binding
fields itself -- schema, request_path, ``request_sha256``, ``reviewer`` (the protocol reviewer id),
``reviewed_at``, ``media_reviewed`` -- and coerces a scalar ``observed_*`` value into a one-element list (the two
mechanical format slips the A/B saw).  The answer is validated by the protocol's own ``validate_answers``; up to
two repair turns name the failures.  Only a VALID answer is written (``--answers``); the caller submits it with
``vlm_review_protocol.py submit`` exactly as before (sha binding, materialisation, honesty checks unchanged).

  vlm_direct_review.py --request <…_request.json> --answers <out.json> [--previews map.json] [--rules rules.md]

stdout: one JSON line {status: VALID|INVALID|HTTP_ERROR|TOO_LARGE|UNSUPPORTED|NO_HOPSAPI_KEY, model, credits,
calls, failures, verdicts}.  Exit 0 VALID, 2 INVALID / UNSUPPORTED / no key, 3 HTTP_ERROR, 4 TOO_LARGE.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

TOOL_ID = "vlm_direct_review.v1"
CATEGORY = "llm_review_direct"
DEFAULT_MODEL = "gpt-6.1-sol"
DIRECT_KINDS = ("keyframe", "start_frame", "action_role")
#: a review judgement stays on a sol model (owner 2026-12-10); an override that is not a sol id is ignored
SOL_MODEL_PREFIX = "gpt-6"
SOL_SUFFIX = "-sol"
VIDEO_SUFFIXES = (".mp4", ".mov", ".webm", ".mkv")
MAX_TOKENS = 24000

SYSTEM = ("你是 NALU 短剧产线的独立审核者（只做审核，不做生产）。你会收到审核规则、一份审核请求（JSON）、答案模板和请求里每个媒体与参考图。"
          "逐条目、逐题作答：只用枚举值；observation 与每条 defect 的 description 都写你在图里真实看到的（≥ 20 字）；"
          "判 FAIL / UNCERTAIN 必须带 defect；看不清不能当 PASS（用 UNCERTAIN）。observed 里每个字段都是列表。"
          "只输出一个 JSON 对象（答案），不要解释，不要代码块。")


def review_model(explicit: str | None = None) -> str:
    model = str(explicit or os.environ.get("NALU_REVIEW_DIRECT_MODEL") or DEFAULT_MODEL).strip()
    return model if model.startswith(SOL_MODEL_PREFIX) and model.endswith(SOL_SUFFIX) else DEFAULT_MODEL


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def media_rows(item: dict[str, Any]) -> list[tuple[str, str]]:
    """(label, path) of every medium and reference of one request item, in request order."""
    rows = [(f"MEDIA:{m.get('role')}", str(m.get("path") or "")) for m in item.get("media") or []
            if isinstance(m, dict)]
    refs = ((item.get("reference_media") or {}).get("references") or []) if isinstance(
        item.get("reference_media"), dict) else []
    rows += [(f"REFERENCE:{r.get('role')}", str(r.get("path") or "")) for r in refs if isinstance(r, dict)]
    return [(label, path) for label, path in rows if path]


def unsupported(request: dict[str, Any]) -> str:
    if request.get("kind") not in DIRECT_KINDS:
        return f"KIND_NOT_DIRECT:{request.get('kind')}"
    for item in request.get("items") or []:
        for _label, path in media_rows(item):
            if path.lower().endswith(VIDEO_SUFFIXES):
                return f"VIDEO_MEDIA:{item.get('item_id')}"
    return ""


def answer_template(request: dict[str, Any]) -> dict[str, Any]:
    """What the model fills: per item answers / observed / observation / defects (the binding is the engine's)."""
    import vlm_review_protocol as vrp  # noqa: PLC0415
    tpl = vrp.example_answers(request)
    return {"items": [{"item_id": row["item_id"], "answers": row["answers"], "observed": row["observed"],
                       "observation": None, "defects": None} for row in tpl["items"]]}


def build_messages(request: dict[str, Any], previews: dict[str, str], rules: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    import direct_llm  # noqa: PLC0415
    req = copy.deepcopy(request)
    for key in ("next_commands", "reviewer_contract_commands"):
        req.pop(key, None)
    text = ((rules.strip() + "\n\n") if rules.strip() else "") + (
        "# 审核请求\n" + json.dumps(req, ensure_ascii=False)
        + "\n\n# 答案模板（把每个 null 换成你的答案；defects 没有就写 []；observed 每个字段写列表）\n"
        + json.dumps(answer_template(request), ensure_ascii=False)
        + "\n\n下面按条目给出每个媒体与参考图（同一张图的 JPEG 预览，长边 ≤ 1024）。每张都要看；参考图用来对照身份、服装、场景、道具。")
    parts: list[dict[str, Any]] = [{"type": "text", "text": text}]
    stats = {"images": 0, "image_bytes": 0, "missing": []}
    for item in request.get("items") or []:
        parts.append({"type": "text", "text": f"\n## 条目 {item.get('item_id')} 的媒体"})
        for label, path in media_rows(item):
            shown = previews.get(path) or path
            if not Path(shown).is_file():
                stats["missing"].append(path)
                parts.append({"type": "text", "text": f"{label} `{path}`：（文件不存在，无法查看）"})
                continue
            parts.append({"type": "text", "text": f"{label} `{path}`："})
            parts.append(direct_llm.image_part(shown))
            stats["images"] += 1
            stats["image_bytes"] += Path(shown).stat().st_size
    parts.append({"type": "text", "text": "以上是全部材料。按答案模板输出完整答案 JSON（items 每个条目都要有），只输出 JSON。"})
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": parts}], stats


def engine_fill(answer: dict[str, Any], request: dict[str, Any], request_path: Path, request_sha: str) -> dict[str, Any]:
    """The binding fields the engine owns, and the two mechanical format coercions."""
    import vlm_review_protocol as vrp  # noqa: PLC0415
    by_id = {str(r.get("item_id")): r for r in answer.get("items") or [] if isinstance(r, dict)}
    items = []
    for row in request.get("items") or []:
        got = dict(by_id.get(str(row["item_id"])) or {"item_id": row["item_id"]})
        got["item_id"] = row["item_id"]
        got["media_reviewed"] = [m["path"] for m in row.get("media") or [] if isinstance(m, dict) and m.get("path")]
        obs = got.get("observed")
        if isinstance(obs, dict):
            got["observed"] = {k: ([v] if isinstance(v, str) else v) for k, v in obs.items()}
        if got.get("defects") is None:
            got["defects"] = []
        items.append(got)
    return {"schema": vrp.SCHEMA_ANSWERS, "request_path": str(request_path), "request_sha256": request_sha,
            "reviewer": vrp.REVIEWER_ID, "reviewed_at": _now(), "review_transport": TOOL_ID, "items": items}


#: action_role: an entity the reviewer itself observed only as UNDECLARED cannot be the expected one (E08 VU-009
#: replay 2026-12-10: the direct answer named the initiator "UNDECLARED:<paper>" and still answered PASS; the
#: sub-thread said UNCERTAIN).  A repair turn asks the reviewer to reconcile its own two answers -- it decides which.
SELF_CONSISTENCY = {"action_role": (("observed_initiator", "initiator_is_expected_entity"),
                                    ("observed_target", "target_is_expected_entity"))}


def consistency_failures(request: dict[str, Any], answer: dict[str, Any]) -> list[str]:
    import vlm_review_protocol as vrp  # noqa: PLC0415
    out = []
    for row in answer.get("items") or []:
        if not isinstance(row, dict):
            continue
        obs = row.get("observed") if isinstance(row.get("observed"), dict) else {}
        ans = row.get("answers") if isinstance(row.get("answers"), dict) else {}
        for field, question in SELF_CONSISTENCY.get(str(request.get("kind")), ()):
            values = [str(v) for v in obs.get(field) or []]
            if values and all(v.startswith(vrp.UNDECLARED_PREFIX) for v in values) and str(ans.get(question)) == "PASS":
                out.append(f"item:{row.get('item_id')}:self_inconsistent:{question}=PASS_but_{field}_only_UNDECLARED"
                           "（你自己写的观察是未声明实体，却判它就是期待实体：重新核对，要么改观察，要么改判 FAIL/UNCERTAIN 并写 defect）")
    return out


def review(request_path: Path, answers_out: Path, *, previews: dict[str, str] | None = None, rules: str = "",
           model: str | None = None, client: Any = None, max_repairs: int = 2) -> dict[str, Any]:
    import direct_llm  # noqa: PLC0415
    import vlm_review_protocol as vrp  # noqa: PLC0415
    raw = Path(request_path).read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    request = json.loads(raw)
    model = review_model(model)
    why = unsupported(request)
    if why:
        return {"status": "UNSUPPORTED", "reason": why, "model": model, "credits": 0.0, "calls": []}
    episode = str(request.get("episode") or "")
    if client is None:
        client = direct_llm.client_from_env(episode=episode, tool=TOOL_ID, category=CATEGORY)
        if client is None:
            return {"status": "NO_HOPSAPI_KEY", "model": model, "credits": 0.0, "calls": []}
    messages, stats = build_messages(request, previews or {}, rules)
    if stats["missing"]:
        return {"status": "UNSUPPORTED", "reason": "MEDIA_MISSING", "missing": stats["missing"][:6], "model": model,
                "credits": 0.0, "calls": []}

    def _validate(answer: dict[str, Any] | None) -> list[str]:
        failures, _ = vrp.validate_answers(request, sha, answer or {})
        return failures + consistency_failures(request, answer or {})

    out = client.ask_json(model, messages, _validate, max_repairs=max_repairs, max_tokens=MAX_TOKENS,
                          tag=f"{request.get('kind')}:{Path(request_path).name}",
                          fix=lambda a: engine_fill(a, request, Path(request_path), sha))
    result: dict[str, Any] = {"status": out["status"], "model": model, "kind": request.get("kind"),
                              "request": str(request_path), "request_sha256": sha, "items": len(request.get("items") or []),
                              "images": stats["images"], "image_bytes": stats["image_bytes"],
                              "first_try_valid": out.get("first_try_valid"), "failures": out["failures"][:30],
                              "credits": client.credits,
                              "calls": [{k: c.get(k) for k in ("model", "http_status", "secs", "prompt_tokens",
                                                              "cached_tokens", "completion_tokens", "credits",
                                                              "too_large")} for c in client.calls]}
    if out["status"] == "VALID":
        answers_out = Path(answers_out)
        answers_out.parent.mkdir(parents=True, exist_ok=True)
        answers_out.write_text(json.dumps(out["answer"], ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        _, verdicts = vrp.validate_answers(request, sha, out["answer"])
        result["answers"] = str(answers_out)
        result["verdicts"] = {v["item_id"]: v["verdict"] for v in verdicts}
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--request", type=Path, required=True)
    ap.add_argument("--answers", type=Path, required=True)
    ap.add_argument("--previews", type=Path, help="JSON {original image path: JPEG preview path}")
    ap.add_argument("--rules", type=Path, help="the contract's review rules (§1 / §4), as the sub-thread gets them")
    ap.add_argument("--model", default=None)
    ap.add_argument("--max-repairs", type=int, default=2)
    a = ap.parse_args(argv)
    previews = {}
    if a.previews and a.previews.is_file():
        previews = {str(k): str(v) for k, v in (json.loads(a.previews.read_text(encoding="utf-8")) or {}).items()}
    rules = a.rules.read_text(encoding="utf-8") if a.rules and a.rules.is_file() else ""
    try:
        import llm_spend  # noqa: PLC0415
        llm_spend.set_episode(json.loads(a.request.read_text(encoding="utf-8")).get("episode"), TOOL_ID)
    except Exception:  # noqa: BLE001
        pass
    out = review(a.request, a.answers, previews=previews, rules=rules, model=a.model, max_repairs=a.max_repairs)
    print(json.dumps(out, ensure_ascii=False))
    return {"VALID": 0, "HTTP_ERROR": 3, "TOO_LARGE": 4}.get(out["status"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
