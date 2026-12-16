#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One-call final review: the whole cut (5 frames a second on time-stamped sheets) and its sound in one
/v1/responses request, answered in the final_audience_review answer format.

The default final review since 2026-12-16 (line owner).  ``quality.final_review_model`` (qingshan.json):
``gpt-6.3-astra`` (default, this tool) | ``gpt-6.1-sol`` (a series goes back to Gemini's passes + the Codex reviewer).
One try per cut: any failure here leaves a FAILED record and codex_production.launch_reviewer runs that older review
for the same request (the Codex reviewer alone where NALU_GEMINI_REVIEW=off), so a line never waits on it.

What the HopsAPI route does (measured 2026-12-16):
* /v1/chat/completions drops video and audio WITHOUT an error -- never send media there;
* /v1/responses takes images and ``input_audio`` with a data-URL ``audio_url``; video input is refused (400);
* only some upstream channels take audio, and the start of the prompt decides the channel: a refused request costs
  nothing, and another leading id reaches another channel.  Hence the numbered first line and the retries.  When no
  channel takes pictures + sound together, the sound is heard in its own small call and its notes go with the frames.
When HopsAPI opens native video input, :func:`picture_parts` and :func:`sound_part` are the only places to change.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import signal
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

import direct_llm  # noqa: E402
import final_audience_review as far  # noqa: E402

TOOL_ID = "final_direct_review.v1"
MODELS = ("gpt-6.3-astra",)
FPS, TILE_W, COLS, ROWS = 5.0, 240, 6, 3
AUDIO_TRIES, LISTEN_TRIES = 6, 12
MAX_OUTPUT_TOKENS = 40000
HTTP_TIMEOUT_S = 900          # no byte for this long
REPLY_DEADLINE_S = 1500       # one whole reply, however slowly it trickles in
TOTAL_DEADLINE_S = 3600       # the whole tool: after this the older review takes over

Post = Callable[[str, bytes, dict[str, str], float], tuple[int, bytes]]

LISTEN_PROMPT = """你在听一集短剧的完整成片声音（从 0 秒开始，没有画面）。只写你亲耳听到的，听不清就写听不清，不要猜剧情。只输出一个 JSON 对象：
{"heard": true|false, "lines": [{"start": 秒, "end": 秒, "voice": "同一把嗓子用同一个编号，如 M1/F1", "text": "逐字台词", "tail": "ok|cut|tight"}],
 "voices": [{"id": "M1", "sex": "male|female|unclear", "age": "大概年龄", "note": "音色；前后像不像同一个人"}],
 "music": [{"start": 秒, "end": 秒, "note": "风格、起止是否生硬、有没有断、是否盖住对白"}],
 "problems": [{"at": 秒, "severity": "P1|P2|P3", "issue": "尾音被切、爆音、音量跳变、多余人声、嗓子变了等"}]}"""


def review_prompt(step3: str, *, sound: str) -> str:
    """The engine's own reviewer instructions (``step3``: codex_production.reviewer_prompt's step 3) around the
    media that travels with the request."""
    heard = {"audio": "成片的声音附在最后，自己从头听到尾（台词、每个角色的嗓子前后是不是同一个人、配乐、音效、尾音）。",
             "notes": "声音由专门听音轨的审核者从头听过，笔记附在最后（个别时间可能偏 1–2 秒）：对照画面、字幕和角色判断谁在说话、"
                      "嗓子有没有变、念的和字幕对不对，它列出的问题核对后写进 problems。"}[sound]
    items = "、".join(_kinds())
    return f"""你是 NALU 短剧的**独立终审审核者**（观众视角），不是生产者。你只看成片和审核请求，不看、不信任何生产记录里的结论。

1. 审核请求 request.json 附在后面：`reviewer_contract`、`viewing_passes_required`、`shots`、`dimension_questions`、
   `subjective_checks_required`、`answer_contract` 就是你要做的全部。
2. 成片已经直接附在这条消息里，不用也不能跑命令：
   - 画面：全片每秒 {FPS:g} 帧，按时间顺序排在带时间戳的拼图里（黄字是成片秒数，从左到右、从上到下）。逐格看完，比较相邻两格：
     有没有东西凭空出现、消失、变样、着火、换手、多出一件或多出一个人，换镜头后同一个人的脸、胡须、衣服、帽子、伤还在不在。
   - 声音：{heard}
   - 上面的拼图加声音**就是**本审核规定的 `full_1x`、`muted`、`sound` 三种看法（请求里的「1x 播放」指的也是它）：拼图从头看到尾、
     声音从头听到尾，就把三项都写 `completed: true`，observation 写清实际看了、听了什么，各写各的。不要因为「不能连续播放原始
     MP4」写 false，那只会让整份答案作废（E14 2026-12-16）。真有一段没收到，才写 false 并说明是哪一段。
   - 时间写拼图上「第一次看到不对」的那一格。每一处看得见的穿帮单独写一条 problem；只写你确实看到、听到的。严重的放前面，同一个原因只写一次。
{step3}
   每条 problem 再给 `qa_item`：{items}，都不贴切写 `OTHER`（道具、站位、剧情、节奏类一律 `OTHER`）；
   再给 `viewer_notice`：`clear` = 普通观众第一次看、不暂停、不回放、也不知道剧本，当场就会觉得不对（换了一张脸、多出一个人）；
   `slight` = 要回放、一眼带过，或者只是和计划不同、画面自己说得通（观众没看过计划）。只有 `clear` 会花钱重拍，拿不准写 `slight`。
4. 只输出一个 JSON 对象：按 `answer_contract` 的完整答案。`reviewer`、`request_sha256`、`final_video_sha256` 由引擎填。
"""


def _kinds() -> list[str]:
    import final_fix_round as ffr  # noqa: PLC0415 -- the fix round's own item table
    return sorted(k for k, v in ffr.ITEM_KIND.items() if k.startswith("QA-") and ffr.fix_class(v) != ffr.RECORD)


def _ffmpeg() -> str:
    return str(far.require_ffmpeg())


def build_sheets(video: Path, work: Path) -> list[Path]:
    """The cut at FPS frames a second on JPEG sheets, every cell labelled with its time in the cut.  ``round=up``
    shows the frame that is on screen AT that time; ``round=down`` showed one up to 0.2 s later, which put a fault at
    a cut on the unit before it (E14 2026-12-16)."""
    from PIL import Image, ImageDraw, ImageFont  # noqa: PLC0415
    frames = work / "frames"
    frames.mkdir(parents=True, exist_ok=True)
    subprocess.run([_ffmpeg(), "-v", "error", "-y", "-i", str(video), "-vf",
                    f"fps={FPS:g}:round=up:start_time=0,scale={TILE_W}:-2", "-q:v", "3",
                    str(frames / "%05d.jpg")], check=True, capture_output=True, timeout=600)
    files = sorted(frames.glob("*.jpg"))
    if not files:
        raise RuntimeError("NO_FRAMES")
    try:
        font = ImageFont.load_default(20)
    except TypeError:   # Pillow < 10.1 has one size only
        font = ImageFont.load_default()
    out = []
    for first in range(0, len(files), COLS * ROWS):
        group = files[first:first + COLS * ROWS]
        with Image.open(group[0]) as probe:
            height = probe.height
        sheet = Image.new("RGB", (COLS * (TILE_W + 2), -(-len(group) // COLS) * (height + 24)), "black")
        draw = ImageDraw.Draw(sheet)
        for i, path in enumerate(group):
            x, y = (i % COLS) * (TILE_W + 2), (i // COLS) * (height + 24)
            with Image.open(path) as im:
                sheet.paste(im.convert("RGB"), (x, y + 24))
            draw.text((x + 4, y + 1), f"{(first + i) / FPS:.2f}s", fill="yellow", font=font)
        target = work / f"sheet_{first // (COLS * ROWS):03d}.jpg"
        sheet.save(target, format="JPEG", quality=82)
        out.append(target)
    return out


def build_audio(video: Path, work: Path) -> Path:
    out = work / "sound.mp3"
    subprocess.run([_ffmpeg(), "-v", "error", "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "24k",
                    str(out)], check=True, capture_output=True, timeout=300)
    return out


def _data_url(path: Path, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"


def _text(text: str) -> dict[str, Any]:
    return {"type": "input_text", "text": text}


def _image(path: Path) -> dict[str, Any]:
    return {"type": "input_image", "image_url": _data_url(path, "image/jpeg"), "detail": "high"}


def picture_parts(video: Path, work: Path) -> list[dict[str, Any]]:
    """The picture of the cut, as the provider takes it today: time-stamped sheets."""
    return [_text("成片拼图，按时间顺序："), *[_image(s) for s in build_sheets(video, work)]]


def sound_part(video: Path, work: Path) -> dict[str, Any]:
    return {"type": "input_audio", "audio_url": _data_url(build_audio(video, work), "audio/mpeg")}


def context_parts(episode: str, work: Path) -> list[dict[str, Any]]:
    """What the video-native review gets: identity cards, scene list, each unit's planned content ([] when absent)."""
    import gemini_review_passes as grp  # noqa: PLC0415
    ctx = grp.episode_context(episode)
    cards = [{k: c.get(k) for k in ("label", "gender", "age", "appearance", "wardrobe")} for c in ctx.get("cards") or []]
    if not (cards or ctx.get("scenes") or ctx.get("plan_units")):
        return []
    parts = [_text("对照资料（角色卡、分场表、逐单元计划）。计划里有、画面里没拍出来或拍反的，也写进 problems：\n" + _dumps(
        {"角色卡": cards, "分场表": ctx.get("scenes") or [], "逐单元计划": grp.plan_prompt_rows(ctx.get("plan_units") or [])}))]
    for i, card in enumerate(ctx.get("cards") or []):
        if card.get("image"):
            try:
                parts += [_text(f"身份卡图片：{card['label']}"),
                          _image(grp.card_jpeg(Path(card["image"]), work / f"card_{i}.jpg"))]
            except Exception:  # noqa: BLE001 -- a missing plate only leaves that card without a picture
                continue
    return parts


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def http_post(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
    """Streamed: a ten-minute answer would outlive a proxy's idle timeout."""
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 -- fixed https base
            began, chunks = time.time(), []
            while chunk := r.read1(1 << 16):
                chunks.append(chunk)
                if time.time() - began > REPLY_DEADLINE_S:
                    break   # an unfinished stream reads as no reply
            return r.status, b"".join(chunks)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except (OSError, urllib.error.URLError) as exc:
        return 0, str(exc).encode()


def read_stream(raw: bytes) -> tuple[str, dict[str, Any], str]:
    """(text, usage, final status) of a /v1/responses event stream."""
    text, usage, status = "", {}, ""
    for line in raw.decode("utf-8", "replace").splitlines():
        if not line.startswith("data:"):
            continue
        try:
            event = json.loads(line[5:])
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "response.output_text.delta":
            text += str(event.get("delta") or "")
        elif kind in ("response.completed", "response.incomplete", "response.failed"):
            row = event.get("response") or {}
            usage, status = row.get("usage") or {}, str(row.get("status") or kind.split(".")[-1])
    return text, usage, status


class Caller:
    """Sends one request and keeps every raw reply on disk before it is read."""

    def __init__(self, *, key: str, base_url: str, model: str, episode: str, raw_dir: Path, post: Post = http_post,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.key, self.base, self.model, self.episode = key, base_url.rstrip("/"), model, episode
        self.raw_dir, self.post, self.sleep = raw_dir, post, sleep
        self.calls: list[dict[str, Any]] = []

    def ask(self, parts: list[dict[str, Any]], tag: str) -> str | None:
        n = len(self.calls)
        content = [_text(f"审核编号 {self.episode}-{int(time.time() * 1000)}-{n}"), *parts]
        body = json.dumps({"model": self.model, "reasoning": {"effort": "medium"}, "stream": True,
                           "max_output_tokens": MAX_OUTPUT_TOKENS,
                           "input": [{"role": "user", "content": content}]}, ensure_ascii=False).encode()
        began = time.time()
        http, raw = self.post(f"{self.base}/responses", body, {"Authorization": f"Bearer {self.key}",
                                                               "Content-Type": "application/json"}, HTTP_TIMEOUT_S)
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        (self.raw_dir / f"{n:02d}_{tag}.raw").write_bytes(raw)
        text, usage, status = read_stream(raw) if http == 200 else ("", {}, "")
        tin, tout = int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
        cached = int((usage.get("input_tokens_details") or {}).get("cached_tokens") or 0)
        credits = direct_llm.credits_for(self.model, tin, cached, tout)
        self.calls.append({"tag": tag, "http_status": http, "status": status, "secs": round(time.time() - began, 1),
                           "input_tokens": tin, "cached_tokens": cached, "output_tokens": tout, "credits": credits})
        if credits:
            import llm_spend  # noqa: PLC0415
            llm_spend.record_call(model=self.model, credits=credits, tool=TOOL_ID, category="llm_review",
                                  episode=self.episode, usage={"prompt_tokens": tin, "cached_tokens": cached,
                                                               "completion_tokens": tout})
        return text if http == 200 and status == "completed" and text.strip() else None

    def ask_again(self, parts: list[dict[str, Any]], tag: str, tries: int) -> str | None:
        """Retry only what cost nothing (refused / dropped before an answer); a paid but unusable reply ends it."""
        for attempt in range(tries):
            text = self.ask(parts, tag)
            if text is not None or self.calls[-1]["credits"]:
                return text
            if self.calls[-1]["http_status"] in (0, 429, 500, 502, 503, 504):
                self.sleep(min(30, 5 * (attempt + 1)))
        return None


def normalise(answers: dict[str, Any], request: dict[str, Any], request_sha: str, *, model: str,
              process_id: str) -> dict[str, Any]:
    """Engine-filled fields, and event rows put on the shot their own time falls in (the model counts visible cuts,
    the request counts measured shots); an event that is too short or outside the film is dropped."""
    shots = request.get("shots") or []
    events = []
    for row in answers.get("events") or []:
        t = row.get("t") if isinstance(row, dict) else None
        if not isinstance(t, (int, float)) or isinstance(t, bool) or len(str(row.get("what") or "").strip()) < 8:
            continue
        shot = next((s for s in shots if float(s["start_seconds"]) <= float(t) <= float(s["end_seconds"])), None)
        if shot:
            events.append({**row, "shot_index": int(shot["shot_index"])})
    problems = []
    for row in answers.get("problems") or []:
        t = row.get("at_seconds") if isinstance(row, dict) else None
        shot = next((s for s in shots if isinstance(t, (int, float)) and not isinstance(t, bool)
                     and float(s["start_seconds"]) <= float(t) <= float(s["end_seconds"])), None)
        problems.append({**row, "shot_index": int(shot["shot_index"])} if shot else row)
    return {**answers, "schema": far.ANSWERS_SCHEMA, "request_sha256": request_sha, "events": events,
            "problems": problems, "final_video_sha256": str((request.get("media") or {}).get("sha256") or ""),
            "reviewer": {"agent_id": far.REVIEWER_AGENT_ID, "role": far.REVIEWER_ROLE, "model": f"hopsapi/{model}",
                         "process_id": process_id,
                         "reviewed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}}


def review(*, request_path: Path, model: str, process_id: str, step3: str, caller: Caller, work: Path
           ) -> tuple[dict[str, Any] | None, str]:
    """(answers, reason): answers that pass the submit validator, or None and why."""
    request = json.loads(request_path.read_text(encoding="utf-8"))
    request_sha, video = far._sha(request_path), Path(str((request.get("media") or {}).get("path") or ""))
    if not video.is_file() or far._sha(video) != (request.get("media") or {}).get("sha256"):
        return None, "VIDEO_NOT_THE_REQUESTED_ONE"
    asr_path = Path(str(((request.get("evidence") or {}).get("asr") or {}).get("path") or ""))
    asr = far.read_json(asr_path, []) if asr_path.is_file() else []
    audio = sound_part(video, work)
    body = [_text("审核请求 request.json：\n" + _dumps(request)), _text("evidence.asr：\n" + _dumps(asr)),
            *context_parts(str(request.get("episode") or ""), work), *picture_parts(video, work)]
    text = caller.ask_again([_text(review_prompt(step3, sound="audio")), *body, audio], "review_av", AUDIO_TRIES)
    if text is None and not any(c["credits"] for c in caller.calls):
        notes = caller.ask_again([_text(LISTEN_PROMPT), audio], "listen", LISTEN_TRIES)
        if notes is None or (direct_llm.parse_json_object(notes) or {}).get("heard") is not True:
            return None, "SOUND_NOT_HEARD"   # never pass a cut nobody listened to
        text = caller.ask_again([_text(review_prompt(step3, sound="notes")), *body, _text("听音笔记：\n" + notes)],
                                "review_notes", 2)
    if text is None:
        return None, "NO_COMPLETE_REPLY"
    answers = direct_llm.parse_json_object(text)
    if answers is None:
        return None, "UNPARSEABLE_REPLY"
    answers = normalise(answers, request, request_sha, model=model, process_id=process_id)
    failures, _ = far._validate_answers(request, request_sha, answers)
    return (None, "INVALID:" + ";".join(failures[:8])) if failures else (answers, "OK")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--request", type=Path, required=True)
    ap.add_argument("--answers", type=Path, required=True)
    ap.add_argument("--record", type=Path, required=True)
    ap.add_argument("--step3", type=Path, required=True, help="the engine reviewer instructions, step 3")
    ap.add_argument("--process-id", required=True)
    ap.add_argument("--model", choices=MODELS, default=MODELS[0])
    ap.add_argument("--submit", action="store_true", help="hand valid answers to final_audience_review.py submit")
    args = ap.parse_args(argv)
    record: dict[str, Any] = {"schema": "nalu.final_direct_review.v1", "model": args.model, "process_id": args.process_id,
                              "status": "FAILED"}
    began, calls, code = time.time(), [], 4

    def too_long(*_: Any) -> None:
        raise TimeoutError("TOTAL_DEADLINE")
    signal.signal(signal.SIGALRM, too_long)
    signal.alarm(TOTAL_DEADLINE_S)
    try:
        record["request_sha256"] = far._sha(args.request)
        episode = str(json.loads(args.request.read_text(encoding="utf-8")).get("episode") or "")
        import gemini_video_review as gvr  # noqa: PLC0415 -- the line's one HopsAPI key resolver
        key, _source = gvr.resolve_key()
        if not key:
            raise RuntimeError("NO_HOPSAPI_KEY")
        caller = Caller(key=key, base_url=os.environ.get("HOPSAPI_BASE_URL") or gvr.DEFAULT_BASE_URL, model=args.model,
                        episode=episode, raw_dir=args.record.with_suffix("").with_name(args.record.stem + "_raw"))
        calls = caller.calls
        with tempfile.TemporaryDirectory(prefix="nalu_direct_review_") as tmp:
            answers, reason = review(request_path=args.request, model=args.model, process_id=args.process_id,
                                     step3=args.step3.read_text(encoding="utf-8"), caller=caller, work=Path(tmp))
        record["reason"] = reason
        if answers is not None:
            far._atomic_json(args.answers, answers)
            record.update(status="ANSWERED", problems=len(answers.get("problems") or []))
            code = 0
            if args.submit:
                code = subprocess.run([sys.executable, str(Path(far.__file__).resolve()), "submit", "--episode", episode,
                                       "--request", str(args.request), "--answers", str(args.answers)],
                                      capture_output=True, timeout=900, check=False).returncode
                record.update(submit_exit=code, status="SUBMITTED" if code in (0, 3) else "FAILED")
    except Exception as exc:  # noqa: BLE001 -- recorded; the default review takes over
        record["reason"] = re.sub(r"sk-[A-Za-z0-9_-]+", "sk-***", f"{type(exc).__name__}:{exc}")[:300]
    signal.alarm(0)
    record.update(calls=calls, cost_credits=round(sum(c["credits"] for c in calls), 4), secs=round(time.time() - began, 1))
    far._atomic_json(args.record, record)
    print(json.dumps({k: record.get(k) for k in ("status", "reason", "submit_exit", "cost_credits", "secs")},
                     ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
