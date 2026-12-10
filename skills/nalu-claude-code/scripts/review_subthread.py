#!/usr/bin/env python3
"""Image / frame reviews in a short separate Codex thread, not in the producer's (owner 2026-12-02, cost item 3).

Every vlm_review_protocol request (S3 identity, Q1 keyframe, start_frame, action_role, post_gen_plot, video Q2) used to
be answered inside the producer's Codex thread: each image and contact sheet it opened stayed in that thread and was
re-sent on every later model step of the episode.  The independent final review already runs as its own short
``codex exec`` for 8-9 credits; the per-stage reviews now do the same:

  review_subthread.py start --episode E07 --request <…_request.json> [--request …] [--rerun S6 S7]
      starts ONE detached reviewer thread (gpt-6.1-sol, a fresh thread, the same reviewer contract §4 / §1) for all the
      requests of this stop and returns at once.  The producer then reports WAITING_REMOTE and ends its turn.
  review_subthread.py status --episode E07

The system tick follows it (codex_production.review_subthread_step): while it runs the tick stays quiet; when every
request was submitted with every item PASS and ``--rerun`` was given, the tick re-runs ``paid_stage.sh <EP> FROM UNTIL``
itself (nothing for the producer to judge); otherwise it resumes the producer with the per-request result (REJECT
items, validation failures) so it redoes / records orders under §4 / §5 as before.

Direct mode (owner 2026-12-10, Codex cost cut 「都ok」 item 1): the still-image requests -- keyframe, start_frame,
action_role (``NALU_REVIEW_DIRECT_KINDS``) -- are answered by ONE direct gpt-6.1-sol call each (vlm_direct_review.py:
same rules, request, template and JPEG previews; the engine fills request_sha256 / reviewer / timestamps; the
protocol's own validator, up to two repair turns), then submitted here exactly as the thread would.  A request the
direct call cannot answer (HTTP error, still invalid after the repairs, video media) falls back to the thread below.
Video Q2 / post_gen_plot stay on the thread (direct calls were stricter there; measured separately).
``NALU_REVIEW_DIRECT=off`` restores the thread for everything.

Honesty is the protocol's own (reviewer id, sha binding, enumerated answers, >= 20-char observations); the reviewer
thread may write only its answers files and temporary files.  Its tokens are logged under
``claude_code/<EP>/review_subthreads/`` (counted by llm_spend.py).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import codex_production as cp  # noqa: E402

MODEL = "gpt-6.1-sol"
DIRNAME = "review_subthreads"
TIMEOUT_S = 75 * 60
RESULT_RE = re.compile(r"REVIEW_SUBTHREAD_DONE")


def state_dir(episode: str) -> Path:
    d = cp.run_dir(episode) / DIRNAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def state_path(episode: str) -> Path:
    return state_dir(episode) / "state.json"


def _sha(path: Path) -> str:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return ""


def submitted_path(request: Path) -> Path:
    return Path(request).with_name(Path(request).name.replace("_request.json", "_submitted.json"))


def answers_path(request: Path) -> Path:
    return Path(request).with_name(Path(request).name.replace("_request.json", "_answers.json"))


def contract_section(text: str, start: str, stop: str) -> str:
    i = text.find(start)
    if i < 0:
        return ""
    j = text.find(stop, i + len(start))
    return text[i:j if j > 0 else None].strip()


def review_rules() -> str:
    """The production contract's review rules (§1 absolute rules, §4 S3->S7) every reviewer gets."""
    try:
        contract = cp.contract_path().read_text(encoding="utf-8")
    except OSError:
        contract = ""
    return "\n\n".join(x for x in (contract_section(contract, "## 1. 绝对规则", "\n## "),
                                   contract_section(contract, "## 4. S3→S7", "\n## 5.")) if x)


def reviewer_prompt(episode: str, requests: list[Path], process_id: str,
                    previews: dict[str, str] | None = None, batches: dict[str, dict[str, Any]] | None = None,
                    max_edge: int = 1024) -> str:
    """``requests``: the files this thread answers.  ``batches``: {sub-request: {full, answers, out}} for a request
    split into item batches -- validated with ``submit --no-materialise`` here, merged and submitted by the runner.
    ``previews``: {original image: JPEG preview} -- the reviewer opens the previews (HTTP 413, L03 2026-12-08)."""
    rules = review_rules()
    engine, _ = cp.roots()
    p = engine / ".qingshan-venv" / "bin" / "python"
    t = engine / "lines" / "nalu" / "runtime" / "tools"
    batches = batches or {}

    def _row(r: Path) -> str:
        b = batches.get(str(r))
        if not b:
            return (f"- 请求 `{r}`\n  模板：`{p} {t}/vlm_review_protocol.py example-answers --request {r} --out {answers_path(r)}`\n"
                    f"  提交：`{p} {t}/vlm_review_protocol.py submit --request {r} --answers {answers_path(r)}`")
        return (f"- 分批请求 `{r}`（`{Path(b['full']).name}` 的一部分条目，只答这些条目）\n"
                f"  模板：`{p} {t}/vlm_review_protocol.py example-answers --request {r} --out {b['answers']}`\n"
                f"  校验：`{p} {t}/vlm_review_protocol.py submit --request {r} --answers {b['answers']} --no-materialise --out {b['out']}`"
                f"（这是分批校验，不是最终提交；合并和正式提交由引擎做）")
    rows = "\n".join(_row(r) for r in requests)
    media = ""
    if previews:
        table = "\n".join(f"  - `{orig}` → `{prev}`" for orig, prev in previews.items())
        media = (f"\n看图规则（图片太大会让模型请求 HTTP 413 失败）：每张图片都打开下表右边的 JPEG 预览（长边 ≤ {max_edge}），"
                 "不要打开左边的原图；答案里的 media_reviewed 仍写请求里的原路径（预览与原图是同一张图，引擎按原图 sha 绑定）。"
                 f"视频抽帧拼的联系表也要存成 JPEG、长边 ≤ {max_edge}、每张不超过 12 帧。\n{table}\n")
    return f"""你是 NALU 短剧产线 {episode} 的审核者（独立线程，只做审核，不做生产）。下面每份审核请求都要答完并提交。
命令在 `{engine}` 下执行；下文规则里的 `$P` = `{p}`，`$T` = `{t}`，`$NALU_RUNTIME_ROOT` = `{cp.roots()[1]}`。

{rows}
{media}
做法（每份请求）：
1. 跑模板命令得到答案模板；读请求里的 questionnaire、items、expectations 与 references。
2. **实际打开每个媒体**再作答：图片打开它的 JPEG 预览看（见上表；没有预览的才开原图）；视频先用 ffmpeg 抽帧拼联系表（JPEG）再看。参考图（身份、服装、场景、道具）也要打开对照。
3. 逐题作答：只用枚举值；每题 observation 写你真实看到的（≥ 20 字）；判 FAIL 必须带 defect；看不清不能当 PASS（UNCERTAIN）。
   `reviewer` 填 `claude-code-nalu-vlm`，`reviewed_at` 填当前 UTC 时间；审核者进程 id `{process_id}` 只用于记录。
4. 跑提交（或分批校验）命令。退出码 2 = 答案格式不合格：按输出修正后再提交（最多 3 次）；0 = 全部通过；5 = 有 REJECT（如实即可，不要为了通过改答案）。

规则：
- 只允许写各请求的 `*_answers.json` 和你在 `$TMPDIR` 下的临时文件；不跑 paid_stage.sh / nalu_pipeline.py，不改剧本、合同、订单、引擎或任何其它文件，不读任何密钥文件。
- 不重做、不记单、不判断要不要接受——这些是生产线程的事；你只如实审核。
- 下面是生产合同里与审核有关的规则（审核标准照此执行；其中「重做 / 记单 / 重跑」的步骤不归你做）：

{rules}

最后一行输出：`REVIEW_SUBTHREAD_DONE`
"""


def _alive(pid: Any) -> bool:
    return cp.alive(pid if isinstance(pid, int) else None)


def start(episode: str, requests: list[Path], rerun: list[str] | None) -> dict[str, Any]:
    episode = episode.upper()
    reqs = [Path(r).expanduser().resolve() for r in requests]
    missing = [str(r) for r in reqs if not r.is_file() or not r.name.endswith("_request.json")]
    if missing:
        return {"status": "REFUSED", "reason": "REQUEST_NOT_FOUND", "requests": missing}
    if rerun and (len(rerun) != 2 or not all(re.fullmatch(r"S[1-8]", s) for s in rerun)):
        return {"status": "REFUSED", "reason": f"RERUN_RANGE:{rerun}"}
    st = cp.read_json(state_path(episode))
    if st.get("status") == "RUNNING" and _alive(st.get("pid")):
        return {"status": "ALREADY_RUNNING", "pid": st.get("pid"), "requests": st.get("requests")}
    env = cp.codex_env()
    exe = cp.codex_exe(env)
    if not exe or env is None:
        return {"status": "REFUSED", "reason": "CODEX_OR_PROVIDER_MISSING"}
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    sid = f"{episode}-{ts}"
    state = {"schema": "nalu.review_subthread.v1", "id": sid, "episode": episode, "status": "RUNNING",
             "requests": [str(r) for r in reqs], "request_sha256": {str(r): _sha(r) for r in reqs},
             "rerun": rerun or None, "started_at": datetime.now(timezone.utc).isoformat(),
             "producer_log": (cp.read_json(cp.run_dir(episode) / "session.json")).get("log"), "model": MODEL}
    cp.write_json(state_path(episode), state)
    proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "_run", "--episode", episode, "--id", sid],
                            cwd=str(cp.roots()[0]), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, env=env, start_new_session=True)
    state["pid"] = proc.pid
    cp.write_json(state_path(episode), state)
    cp.note(f"{episode} 审核子线程启动（{len(reqs)} 份请求，{MODEL}，pid {proc.pid}）")
    return {"status": "STARTED", "pid": proc.pid, "requests": len(reqs), "rerun": rerun or None,
            "next": "report NALU_STATUS WAITING_REMOTE now and end the turn; the system tick follows the review"}


def results(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Per request: was THIS request (same sha) submitted, validation, verdict counts, REJECT items (short)."""
    out = []
    for r in state.get("requests") or []:
        sub = cp.read_json(submitted_path(Path(r)))
        row: dict[str, Any] = {"request": r}
        if not sub or sub.get("request_sha256") != (state.get("request_sha256") or {}).get(r):
            row["status"] = "NOT_SUBMITTED"
        else:
            val = (sub.get("validation") or {}).get("status")
            counts = sub.get("verdict_counts") or {}
            mat = (sub.get("materialisation") or {}).get("status") if isinstance(sub.get("materialisation"),
                                                                                  dict) else None
            row.update(kind=sub.get("kind"), validation=val, verdict_counts=counts, materialisation=mat)
            row["status"] = ("INVALID" if val != "PASS" else "MATERIALISATION_ERROR"
                             if mat == "MATERIALISATION_ERROR" else "REJECT" if counts.get("REJECT") else "PASS")
            row["rejects"] = [{"item": i.get("item_id"), "defects": [str(d.get("code") or d.get("defect") or d)[:80]
                                                                     for d in (i.get("defects") or [])][:3]}
                              for i in sub.get("items") or [] if i.get("verdict") == "REJECT"][:12]
        out.append(row)
    return out


#: review media sizes, tried in order: an HTTP 413 (payload too large) retries the failed part one level smaller and in
#: half-size batches (L03 E01 2026-12-08: 12 characters x 3 plates = 36 PNGs, 117 MB, refused twice)
PREVIEW_LEVELS: tuple[tuple[int, int], ...] = ((1024, 85), (768, 75), (512, 70))
#: preview bytes one reviewer thread may open (the thread re-sends every opened image on each later model step)
BATCH_IMAGE_BYTES = 8_000_000
MAX_ITEMS_PER_BATCH = 12
#: a video is reviewed through the reviewer's own contact sheets: counted at this size
EST_VIDEO_BYTES = 400_000
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
TOO_LARGE_RE = re.compile(r"payload too large|request entity too large|request too large|(?:http|status|code)[\s:=\"]*413\b", re.I)


def image_paths(node: Any) -> list[str]:
    """Every existing image file named anywhere in a request (items, media, references), in order, unique."""
    out: list[str] = []

    def walk(v: Any) -> None:
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, str) and v.lower().endswith(IMAGE_SUFFIXES) and v not in out:
            try:
                if Path(v).is_file():
                    out.append(v)
            except OSError:
                pass
    walk(node)
    return out


def make_preview(src: Path, dst: Path, max_edge: int, quality: int) -> bool:
    """A JPEG copy of ``src`` with its long edge <= max_edge (never enlarged).  Pillow, else ffmpeg."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        from PIL import Image  # noqa: PLC0415
        with Image.open(src) as im:
            im = im.convert("RGB")
            im.thumbnail((max_edge, max_edge), Image.LANCZOS)
            im.save(dst, "JPEG", quality=quality, optimize=True)
        return dst.is_file()
    except Exception:  # noqa: BLE001 - fall back to ffmpeg
        pass
    qv = max(2, min(31, round((100 - quality) / 5)))
    try:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vf",
                        f"scale='min(iw,{max_edge})':'min(ih,{max_edge})':force_original_aspect_ratio=decrease",
                        "-q:v", str(qv), str(dst)], check=True, timeout=120,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:  # noqa: BLE001
        return False
    return dst.is_file()


def preview_map(paths: list[str], out_dir: Path, level: int) -> dict[str, str]:
    edge, quality = PREVIEW_LEVELS[level]
    out: dict[str, str] = {}
    for src in paths:
        h = hashlib.sha256(src.encode("utf-8")).hexdigest()[:10]
        dst = out_dir / f"L{edge}" / f"{Path(src).stem[:60]}_{h}.jpg"
        if dst.is_file() or make_preview(Path(src), dst, edge, quality):
            out[src] = str(dst)
    return out


def _item_bytes(item: dict[str, Any], previews: dict[str, str]) -> int:
    total = 0
    for src in image_paths(item):
        try:
            total += Path(previews.get(src) or src).stat().st_size
        except OSError:
            pass
    for media in item.get("media") or []:
        if isinstance(media, dict) and (str(media.get("media_type") or "").upper() == "VIDEO"
                                        or str(media.get("path") or "").lower().endswith((".mp4", ".mov"))):
            total += EST_VIDEO_BYTES
    return total


def split_items(items: list[dict[str, Any]], previews: dict[str, str], budget: int,
                max_items: int = MAX_ITEMS_PER_BATCH) -> list[list[str]]:
    """Item ids in request order, greedily packed into batches of <= budget preview bytes and <= max_items."""
    batches: list[list[str]] = []
    cur: list[str] = []
    size = 0
    for item in items:
        b = _item_bytes(item, previews)
        if cur and (size + b > budget or len(cur) >= max_items):
            batches.append(cur)
            cur, size = [], 0
        cur.append(str(item["item_id"]))
        size += b
    if cur:
        batches.append(cur)
    return batches


def write_sub_request(full: Path, item_ids: list[str], out_dir: Path, tag: str) -> Path:
    req = cp.read_json(full)
    keep = set(item_ids)
    req["items"] = [i for i in req.get("items") or [] if str(i.get("item_id")) in keep]
    if "item_count" in req:
        req["item_count"] = len(req["items"])
    req["batch_of"] = {"request": str(full), "request_sha256": _sha(full), "item_ids": item_ids}
    out = out_dir / f"{full.name.replace('_request.json', '')}.{tag}_request.json"
    cp.write_json(out, req)
    return out


def merge_and_submit(full: Path, parts: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge the validated batch answers of one request into its answers file and submit it (engine-side)."""
    req = cp.read_json(full)
    rows: dict[str, Any] = {}
    head: dict[str, Any] = {}
    stamps = []
    for part in parts:
        a = cp.read_json(Path(part["answers"]))
        head = head or {k: v for k, v in a.items() if k != "items"}
        stamps.append(str(a.get("reviewed_at") or ""))
        for row in a.get("items") or []:
            rows[str(row.get("item_id"))] = row
    order = [str(i.get("item_id")) for i in req.get("items") or []]
    missing = [i for i in order if i not in rows]
    if missing:
        return {"status": "MERGE_INCOMPLETE", "missing": missing[:12]}
    merged = {**head, "request_path": str(full), "request_sha256": _sha(full),
              "reviewed_at": max(stamps) if stamps else head.get("reviewed_at"),
              "items": [rows[i] for i in order],
              "merged_from_batches": [str(part["request"]) for part in parts]}
    cp.write_json(answers_path(full), merged)
    engine, _ = cp.roots()
    py = engine / ".qingshan-venv" / "bin" / "python"
    tool = engine / "lines" / "nalu" / "runtime" / "tools" / "vlm_review_protocol.py"
    r = subprocess.run([str(py if py.is_file() else sys.executable), str(tool), "submit", "--request", str(full),
                        "--answers", str(answers_path(full))], cwd=str(engine), capture_output=True, text=True,
                       timeout=1800)
    return {"status": "SUBMITTED" if r.returncode in (0, 5) else "SUBMIT_FAILED", "exit_code": r.returncode,
            "tail": (r.stdout or r.stderr)[-400:]}


def _unit_done(unit: dict[str, Any]) -> bool:
    if unit.get("batch"):
        sub = cp.read_json(Path(unit["out"]))
        return ((sub.get("validation") or {}).get("status") == "PASS"
                and sub.get("request_sha256") == _sha(Path(unit["request"])))
    sub = cp.read_json(submitted_path(Path(unit["request"])))
    return bool(sub) and sub.get("request_sha256") == _sha(Path(unit["request"]))


def plan_units(full: Path, item_ids: list[str] | None, work: Path, level: int, budget: int,
               counter: list[int], max_items: int = MAX_ITEMS_PER_BATCH) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Units (one request file each) for ``full`` (or only ``item_ids`` of it) at preview ``level``."""
    req = cp.read_json(full)
    items = [i for i in req.get("items") or [] if item_ids is None or str(i.get("item_id")) in set(item_ids)]
    previews = preview_map(image_paths(req if item_ids is None else {"items": items, "refs": {
        k: v for k, v in req.items() if k != "items"}}), work, level)
    groups = split_items(items, previews, budget, max_items)
    if item_ids is None and len(groups) <= 1:
        return [{"request": str(full), "full": str(full), "batch": False, "level": level,
                 "item_ids": [str(i.get("item_id")) for i in items]}], previews
    units = []
    for ids in groups:
        counter[0] += 1
        sub = write_sub_request(full, ids, work, f"b{counter[0]:02d}")
        units.append({"request": str(sub), "full": str(full), "batch": True, "level": level, "item_ids": ids,
                      "answers": str(sub).replace("_request.json", "_answers.json"),
                      "out": str(sub).replace("_request.json", "_submitted.json")})
    return units, previews


def run_thread(episode: str, sid: str, units: list[dict[str, Any]], previews: dict[str, str], tag: str,
               env: dict[str, str] | None, exe: str | None) -> dict[str, Any]:
    d = state_dir(episode)
    stamp = sid.split("-", 1)[-1] + (f"_{tag}" if tag else "")
    pfile, log, last = d / f"review_{stamp}.prompt.md", d / f"review_{stamp}.jsonl", d / f"review_{stamp}.last.txt"
    level = max(int(u.get("level") or 0) for u in units)
    batches = {u["request"]: u for u in units if u.get("batch")}
    pfile.write_text(reviewer_prompt(episode, [Path(u["request"]) for u in units], f"codex-review-subthread-{sid}",
                                     previews=previews, batches=batches, max_edge=PREVIEW_LEVELS[level][0]),
                     encoding="utf-8")
    rc: Any = None
    if exe and env is not None:
        argv = [exe, "exec", "--json", "--dangerously-bypass-approvals-and-sandbox", "--skip-git-repo-check",
                "-m", MODEL, "-o", str(last), *cp.cache_relay_args(),
                # the repository AGENTS.md (deployment notes, ~9K tokens) is not the reviewer's: the prompt carries
                # the contract's review rules
                "-c", "project_doc_max_bytes=0", "-"]
        with open(log, "w", encoding="utf-8") as out, open(pfile, encoding="utf-8") as stdin:
            try:
                rc = subprocess.run(argv, cwd=str(cp.roots()[0]), stdout=out, stderr=subprocess.DEVNULL, stdin=stdin,
                                    env=env, timeout=TIMEOUT_S).returncode
            except subprocess.TimeoutExpired:
                rc = "TIMEOUT"
    return {"log": str(log), "exit_code": rc, "too_large": log_has_too_large_error(log)}


def log_has_too_large_error(log: Path) -> bool:
    """An HTTP 413 in the thread's own error events -- never in command output (the reviewer may cat a doc that
    mentions 413, L03 2026-12-08)."""
    try:
        lines = log.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return False
    for line in lines:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        item = ev.get("item") if isinstance(ev.get("item"), dict) else {}
        if ev.get("type") in ("error", "turn.failed") or item.get("type") == "error":
            if TOO_LARGE_RE.search(json.dumps(ev, ensure_ascii=False)):
                return True
    return False



# ------------------------------------------------------------------------------- direct mode (owner 2026-12-10)
DIRECT_ENV = "NALU_REVIEW_DIRECT"
DIRECT_KINDS_ENV = "NALU_REVIEW_DIRECT_KINDS"
DEFAULT_DIRECT_KINDS = ("keyframe", "start_frame", "action_role")
#: preview bytes of one direct call (base64 inflates them by 4/3); HTTP 413 halves it and shrinks the previews
DIRECT_BATCH_BYTES = 6_000_000
DIRECT_MAX_ITEMS = 8
DIRECT_TIMEOUT_S = 30 * 60


def direct_kinds() -> set[str]:
    if str(os.environ.get(DIRECT_ENV) or "").strip().lower() in ("0", "off", "false", "no"):
        return set()
    raw = os.environ.get(DIRECT_KINDS_ENV)
    kinds = [k.strip() for k in raw.split(",")] if raw is not None else list(DEFAULT_DIRECT_KINDS)
    # Video Q2 / post_gen_plot / identity stay on the thread (owner 2026-12-10); only still kinds may go direct
    return {k for k in kinds if k in DEFAULT_DIRECT_KINDS}


def _engine_tool(name: str) -> tuple[str, Path]:
    engine, _ = cp.roots()
    return cp._engine_python(engine), engine / "lines" / "nalu" / "runtime" / "tools" / name


def run_direct_unit(episode: str, unit: dict[str, Any], previews: dict[str, str], work: Path,
                    rules_file: Path) -> dict[str, Any]:
    """vlm_direct_review.py for one unit (a whole request or one item batch), then its submit: the whole request is
    submitted (materialised) here; a batch is only validated (``--no-materialise``), merged later."""
    py, tool = _engine_tool("vlm_direct_review.py")
    req = Path(unit["request"])
    answers = Path(unit["answers"]) if unit.get("batch") else answers_path(req)
    pmap = work / f"{req.name.replace('_request.json', '')}.previews.json"
    pmap.parent.mkdir(parents=True, exist_ok=True)
    pmap.write_text(json.dumps(previews, ensure_ascii=False), encoding="utf-8")
    engine, _ = cp.roots()
    try:
        done = subprocess.run([py, str(tool), "--request", str(req), "--answers", str(answers), "--previews",
                               str(pmap), "--rules", str(rules_file)], cwd=str(engine), capture_output=True,
                              text=True, timeout=DIRECT_TIMEOUT_S, env=cp._engine_env())
        out = json.loads((done.stdout or "").strip().splitlines()[-1])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as exc:
        return {"status": "ERROR", "error": type(exc).__name__}
    if not isinstance(out, dict):
        return {"status": "ERROR", "error": "UNREADABLE"}
    if out.get("status") != "VALID":
        return out
    py, vrp = _engine_tool("vlm_review_protocol.py")
    argv = [py, str(vrp), "submit", "--request", str(req), "--answers", str(answers)]
    if unit.get("batch"):
        argv += ["--no-materialise", "--out", str(unit["out"])]
    try:
        sub = subprocess.run(argv, cwd=str(engine), capture_output=True, text=True, timeout=1800,
                             env=cp._engine_env())
    except (OSError, subprocess.SubprocessError) as exc:
        return {**out, "status": "SUBMIT_FAILED", "error": type(exc).__name__}
    out["submit_exit_code"] = sub.returncode
    if sub.returncode not in (0, 5):
        out["status"] = "SUBMIT_FAILED"
        out["submit_tail"] = (sub.stdout or sub.stderr or "")[-400:]
    else:
        out["status"] = "SUBMITTED"
    return out


def run_direct(episode: str, full: Path, work: Path, counter: list[int], rules_file: Path) -> dict[str, Any]:
    """Answer one still-image request with direct calls (item batches by preview bytes; HTTP 413 -> smaller
    previews, half-size batches).  SUBMITTED, or a status that sends the request to the thread instead."""
    calls: list[dict[str, Any]] = []
    credits = 0.0
    pending: list[tuple[list[str] | None, int]] = [(None, 0)]
    parts: list[dict[str, Any]] = []
    whole_done = False
    while pending:
        ids, level = pending.pop(0)
        units, previews = plan_units(full, ids, work, level, DIRECT_BATCH_BYTES // (2 ** level), counter,
                                     max_items=DIRECT_MAX_ITEMS)
        for u in units:
            res = run_direct_unit(episode, u, {k: v for k, v in previews.items()
                                               if k in set(image_paths(cp.read_json(Path(u["request"]))))},
                                  work, rules_file)
            credits += float(res.get("credits") or 0)
            calls.append({"request": Path(u["request"]).name, "status": res.get("status"),
                          "credits": res.get("credits"), "level": level, "items": len(u["item_ids"]),
                          "first_try_valid": res.get("first_try_valid"),
                          "failures": (res.get("failures") or [])[:6]})
            if res.get("status") == "TOO_LARGE" and level + 1 < len(PREVIEW_LEVELS):
                pending.append((u["item_ids"], level + 1))
                continue
            if res.get("status") != "SUBMITTED":
                return {"status": "FALLBACK_TO_THREAD", "reason": res.get("status"), "calls": calls,
                        "credits": round(credits, 4)}
            if u.get("batch"):
                parts.append(u)
            else:
                whole_done = True
    if not whole_done:
        merged = merge_and_submit(full, parts)
        if merged.get("status") != "SUBMITTED":
            return {"status": "FALLBACK_TO_THREAD", "reason": merged.get("status"), "calls": calls,
                    "credits": round(credits, 4)}
    return {"status": "SUBMITTED", "calls": calls, "credits": round(credits, 4), "mode": "direct"}


def run(episode: str, sid: str) -> int:
    st = cp.read_json(state_path(episode))
    if st.get("id") != sid:
        return 2
    env = cp.codex_env()
    exe = cp.codex_exe(env)
    work = state_dir(episode) / f"media_{sid.split('-', 1)[-1]}"
    counter = [0]
    # 0. direct mode: the still-image requests, one sol call each (falls back to the thread on any failure)
    direct: dict[str, Any] = {}
    kinds = direct_kinds()
    thread_requests = list(st["requests"])
    if kinds:
        rules_file = work / "review_rules.md"
        rules_file.parent.mkdir(parents=True, exist_ok=True)
        rules_file.write_text("下面是生产合同里与审核有关的规则（审核标准照此执行；其中「重做 / 记单 / 重跑」的步骤不归你做）：\n\n"
                              + review_rules(), encoding="utf-8")
        for r in st["requests"]:
            if cp.read_json(Path(r)).get("kind") not in kinds:
                continue
            direct[r] = run_direct(episode, Path(r), work, counter, rules_file)
            if direct[r]["status"] == "SUBMITTED":
                thread_requests.remove(r)
        if direct:
            st = cp.read_json(state_path(episode))
            st["direct"] = direct
            cp.write_json(state_path(episode), st)
            cp.note(f"{episode} 审核直连（{direct_model_note()}）：" + "，".join(
                f"{Path(r).name.replace('_request.json', '')} {v['status']}（{v.get('credits')} cr）"
                for r, v in direct.items()))
    # 1. plan: every request at the first preview level; a request whose previews exceed one thread's budget is split
    #    into item batches (validated by the reviewer, merged + submitted here)
    queue: list[tuple[list[dict[str, Any]], dict[str, str]]] = []
    whole: list[dict[str, Any]] = []
    whole_previews: dict[str, str] = {}
    for r in thread_requests:
        units, previews = plan_units(Path(r), None, work, 0, BATCH_IMAGE_BYTES, counter)
        if len(units) == 1 and not units[0]["batch"]:
            whole += units
            whole_previews.update(previews)
        else:
            for u in units:
                queue.append(([u], {k: v for k, v in previews.items() if k in set(image_paths(cp.read_json(
                    Path(u["request"]))))}))
    if whole:  # requests that fit go together in one thread, as before
        queue.insert(0, (whole, whole_previews))
    threads: list[dict[str, Any]] = []
    parts: dict[str, list[dict[str, Any]]] = {}
    n = 0
    while queue and n < 24:
        units, previews = queue.pop(0)
        n += 1
        tag = "" if n == 1 and not queue and not threads else f"t{n:02d}"
        res = run_thread(episode, sid, units, previews, tag, env, exe)
        threads.append({**res, "units": [u["request"] for u in units], "level": units[0].get("level")})
        for u in units:
            if _unit_done(u):
                if u.get("batch"):
                    parts.setdefault(u["full"], []).append(u)
                continue
            level = int(u.get("level") or 0)
            if res["too_large"] and level + 1 < len(PREVIEW_LEVELS):
                # HTTP 413: the same items again, smaller previews and half-size batches
                more, prev = plan_units(Path(u["full"]), u["item_ids"], work, level + 1,
                                        BATCH_IMAGE_BYTES // (2 ** (level + 1)), counter)
                for m in more:  # item_ids given -> always batch units (validated here, merged below)
                    queue.append(([m], {k: v for k, v in prev.items()
                                        if k in set(image_paths(cp.read_json(Path(m["request"]))))}))
                cp.note(f"{episode} 审核子线程 HTTP 413：{Path(u['request']).name} 缩小到长边 "
                        f"{PREVIEW_LEVELS[level + 1][0]} 并分批重试")
    merged: dict[str, Any] = {}
    for full, done in parts.items():
        want = [str(i.get("item_id")) for i in cp.read_json(Path(full)).get("items") or []]
        have = {i for u in done for i in u["item_ids"]}
        if set(want) <= have:
            merged[full] = merge_and_submit(Path(full), done)
        else:
            merged[full] = {"status": "BATCHES_INCOMPLETE", "missing": sorted(set(want) - have)[:12]}
    st = cp.read_json(state_path(episode))
    res = results(st)
    last = threads[-1] if threads else {}
    st.update(status="DONE", exit_code=last.get("exit_code"), finished_at=datetime.now(timezone.utc).isoformat(),
              results=res, all_pass=bool(res) and all(r["status"] == "PASS" for r in res), log=last.get("log"),
              threads=threads, **({"batch_merge": merged} if merged else {}))
    cp.write_json(state_path(episode), st)
    cp.note(f"{episode} 审核子线程结束：" + "，".join(f"{Path(r['request']).name.replace('_request.json', '')} "
                                                     f"{r['status']}" for r in res))
    cp.spawn_follow_up_tick()
    return 0


def direct_model_note() -> str:
    m = str(os.environ.get("NALU_REVIEW_DIRECT_MODEL") or "gpt-6.1-sol")
    return m if m.endswith("-sol") else "gpt-6.1-sol"


def summary_message(st: dict[str, Any]) -> str:
    lines = ["审核子线程已经答完本次停点的审核请求（独立线程、gpt-6.1-sol，答案已提交，你不用再看图）：" if st.get("results")
             else "审核子线程结束但没有结果。"]
    for r in st.get("results") or []:
        lines.append(f"- {Path(r['request']).name}：{r['status']}"
                     + (f"，计数 {json.dumps(r.get('verdict_counts'), ensure_ascii=False)}" if r.get("verdict_counts") else "")
                     + ("；REJECT：" + "；".join(f"{x['item']}（{', '.join(x['defects'])}）" for x in r["rejects"])
                        if r.get("rejects") else ""))
    if any(r["status"] in ("NOT_SUBMITTED", "INVALID", "MATERIALISATION_ERROR") for r in st.get("results") or []) \
            or not st.get("results"):
        lines.append(f"没提交或不合格的请求：再跑一次 `python3 skills/nalu-claude-code/scripts/review_subthread.py start "
                     f"--episode {st.get('episode')} --request <请求> ...`，或按 §4 自己答（日志 {st.get('log')}）。")
    lines.append("其余按合同 §4/§5 继续：REJECT 的按规则受控重做一次或记默认接受订单，然后重跑该阶段。")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start")
    s.add_argument("--episode", required=True)
    s.add_argument("--request", action="append", required=True, type=Path)
    s.add_argument("--rerun", nargs=2, metavar=("FROM", "UNTIL"))
    r = sub.add_parser("_run")
    r.add_argument("--episode", required=True)
    r.add_argument("--id", required=True)
    t = sub.add_parser("status")
    t.add_argument("--episode", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "start":
        out = start(a.episode, a.request, a.rerun)
        print(json.dumps(out, ensure_ascii=False))
        return 0 if out["status"] in ("STARTED", "ALREADY_RUNNING") else 2
    if a.cmd == "_run":
        return run(a.episode.upper(), a.id)
    st = cp.read_json(state_path(a.episode.upper()))
    print(json.dumps({k: st.get(k) for k in ("id", "status", "pid", "requests", "rerun", "all_pass", "results")},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
