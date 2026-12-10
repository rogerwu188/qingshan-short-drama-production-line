#!/usr/bin/env python3
"""Video-native final review pass (line owner 2026-11-19; benchmark ~/Desktop/终审测试/REPORT.md).

Before the Codex final-audience reviewer starts (codex_production.launch_reviewer), one Gemini call WATCHES and
HEARS the SHA-bound final MP4 and answers ONE checklist prompt ("Pass B"): the six must-check items of
nalu_qa_defect_checklist (QA-*), letterboxed shots, a character's look drifting, and anything else -- with the
local evidence pack's summary and the locally measured C2 (line tail) / C6 (music fragment) suspects to confirm or
dismiss (the model alone does not hear those reliably; the measurement does not see them).

  transcode   432x768, H.264 CRF 30, AAC 64k (a 100 s episode is ~5 MB; the request limit is 20 MB)
  call        HopsAPI ``POST /v1/models/<model>:generateContent`` with ``inline_data`` (base64) and
              ``video_metadata.fps`` 2; model ``gemini-3.8-flash`` (NALU_GEMINI_REVIEW_MODEL)
  cost        ~1.1-1.4 credits per episode (benchmark).  The tool estimates the call before sending it and lowers
              the sampling fps (2 -> 1.5 -> 1) to stay under NALU_GEMINI_REVIEW_MAX_CREDITS (1.5); if even 1 fps
              does not fit, it skips.  The recorded cost is computed from the response's usage.
  output      ``final_reviewer/gemini_review.json``: findings (ids G1..), suspect checks, usage and cost, bound to the
              request and final-video SHA.

Authority: ADVISORY.  On ANY failure (no key, transcode error, HTTP error, unparsable answer, over budget) the tool
records why and exits 0 -- it never blocks the review.  Codex stays the reviewer and the submitter: it verifies every
Gemini finding against the frames and records confirmed ones (problems + the qa_defect_checklist block) and a reason
for each dismissal.

Mode (``NALU_GEMINI_REVIEW_MODE``): ``multipass`` (default since 2026-11-20, gemini_review_passes.py) sends four
specialist passes in parallel -- A picture / AI artefacts at 720p HIGH media resolution, B identity & continuity with
the identity cards and the scene list, C sound, D director / craft with the storyboard and the craft standard --
A, B, D on gemini-3.1-pro-preview and C on gemini-3.8-flash (2026-11-23; ``NALU_GEMINI_REVIEW_MODEL_A``..``_D``,
``NALU_GEMINI_REVIEW_MODEL`` for every pass without its own) -- under ``NALU_GEMINI_REVIEW_BUDGET`` (alias
``NALU_GEMINI_REVIEW_MAX_CREDITS``, default 55.0) and merges them into the same record (ids G1.. / S1.., plus
``pass`` and ``scope_hint`` per finding and ``passes`` per pass).  ``single`` is the original one-call Pass B above
(default cap 1.5).

Key: the line's HopsAPI key, resolved like paid_stage.sh does -- ``HOPSAPI_API_KEY`` from the environment, else the
engine ``.env``, else ``$NALU_RUNTIME_ROOT/credentials/llm_provider.json`` when that provider is HopsAPI.  The key is
only ever put in the Authorization header; it is never printed, logged or written.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

SCHEMA = "nalu.gemini_video_review.v1"
TOOL_ID = "gemini_video_review.v1"
DEFAULT_MODEL = "gemini-3.8-flash"
DEFAULT_BASE_URL = "https://hopsapi.com/v1"
DEFAULT_FPS = 2.0
FPS_STEPS = (2.0, 1.5, 1.0)
MAX_CREDITS_DEFAULT = 1.5          # single pass
MULTIPASS_MAX_CREDITS_DEFAULT = 80.0  # == gemini_review_passes.MAX_CREDITS_DEFAULT (2026-11-23: + tail pass E, A at 3 fps)
MODE_ENV = "NALU_GEMINI_REVIEW_MODE"
MODES = ("multipass", "single")
DEFAULT_MODE = "multipass"
#: credits per 1M tokens (input, output incl. thinking) -- HopsAPI list prices (one table: gemini_review_passes)
from gemini_review_passes import MODEL_PRICES as PRICES  # noqa: E402
#: measured on the benchmark (fps 2, default media resolution): video 66 tokens / frame, audio 25 tokens / s
VIDEO_TOKENS_PER_FRAME = 66
AUDIO_TOKENS_PER_S = 25
EXPECTED_OUTPUT_TOKENS = 1800       # answer + thinking, benchmark mean ~1.6k
MAX_OUTPUT_TOKENS = 8192
MAX_UPLOAD_BYTES = 14_500_000       # raw bytes: base64 inflates by 4/3 and the request limit is 20 MB
HTTP_TIMEOUT_S = 600
CLASSES = ("QA-BURNED-TEXT", "QA-DIALOGUE-TAIL-CUT", "QA-OVERSIZED-MASK", "QA-LOOKALIKE-CAST", "QA-SUBTITLE-WRAP",
           "QA-BGM-DISCONTINUOUS", "QA-SKIN-SHEEN-DRIFT", "QA-EDIT-FRAGMENT", "QA-CAMERA-WOBBLE",
           "QA-SILENT-MOUTH", "QA-EXTRA-SPEECH", "QA-LOCATION-CONSISTENCY", "QA-STORY-CONTINUITY",
           "QA-PROCESSING-ARTIFACT", "LETTERBOX",
           "LOOK-DRIFT", "OTHER")
SEVERITIES = ("P0", "P1", "P2", "P3")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def _num(value: Any) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if v == v else None


# ------------------------------------------------------------------------------------------------ key
def _env_file_value(path: Path, name: str) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    for line in text.splitlines():
        m = re.match(rf"^\s*(?:export\s+)?{re.escape(name)}\s*=\s*(.*)$", line)
        if m:
            return m.group(1).strip().strip("'\"")
    return ""


def resolve_key(environ: dict[str, str] | None = None) -> tuple[str, str]:
    """(key, source label).  Order as paid_stage.sh: env, engine .env, the Codex provider when it is HopsAPI."""
    env = os.environ if environ is None else environ
    key = str(env.get("HOPSAPI_API_KEY") or "").strip()
    if key:
        return key, "ENV:HOPSAPI_API_KEY"
    engine = Path(env.get("NALU_ENGINE_ROOT") or Path(__file__).resolve().parents[4]).expanduser()
    key = _env_file_value(engine / ".env", "HOPSAPI_API_KEY")
    if key:
        return key, "ENGINE_DOTENV:HOPSAPI_API_KEY"
    for root in [env.get("NALU_RUNTIME_ROOT") or "~/nalu_runtime"]:
        try:
            data = json.loads((Path(root).expanduser() / "credentials" / "llm_provider.json").read_text())
        except (OSError, ValueError):
            continue
        if "hopsapi" in str(data.get("base_url") or "").lower() and data.get("api_key"):
            return str(data["api_key"]).strip(), "LLM_PROVIDER:HOPSAPI"
    return "", "NONE"


# ------------------------------------------------------------------------------------------------ media
def transcode(video: Path, out: Path, *, crf: int = 30, aspect: str = "9:16") -> Path:
    ffmpeg = os.environ.get("FFMPEG_BIN") or shutil.which("ffmpeg") or "ffmpeg"
    out.parent.mkdir(parents=True, exist_ok=True)
    scale = "scale=768:432" if _landscape(aspect) else "scale=432:768"  # 16:9 episodes: transposed (2026-12-02)
    run = subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(video), "-vf", scale, "-c:v", "libx264",
                          "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "64k",
                          "-ac", "1", "-movflags", "+faststart", str(out)],
                         capture_output=True, text=True, timeout=900)
    if run.returncode != 0 or not out.is_file():
        raise RuntimeError(f"transcode failed: {(run.stderr or '')[-300:]}")
    return out


def _episode_aspect(episode: str) -> str:
    """The episode's recorded frame aspect (tools/frame_aspect.py); 9:16 when unknown.  Never raises."""
    try:
        import gemini_review_passes as _gp  # noqa: PLC0415
        return _gp.episode_aspect(episode) if episode else "9:16"
    except Exception:  # noqa: BLE001
        return "9:16"


#: SHORT_CLIP_REVIEW_V1 (Mac night run 2026-12-09: the final review cost ~35 cr on a ~40 s action clip): a clip of at
#: most SHORT_CLIP_SECONDS gets a budget of SHORT_CLIP_CREDITS_PER_S x its length (>= SHORT_CLIP_MIN_CREDITS; the pass
#: ladder steps fps / resolution down to fit) and no tail pass E (pass A already watches the whole short clip).  An
#: explicit NALU_GEMINI_REVIEW_BUDGET / --max-credits / --passes keeps what it says.
SHORT_CLIP_POLICY = "SHORT_CLIP_REVIEW_V1"
SHORT_CLIP_SECONDS = 60.0
SHORT_CLIP_CREDITS_PER_S = 0.4
SHORT_CLIP_MIN_CREDITS = 12.0


def short_clip_review(duration: float, cap: float, passes: Any, env: Any, *, explicit_cap: Any = None
                      ) -> tuple[float, Any]:
    """(cap, passes) for the multipass review of a clip of ``duration`` seconds (see SHORT_CLIP_REVIEW_V1)."""
    try:
        if not duration or float(duration) > SHORT_CLIP_SECONDS:
            return cap, passes
        if explicit_cap is None and not any(str(env.get(name) or "").strip()
                                            for name in ("NALU_GEMINI_REVIEW_BUDGET", "NALU_GEMINI_REVIEW_MAX_CREDITS")):
            cap = min(float(cap), max(SHORT_CLIP_MIN_CREDITS, round(SHORT_CLIP_CREDITS_PER_S * float(duration), 1)))
        if passes is None:
            passes = ("A", "B", "C", "D")
    except (TypeError, ValueError):
        pass
    return cap, passes


def media_duration(video: Path) -> float:
    ffprobe = os.environ.get("FFPROBE_BIN") or shutil.which("ffprobe") or "ffprobe"
    run = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(video)],
                         capture_output=True, text=True, timeout=60)
    return float((json.loads(run.stdout or "{}").get("format") or {}).get("duration") or 0.0)


# ------------------------------------------------------------------------------------------------ cost
def estimate_credits(model: str, duration: float, prompt_chars: int, fps: float) -> float:
    pin, pout = PRICES.get(model, PRICES[DEFAULT_MODEL])
    tokens_in = duration * fps * VIDEO_TOKENS_PER_FRAME + duration * AUDIO_TOKENS_PER_S + prompt_chars / 1.6 + 300
    return round(tokens_in * pin / 1e6 + EXPECTED_OUTPUT_TOKENS * pout / 1e6, 3)


def choose_fps(model: str, duration: float, prompt_chars: int, cap: float, preferred: float = DEFAULT_FPS) -> float | None:
    for fps in [f for f in FPS_STEPS if f <= preferred] or [preferred]:
        if estimate_credits(model, duration, prompt_chars, fps) <= cap:
            return fps
    return None


def actual_credits(model: str, usage: dict[str, Any]) -> float:
    pin, pout = PRICES.get(model, PRICES[DEFAULT_MODEL])
    tin = int(usage.get("promptTokenCount") or 0)
    tout = int(usage.get("candidatesTokenCount") or 0) + int(usage.get("thoughtsTokenCount") or 0)
    return round(tin * pin / 1e6 + tout * pout / 1e6, 3)


# ------------------------------------------------------------------------------------------------ prompt
ITEM_TEXT = {
    "QA-BURNED-TEXT": ("画面里视频模型自己烧进去的文字：大号台词字、第二行字幕、乱码字、字幕上下多出的单个大字（片头剧名卡和片尾卡不算）。"
                       "模型逐短语出字幕、短语之间零点几秒淡入淡出时前后两段字短暂叠在一起，只要停稳时文字与台词一致"
                       "（个别生僻字画成形近字也算），就是正确的模型字幕：不要报乱码或字幕形变；停稳的字错了、"
                       "或停稳时字形扭曲/漂移才报。"),
    "QA-DIALOGUE-TAIL-CUT": "台词尾音被切：一句话最后一个字在切镜处被截断，或一句说完没有自然停顿就切走/下一句立刻压上。",
    "QA-OVERSIZED-MASK": "过大的遮罩/模糊框：明显的矩形模糊、马赛克或遮挡块，比字幕区大，盖住脸、手或动作。",
    "QA-LOOKALIKE-CAST": "两个不同角色长着几乎同一张脸（脸型、五官一样，只靠衣服区分）。",
    "QA-SUBTITLE-WRAP": "我方字幕排版：标点（！？。）或一两个字单独占一行、超过两行、我方字幕和画面里其它文字重叠压字。",
    "QA-BGM-DISCONTINUOUS": "背景音乐突兀：音乐只响一两个镜头就停，或在切镜处生硬起停、没有淡入淡出。",
    "QA-SKIN-SHEEN-DRIFT": "皮肤/头发油光：任何镜头里人物脸油亮、出汗、湿亮高光反光（额头、鼻梁、脸颊发亮），头发湿亮，或皮肤纹理过锐——即使前后镜头一样油也要报；相邻镜头间突然变油也算（场景没有雨水、汗水、眼泪的理由）。",
    "QA-SILENT-MOUTH": "嘴动没声音：画面里有人嘴在一张一合、明显在说话，却听不到他的台词（惊讶张嘴、喘气不算）。P1。",
    "QA-EXTRA-SPEECH": "多念了剧本外的词：台词前后或中间多出计划台词里没有的话（常是舞台说明式的词被念了出来），或计划台词缺了一整句。P1。",
    "QA-EDIT-FRAGMENT": "剪辑碎片：不到约 1.2 秒的碎镜头；画面里是正在说话的角色却一句没说就切走；一句话没说完就切走；整体切得太快。",
    "QA-CAMERA-WOBBLE": "镜头随人晃动：固定机位里人物做小动作时整个画面（墙、门框、家具、身后布景）跟着一起晃/移/颠，或画面果冻式扭曲；盯住背景里的直线看它相对画框动没动。平滑有动机的运镜不算。",
    "QA-LOCATION-CONSISTENCY": "地点不一致：同一场里同一个地点前后画成了不同的地方（一会轿车一会公交车/面包车、车内变车外、房间布局变了）。P1。",
    "QA-STORY-CONTINUITY": "故事不连贯：镜头/场之间谁在哪（车里还是车外、谁已经离开）、道具在谁手里、时间、因果、角色知道什么前后对不上。P1。",
    # owner 2026-12-04 (焚骨宴 E01 VU-005): redone in the final-fix round, never released as is
    "QA-PROCESSING-ARTIFACT": "画面油腻/字幕漂移：某个镜头比前后镜头明显蜡感、涂抹、过度平滑（皮肤和布料像塑料、细节糊掉），或字幕/画面里的字在显示期间漂移、滑动、晃动、变大变小（字幕必须纹丝不动）。P1。",
    "LETTERBOX": "画幅：竖屏 9:16 成片里混入横版镜头（上下黑边）或左右黑边。",
    "LOOK-DRIFT": "同一角色前后造型不一致（胡子、发型、服装、配饰在同一场里变了）。",
    "OTHER": "其它任何观众会注意到的问题（口型对不上、穿帮、重复台词、跳帧、节奏拖沓等）。",
}


def _compact_suspects(pack_summary: dict[str, Any], measurements: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """S-ids for the measured suspects the model must confirm or dismiss (C2 tails, C6 music; letterbox shots)."""
    out: dict[str, list[dict[str, Any]]] = {"tail": [], "bgm": [], "letterbox": []}
    seen: set[float] = set()
    for row in pack_summary.get("tail_cut_suspects") or []:
        if _num(row.get("cut")) is not None and round(float(row["cut"]), 1) not in seen:
            seen.add(round(float(row["cut"]), 1))
            out["tail"].append({"at": round(float(row["cut"]), 2), "why": f"切点前人声缺口 {row.get('gap_s')}s，"
                                f"切点处人声高出底噪 {row.get('level_db')}dB"})
    for row in (measurements.get("dialogue_tail") or {}).get("flagged") or []:
        cut = _num(row.get("next_cut"))
        if cut is not None and round(cut, 1) not in seen:
            seen.add(round(cut, 1))
            out["tail"].append({"at": round(cut, 2), "why": f"台词结束到切点只有 {row.get('gap_seconds')}s"})
    # S7 edit measurement (s7_edit_invariants.measure_cut): clipped tails / cuts inside a line -> sound pass,
    # fragments / speaker-not-speaking shots -> craft pass (as ``fragment``)
    edit = measurements.get("s7_edit") or {}
    for row in edit.get("tail_gaps") or []:
        cut = _num(row.get("next_cut"))
        if cut is not None and round(cut, 1) not in seen:
            seen.add(round(cut, 1))
            out["tail"].append({"at": round(cut, 2), "why": f"S7 实测：台词结束 {row.get('gap_seconds')}s 后就切"})
    for row in edit.get("mid_line_cuts") or []:
        cut = _num(row.get("at"))
        if cut is not None and round(cut, 1) not in seen:
            seen.add(round(cut, 1))
            out["tail"].append({"at": round(cut, 2), "why": "S7 实测：切点落在一句台词中间"})
    frag_seen: set[float] = set()
    for key, why in (("fragments", "碎镜头"), ("speaker_not_speaking", "说话角色在画面里却没说话")):
        for row in edit.get(key) or []:
            a, b = _num(row.get("start")), _num(row.get("end"))
            if a is None or b is None or round(a, 1) in frag_seen:
                continue
            frag_seen.add(round(a, 1))
            out.setdefault("fragment", []).append({"window": [round(a, 2), round(b, 2)],
                                                   "why": f"S7 实测：{why} {row.get('seconds')}s"})
    for row in pack_summary.get("bgm_suspects") or []:
        out["bgm"].append({"window": row.get("window"), "why": ",".join(row.get("reasons") or [])})
    for row in pack_summary.get("letterbox_shots") or []:
        out["letterbox"].append({"window": row.get("window"),
                                 "why": f"{row.get('kind')} content aspect {row.get('content_aspect')}"})
    ids = 0
    for key in ("tail", "bgm", "letterbox", "fragment"):
        if key not in out:
            continue
        out[key] = out[key][:20]
        for row in out[key]:
            ids += 1
            row["id"] = f"S{ids}"
    return out


def _landscape(aspect: Any) -> bool:
    return str(aspect or "9:16").strip().lower().replace("x", ":") == "16:9"


#: landscape wording (owner 2026-12-02); a portrait episode's prompt is unchanged byte for byte
LANDSCAPE_LETTERBOX_TEXT = "画幅：横屏 16:9 成片里混入竖版镜头（左右黑边）或上下黑边。"


def build_prompt(*, duration: float, pack_summary: dict[str, Any] | None, measurements: dict[str, Any] | None,
                 anime: bool = False, aspect: str = "9:16") -> tuple[str, dict[str, list[dict[str, Any]]]]:
    pack_summary, measurements = pack_summary or {}, measurements or {}
    suspects = _compact_suspects(pack_summary, measurements)
    leads = {
        "burned_text_ocr": [{"window": r.get("window"), "text": r.get("text"), **({"garbled": True}
                            if r.get("garbled") else {})} for r in (pack_summary.get("burned_text_runs") or [])[:25]],
        "subtitle_wrap": (pack_summary.get("wrap_suspects") or [])[:10],
        "lookalike_faces": (pack_summary.get("lookalike") or {}).get("suspects", [])[:6],
    }
    lines = [
        f"你是{'横屏 16:9' if _landscape(aspect) else '竖屏 9:16'} 短剧平台的终审审片员。请完整观看并收听这一集（约 {duration:.0f} 秒，画面+声音），按清单逐项检查。"
        "每发现一处单独列一条，不合并、不编造；没有就不列。时间用秒，保留 1 位小数。",
        "我方字幕：画面底部居中的小号白字黑边，一到两行。除此之外画面里的字都不是我方加的。" +
        ("本剧是 2D 动画风格，画风本身不算问题。" if anime else ""),
        "", "清单：",
    ]
    lines += [f"{cid}：{LANDSCAPE_LETTERBOX_TEXT if cid == 'LETTERBOX' and _landscape(aspect) else ITEM_TEXT[cid]}"
              for cid in CLASSES]
    lines += ["", "本地免费测量给出的线索（OCR/人脸/字幕像素，供参考，以你看到的为准）：",
              json.dumps(leads, ensure_ascii=False, separators=(",", ":"))]
    if any(suspects.values()):
        lines += ["", "本地测量的可疑点，必须逐个用耳朵/眼睛核实并在 suspect_checks 里给结论（CONFIRMED 确有其事 / "
                  "DISMISSED 听看都正常 / UNSURE），给出你听到或看到的理由：",
                  json.dumps(suspects, ensure_ascii=False, separators=(",", ":"))]
    lines += ["", "只输出 JSON：",
              '{"findings":[{"class":"QA-BURNED-TEXT","start":0.0,"end":0.0,"severity":"P0|P1|P2|P3",'
              '"description":"","evidence":"你具体看到/听到了什么"}],'
              '"suspect_checks":[{"id":"S1","decision":"CONFIRMED|DISMISSED|UNSURE","reason":""}],'
              '"class_summary":{"QA-BURNED-TEXT":"found|not_found"},"verdict":"PASS|REJECT_RECUT"}',
              "severity：P0 必须返工 / P1 严重 / P2 一般 / P3 轻微。"]
    return "\n".join(lines), suspects


# ------------------------------------------------------------------------------------------------ call + parse
def http_post(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 -- fixed https base
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    _account(url, status, raw)
    return status, raw


def _account(url: str, status: int, raw: bytes) -> None:
    """Every billed Gemini call of the device lands in the episode's LLM spend (llm_spend.py, owner 2026-12-02):
    the call's own usageMetadata x the price table.  Never raises."""
    try:
        match = re.search(r"/models/([^/:?]+):generateContent", url)
        if status != 200 or not match:
            return
        usage = (json.loads(raw.decode("utf-8", errors="replace") or "{}") or {}).get("usageMetadata") or {}
        if not usage:
            return
        import llm_spend  # noqa: PLC0415 -- same directory
        llm_spend.record_call(model=match.group(1), credits=actual_credits(match.group(1), usage),
                              usage={k: usage.get(k) for k in ("promptTokenCount", "candidatesTokenCount",
                                                               "thoughtsTokenCount")})
    except Exception:  # noqa: BLE001
        pass


def call_gemini(*, video_bytes: bytes, prompt: str, model: str, fps: float, key: str, base_url: str,
                post: Callable[[str, bytes, dict[str, str], float], tuple[int, bytes]] = http_post) -> dict[str, Any]:
    body = {"contents": [{"role": "user", "parts": [
        {"inline_data": {"mime_type": "video/mp4", "data": base64.b64encode(video_bytes).decode()},
         "video_metadata": {"fps": fps}},
        {"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json",
                             "maxOutputTokens": MAX_OUTPUT_TOKENS}}
    started = time.time()
    status, raw = post(f"{base_url.rstrip('/')}/models/{model}:generateContent", json.dumps(body).encode(),
                       {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, HTTP_TIMEOUT_S)
    latency = round(time.time() - started, 1)
    try:
        payload = json.loads(raw.decode("utf-8", errors="replace") or "{}")
    except ValueError:
        payload = {}
    return {"http_status": status, "latency_s": latency, "payload": payload,
            "error_body": None if status == 200 else _redact(raw.decode("utf-8", errors="replace")[:600], key)}


def _redact(text: str, key: str) -> str:
    return text.replace(key, "<redacted>") if key else text


def response_text(payload: dict[str, Any]) -> str:
    try:
        parts = payload["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError, TypeError):
        return ""
    return "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and not p.get("thought"))


def parse_answer(text: str, *, duration: float | None, suspects: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Lenient: well-formed findings kept (ids G1..), others dropped with a note."""
    raw = text.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    try:
        data = json.loads(raw)
    except ValueError:
        m = re.search(r"\{.*\}", raw, re.S)
        data = json.loads(m.group(0)) if m else None
    if not isinstance(data, dict):
        raise ValueError("answer is not a JSON object")
    findings, notes = [], []
    for pos, row in enumerate(data.get("findings") or []):
        if not isinstance(row, dict):
            continue
        cls = str(row.get("class") or "").strip().upper()
        cls = {"C1": "QA-BURNED-TEXT", "C2": "QA-DIALOGUE-TAIL-CUT", "C3": "QA-OVERSIZED-MASK",
               "C4": "QA-LOOKALIKE-CAST", "C5": "QA-SUBTITLE-WRAP", "C6": "QA-BGM-DISCONTINUOUS"}.get(cls, cls)
        if cls not in CLASSES:
            cls = "OTHER"
        start, end = _num(row.get("start")), _num(row.get("end"))
        if start is None or start < 0 or (duration and start > duration + 1):
            notes.append(f"findings.{pos}:bad_start")
            continue
        end = start if end is None or end < start else end
        sev = str(row.get("severity") or "P2").strip().upper()
        findings.append({"id": f"G{len(findings) + 1}", "item": cls, "start": round(start, 1), "end": round(end, 1),
                         "severity": sev if sev in SEVERITIES else "P2",
                         "description": str(row.get("description") or "")[:300],
                         "evidence": str(row.get("evidence") or "")[:300]})
    known = {row["id"]: row for rows in suspects.values() for row in rows}
    checks = []
    for row in data.get("suspect_checks") or []:
        if isinstance(row, dict) and str(row.get("id")) in known:
            decision = str(row.get("decision") or "").strip().upper()
            checks.append({"id": str(row["id"]), "decision": decision if decision in ("CONFIRMED", "DISMISSED", "UNSURE")
                           else "UNSURE", "reason": str(row.get("reason") or "")[:300],
                           "suspect": known[str(row["id"])]})
    answered = {c["id"] for c in checks}
    checks += [{"id": sid, "decision": "NOT_ANSWERED", "suspect": row} for sid, row in known.items()
               if sid not in answered]
    verdict = str(data.get("verdict") or "").strip().upper()
    return {"findings": findings[:60], "suspect_checks": checks, "class_summary": data.get("class_summary") or {},
            "verdict": verdict if verdict in ("PASS", "REJECT_RECUT") else None, "parse_notes": notes}


# ------------------------------------------------------------------------------------------------ run
def _pack_summary(request: dict[str, Any]) -> dict[str, Any]:
    row = (request.get("evidence") or {}).get("av_evidence_pack") or {}
    path = Path(str(row.get("path") or ""))
    if not path.is_file() or (row.get("sha256") and _sha(path) != row.get("sha256")):
        return {}
    try:
        return (json.loads(path.read_text(encoding="utf-8")) or {}).get("summary") or {}
    except (OSError, ValueError):
        return {}


def _final_cut_asr(request: dict[str, Any]) -> Any:
    """The final-cut ASR windows the request is bound to (``evidence.asr``, sha-checked), else None."""
    row = (request.get("evidence") or {}).get("asr") or {}
    path = Path(str(row.get("path") or ""))
    if not row.get("path") or not path.is_file() or (row.get("sha256") and _sha(path) != row.get("sha256")):
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def review_mode(environ: dict[str, str] | None = None, mode: str | None = None) -> str:
    raw = str(mode or (os.environ if environ is None else environ).get(MODE_ENV) or DEFAULT_MODE).strip().lower()
    return raw if raw in MODES else DEFAULT_MODE


def _leads(pack_summary: dict[str, Any]) -> dict[str, Any]:
    return {
        "burned_text_ocr": [{"window": r.get("window"), "text": r.get("text"), **({"garbled": True}
                            if r.get("garbled") else {})} for r in (pack_summary.get("burned_text_runs") or [])[:25]],
        "subtitle_wrap": (pack_summary.get("wrap_suspects") or [])[:10],
        "lookalike_faces": (pack_summary.get("lookalike") or {}).get("suspects", [])[:6],
    }


def run(*, request_path: Path, out: Path, model: str | None = None, fps: float | None = None,
        max_credits: float | None = None, post: Callable[..., tuple[int, bytes]] = http_post,
        transcoder: Callable[..., Path] | None = None, environ: dict[str, str] | None = None,
        mode: str | None = None, context: dict[str, Any] | None = None,
        passes: tuple[str, ...] | None = None, focus: Any = "auto",
        concat: Callable[..., Path] | None = None,
        wobble_detect: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """Write ``out`` and return the record.  Never raises; status OK | SKIPPED | ERROR.

    ``mode`` multipass (default, ``NALU_GEMINI_REVIEW_MODE``) or single.  ``context`` (multipass): identity cards,
    scenes and storyboard -- by default read from the episode's own files (gemini_review_passes.episode_context).
    ``focus`` (multipass): "auto" = the fix round's second review is FOCUSED when the episode's final_fix_round.json
    says so (:func:`second_review_focus`, owner 2026-12-07); None = whole episode; or a ready
    (scope, first_record) pair."""
    env = os.environ if environ is None else environ
    mode = review_mode(env, mode)
    pass_models: dict[str, str] | None = None
    if mode == "multipass":
        import gemini_review_passes as _mp  # noqa: PLC0415 -- same directory
        pass_models = _mp.resolve_pass_models(env, model, tuple(passes or _mp.PASS_IDS))
        cap = max_credits if max_credits is not None else _mp.budget_cap(env, MULTIPASS_MAX_CREDITS_DEFAULT)
        distinct = sorted(set(pass_models.values()))
        model = distinct[0] if len(distinct) == 1 else "+".join(distinct)
    else:
        model = model or env.get("NALU_GEMINI_REVIEW_MODEL") or DEFAULT_MODEL
        cap = max_credits if max_credits is not None else float(env.get("NALU_GEMINI_REVIEW_MAX_CREDITS")
                                                                 or MAX_CREDITS_DEFAULT)
    preferred = fps or float(env.get("NALU_GEMINI_REVIEW_FPS") or DEFAULT_FPS)
    record: dict[str, Any] = {"schema": SCHEMA, "tool": TOOL_ID, "recorded_at": _now(), "model": model,
                              "mode": mode, **({"models": pass_models} if pass_models else {}),
                              "authority": "ADVISORY_NOT_A_GATE: Codex verifies every finding; a failure never blocks",
                              "request": str(request_path), "request_sha256": _sha(request_path)}

    def finish(status: str, **extra: Any) -> dict[str, Any]:
        record.update({"status": status, **extra})
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(".part")
            tmp.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, out)
        except OSError as exc:
            record["write_error"] = str(exc)[:200]
        return record

    try:
        if str(env.get("NALU_GEMINI_REVIEW") or "").strip().lower() in ("off", "0", "false"):
            return finish("SKIPPED", reason="DISABLED_BY_NALU_GEMINI_REVIEW")
        request = json.loads(request_path.read_text(encoding="utf-8"))
        try:
            import llm_spend  # noqa: PLC0415 -- the calls below are charged to this episode
            llm_spend.set_episode(request.get("episode"), TOOL_ID, env)
        except Exception:  # noqa: BLE001
            pass
        media = request.get("media") or {}
        video = Path(str(media.get("path") or ""))
        record["final_video_sha256"] = media.get("sha256")
        if not video.is_file() or _sha(video) != media.get("sha256"):
            return finish("SKIPPED", reason="FINAL_VIDEO_MISSING_OR_SHA_CHANGED")
        key, source = resolve_key(env)
        record["key_source"] = source
        if not key:
            return finish("SKIPPED", reason="NO_HOPSAPI_KEY")
        duration = float((request.get("objective_summary") or {}).get("duration_seconds") or 0) or media_duration(video)
        measurements = ((request.get("qa_defect_checklist_request") or {}).get("measurements") or {})
        if mode == "multipass":
            if focus == "auto":
                focus = second_review_focus(request, out, env, duration)
            short_cap, short_passes = short_clip_review(duration, cap, passes, env, explicit_cap=max_credits)
            if short_cap != cap or short_passes != passes:
                record["short_clip_review"] = {"policy": SHORT_CLIP_POLICY, "duration_s": round(duration, 2),
                                               "cap_before": cap, "cap": short_cap,
                                               "passes": list(short_passes or [])}
                cap, passes = short_cap, short_passes
            return _run_multipass(record, finish, request=request, video=video, duration=duration,
                                  model=pass_models or model,
                                  cap=cap, key=key, env=env, post=post, transcoder=transcoder,
                                  measurements=measurements, context=context, passes=passes,
                                  focus=focus if isinstance(focus, tuple) else None, concat=concat,
                                  wobble_detect=wobble_detect)
        aspect = _episode_aspect(str(request.get("episode") or ""))
        default_transcoder = transcoder is None or transcoder is transcode
        if transcoder is None and _landscape(aspect):
            def transcoder(src: Path, dst: Path, *, crf: int = 30) -> Path:
                return transcode(src, dst, crf=crf, aspect=aspect)
        transcoder = transcoder or transcode
        prompt, suspects = build_prompt(duration=duration, pack_summary=_pack_summary(request),
                                        measurements=measurements, anime=request.get("render_style") == "anime",
                                        **({"aspect": aspect} if _landscape(aspect) else {}))
        chosen = choose_fps(model, duration, len(prompt), cap, preferred)
        estimate = estimate_credits(model, duration, len(prompt), chosen or min(FPS_STEPS))
        record.update({"duration_s": round(duration, 2), "estimated_credits": estimate, "max_credits": cap})
        if chosen is None:
            return finish("SKIPPED", reason="ESTIMATE_OVER_BUDGET")
        record["fps"] = chosen
        with tempfile.TemporaryDirectory(prefix="nalu_gemini_") as tmp:
            small = transcoder(video, Path(tmp) / "review_432x768.mp4")
            if small.stat().st_size > MAX_UPLOAD_BYTES and default_transcoder:
                small = transcode(video, Path(tmp) / "review_432x768_crf34.mp4", crf=34,
                                  **({"aspect": aspect} if _landscape(aspect) else {}))
            if small.stat().st_size > MAX_UPLOAD_BYTES:
                return finish("SKIPPED", reason="UPLOAD_TOO_LARGE", upload_bytes=small.stat().st_size)
            data = small.read_bytes()
        record["upload_bytes"] = len(data)
        base = (env.get("HOPSAPI_BASE_URL") or DEFAULT_BASE_URL)
        result = call_gemini(video_bytes=data, prompt=prompt, model=model, fps=chosen, key=key, base_url=base,
                             post=post)
        usage = (result["payload"] or {}).get("usageMetadata") or {}
        record.update({"latency_s": result["latency_s"], "http_status": result["http_status"],
                       "usage": {k: usage.get(k) for k in ("promptTokenCount", "candidatesTokenCount",
                                                            "thoughtsTokenCount", "totalTokenCount")},
                       "cost_credits": actual_credits(model, usage) if usage else 0.0})
        if result["http_status"] != 200:
            return finish("ERROR", reason=f"HTTP_{result['http_status']}", error_body=result["error_body"])
        text = response_text(result["payload"])
        try:
            parsed = parse_answer(text, duration=duration, suspects=suspects)
        except (ValueError, TypeError) as exc:
            return finish("ERROR", reason=f"UNPARSABLE_ANSWER:{type(exc).__name__}", raw_text=text[:2000])
        return finish("OK", **parsed, prompt_chars=len(prompt))
    except Exception as exc:  # noqa: BLE001 -- advisory: record and move on
        return finish("ERROR", reason=f"{type(exc).__name__}:{str(exc)[:200]}")


def _run_multipass(record: dict[str, Any], finish: Callable[..., dict[str, Any]], *, request: dict[str, Any],
                   video: Path, duration: float, model: str | dict[str, str], cap: float, key: str, env: Any,
                   post: Callable[..., tuple[int, bytes]], transcoder: Callable[..., Path] | None,
                   measurements: dict[str, Any], context: dict[str, Any] | None,
                   passes: tuple[str, ...] | None, focus: tuple[dict[str, Any], dict[str, Any]] | None = None,
                   concat: Callable[..., Path] | None = None,
                   wobble_detect: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """The four specialist passes (gemini_review_passes.py), merged into the single-pass record shape.  ``focus``
    (scope, first review record): the fix round's focused second review (final_fix_round.second_review_scope)."""
    import gemini_review_passes as _mp  # noqa: PLC0415 -- same directory
    pack = _pack_summary(request)
    _, suspects = build_prompt(duration=duration, pack_summary=pack, measurements=measurements)
    if context is None:
        context = _mp.episode_context(str(request.get("episode") or ""))
    sheen = _mp.skin_sheen_suspects(measurements.get("skin_sheen"), context,
                                    sum(len(v) for v in suspects.values()))
    if sheen:
        suspects = {**suspects, "skin_sheen": sheen}
    wobble = _mp.camera_wobble_suspects(measurements.get("camera_wobble"), context,
                                        sum(len(v) for v in suspects.values()))
    if wobble:  # S6-measured set motion on locked-off units (tools/h3_camera_wobble, 2026-11-21)
        suspects = {**suspects, "camera_wobble": wobble}
    if _mp.wobble_scan_enabled(env) and any(p in (passes or _mp.PASS_IDS) for p in ("A", "E")):
        # 2026-12-10 (焚骨宴 E08): the final cut's own measured set motion per shot -> passes A and E (the S6 check
        # sees locked-off single-shot units only and keeps only its WOBBLE verdicts; both real wobbles had no suspect)
        scan = _mp.scan_final_cut_wobble(video, [
            {"start": _num(r.get("start_seconds")), "end": _num(r.get("end_seconds"))}
            for r in request.get("shots") or [] if isinstance(r, dict)], detect=wobble_detect)
        scanned = _mp.final_cut_wobble_suspects(scan, context, sum(len(v) for v in suspects.values()),
                                                existing=suspects.get("camera_wobble") or [])
        record["final_cut_wobble_scan"] = {"status": scan.get("status"), "elapsed_s": scan.get("elapsed_s"),
                                           "shots_measured": len(scan.get("shots") or []),
                                           "suspects": len(scanned),
                                           **({"reason": scan["reason"]} if scan.get("reason") else {})}
        if scanned:
            suspects = {**suspects, "camera_wobble": [*(suspects.get("camera_wobble") or []), *scanned]}
    # 2026-11-23 (device 1101 E24): local OCR text runs (pass A) and ASR speech in units the plan gives no line
    # (pass C) are suspects to confirm, not leads -- Gemini missed both where the local measurement had them
    ocr = _mp.ocr_text_suspects(pack, sum(len(v) for v in suspects.values()))
    if ocr:
        suspects = {**suspects, "burned_text": ocr}
    stray = _mp.stray_voice_suspects(context.get("plan_units") or [], _final_cut_asr(request),
                                     sum(len(v) for v in suspects.values()))
    if stray:
        suspects = {**suspects, "stray_voice": stray}
    mouths = _mp.silent_mouth_suspects(measurements.get("silent_mouth"), sum(len(v) for v in suspects.values()))
    if mouths:  # S7-muted voices in units with no line: lips moving in silence (2026-11-24, KO E01 0:39)
        suspects = {**suspects, "silent_mouth": mouths}
    if not context.get("cuts"):
        context = {**context, "cuts": [{"start": round(float(r["start_seconds"]), 1),
                                        "end": round(float(r["end_seconds"]), 1)}
                                       for r in request.get("shots") or [] if isinstance(r, dict)
                                       and _num(r.get("start_seconds")) is not None
                                       and _num(r.get("end_seconds")) is not None]}
    engine = Path(env.get("NALU_ENGINE_ROOT") or Path(__file__).resolve().parents[4]).expanduser()
    pacing = ((request.get("craft_standard_request") or {}).get("measured_pacing") or None)
    script_plan = (request.get("craft_standard_request") or {}).get("script_pacing")
    if isinstance(script_plan, dict) and script_plan:  # SHORT_DRAMA_PACING_V1: the script's planned pacing for pass D
        pacing = {**(pacing if isinstance(pacing, dict) else {}), "script_plan": {
            k: script_plan.get(k) for k in ("status", "failures", "metrics", "ending_unresolved", "turns")
            if script_plan.get(k) is not None}}
    scope, first = focus if focus else (None, None)
    wanted = tuple(passes or _mp.PASS_IDS)
    run_ids = wanted
    if scope:
        chosen = {p for group in (scope.get("passes") or {}).values() for p in group or []}
        run_ids = tuple(p for p in wanted if p in chosen)
    result = _mp.run_passes(
        video=video, duration=duration, model=model, prices=PRICES, cap=cap, key=key,
        base_url=env.get("HOPSAPI_BASE_URL") or DEFAULT_BASE_URL, post=post, context=context, leads=_leads(pack),
        suspects=suspects, anime=request.get("render_style") == "anime", craft=_mp.craft_items(engine),
        measured_pacing=pacing if isinstance(pacing, dict) else None, transcoder=transcoder,
        passes=run_ids, response_text=response_text, actual_credits=actual_credits,
        redact=_redact, focus=scope, concat=concat)
    merged = result["merged"]
    if scope:
        # owner 2026-12-07: unchanged units keep the first review's plan parity and suspect decisions
        merged["plan_parity"] = _mp.carried_plan_parity((first or {}).get("plan_parity"), result.get("unit_parity"),
                                                        (context or {}).get("plan_units") or [])
        merged["suspect_checks"] = _mp.carry_suspect_checks(merged.get("suspect_checks") or [], first,
                                                            (context or {}).get("plan_units") or [])
        skipped = [p for p in wanted if p not in run_ids]
        for p in skipped:
            result["passes"][p] = {"status": "SKIPPED", "reason": "SECOND_REVIEW_FOCUSED"}
        record["second_review_focus"] = {**scope, "passes_run": list(run_ids), "passes_skipped": skipped,
                                         "montage_seconds": result.get("montage_seconds"),
                                         "first_review_record": bool(first),
                                         "first_review_sha256": (first or {}).get("final_video_sha256")}
    record.update({"duration_s": round(duration, 2), "max_credits": cap, "multipass_schema": _mp.SCHEMA_PASSES,
                   "estimated_credits": result["plan"]["estimated_credits"], "budget_plan": result["plan"]["passes"],
                   "passes": result["passes"], "latency_s": result["wall_s"], "usage": result["usage"],
                   "cost_credits": result["cost_credits"], "cards_sent": result["cards_sent"],
                   "context_source": (context or {}).get("source"),
                   "fps": (result["plan"]["passes"].get("A") or {}).get("fps")})
    if not result["ok_passes"]:
        reasons = sorted({str(v.get("reason")) for v in result["passes"].values()})
        status = "SKIPPED" if all(v.get("status") == "SKIPPED" for v in result["passes"].values()) else "ERROR"
        reason = ("ESTIMATE_OVER_BUDGET" if "ESTIMATE_OVER_BUDGET" in reasons else
                  "ALL_PASSES_FAILED:" + ",".join(reasons)[:200])
        return finish(status, reason=reason)
    return finish("OK", **merged)


FIRST_RECORD_NAME = "gemini_review.first.json"


def second_review_focus(request: dict[str, Any], out: Path, env: Any, duration: float
                        ) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """(scope, first review record) when this request is the fix round's SECOND review of a new cut and the round's
    changes are local (final_fix_round.second_review_scope), else None (whole episode, as before).  The first
    review's record (still at ``out``) is kept aside as gemini_review.first.json before ``out`` is overwritten.
    Never raises."""
    try:
        import final_fix_round as _ffr  # noqa: PLC0415 -- same directory
        if _ffr.second_review_mode(dict(env)) == "full":
            return None
        episode = str(request.get("episode") or "")
        import nalu_qa_common as _qa  # noqa: PLC0415
        assembly = Path(_qa.QaPaths(episode).assembly)
        fix = json.loads((assembly / "final_qa" / _ffr.RECORD_NAME).read_text(encoding="utf-8"))
        first_sha = (fix.get("first_review") or {}).get("final_video_sha256")
        if fix.get("status") not in ("S7_RERUN", "S6_REDO_PENDING") or not first_sha \
                or first_sha == (request.get("media") or {}).get("sha256"):
            return None
        timeline = json.loads((assembly / f"{episode}_release_timeline.json").read_text(encoding="utf-8"))
        scope = _ffr.second_review_scope(fix, timeline.get("segments") or [], duration, environ=dict(env))
        if not scope:
            return None
        first_path = out.with_name(FIRST_RECORD_NAME)
        try:
            prior = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}
        except ValueError:
            prior = {}
        if prior.get("final_video_sha256") == first_sha and prior.get("status") == "OK":
            shutil.copy2(str(out), str(first_path))
        try:
            first = json.loads(first_path.read_text(encoding="utf-8")) if first_path.is_file() else {}
        except ValueError:
            first = {}
        if first.get("final_video_sha256") != first_sha:
            first = {}
        return scope, first
    except BaseException:  # noqa: BLE001 -- SystemExit from scope resolution included: whole-episode review
        return None


def summary_lines(record: dict[str, Any]) -> list[str]:
    """Short human lines (the reviewer prompt / logs); no key, no dialogue beyond the model's own notes."""
    if record.get("status") != "OK":
        return [f"Gemini 视频终审未运行或失败：{record.get('status')} {record.get('reason') or ''}".strip()]
    out = [f"Gemini 视频终审（{record.get('model')}，{record.get('cost_credits')} credits）："
           f"{len(record.get('findings') or [])} 条发现，{len(record.get('suspect_checks') or [])} 个本地可疑点复核"]
    focus = record.get("second_review_focus") or {}
    if focus:
        out.append(f"- 修片后二审只复查返工单元 {', '.join(str(u) for u in focus.get('units') or []) or '-'}"
                   f"（{focus.get('montage_seconds')} 秒拼接片段）+ 片尾"
                   + ("+ 全片声音" if focus.get("sound_full") else "")
                   + "；其余单元画面未变，沿用一审结论")
    parity = record.get("plan_parity") or {}
    if parity:
        out.append(f"- {parity.get('note')}" + (f"；NO: {', '.join(str(u) for u in parity.get('no_units') or [])}"
                                                 if parity.get("no_units") else ""))
    for f in (record.get("findings") or [])[:40]:
        out.append(f"- {f['id']} {f['item']}{(' [' + f['pass'] + ']') if f.get('pass') else ''} {f['start']}-{f['end']}s "
                   f"{f['severity']}: {f['description'][:80]}")
    for c in (record.get("suspect_checks") or [])[:30]:
        where = c["suspect"].get("at", c["suspect"].get("window"))
        out.append(f"- {c['id']} @ {where}: {c['decision']} {str(c.get('reason') or '')[:60]}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--request", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--model", default=None)
    ap.add_argument("--fps", type=float, default=None)
    ap.add_argument("--max-credits", type=float, default=None)
    ap.add_argument("--mode", choices=MODES, default=None)
    args = ap.parse_args(argv)
    record = run(request_path=args.request, out=args.out, model=args.model, fps=args.fps, max_credits=args.max_credits,
                 mode=args.mode)
    print(json.dumps({k: record.get(k) for k in ("status", "reason", "model", "fps", "cost_credits", "latency_s")}
                     | {"findings": len(record.get("findings") or [])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
