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


def reviewer_prompt(episode: str, requests: list[Path], process_id: str) -> str:
    try:
        contract = cp.contract_path().read_text(encoding="utf-8")
    except OSError:
        contract = ""
    rules = "\n\n".join(x for x in (contract_section(contract, "## 1. 绝对规则", "\n## "),
                                     contract_section(contract, "## 4. S3→S7", "\n## 5.")) if x)
    engine, _ = cp.roots()
    p = engine / ".qingshan-venv" / "bin" / "python"
    t = engine / "lines" / "nalu" / "runtime" / "tools"
    rows = "\n".join(f"- 请求 `{r}`\n  模板：`{p} {t}/vlm_review_protocol.py example-answers --request {r} --out {answers_path(r)}`\n"
                     f"  提交：`{p} {t}/vlm_review_protocol.py submit --request {r} --answers {answers_path(r)}`"
                     for r in requests)
    return f"""你是 NALU 短剧产线 {episode} 的审核者（独立线程，只做审核，不做生产）。下面每份审核请求都要答完并提交。
命令在 `{engine}` 下执行；下文规则里的 `$P` = `{p}`，`$T` = `{t}`，`$NALU_RUNTIME_ROOT` = `{cp.roots()[1]}`。

{rows}

做法（每份请求）：
1. 跑模板命令得到答案模板；读请求里的 questionnaire、items、expectations 与 references。
2. **实际打开每个媒体**再作答：图片直接打开看；视频先用 ffmpeg 抽帧拼联系表再看。参考图（身份、服装、场景、道具）也要打开对照。
3. 逐题作答：只用枚举值；每题 observation 写你真实看到的（≥ 20 字）；判 FAIL 必须带 defect；看不清不能当 PASS（UNCERTAIN）。
   `reviewer` 填 `claude-code-nalu-vlm`，`reviewed_at` 填当前 UTC 时间；审核者进程 id `{process_id}` 只用于记录。
4. 跑提交命令。退出码 2 = 答案格式不合格：按输出修正后再提交（最多 3 次）；0 = 全部通过；5 = 有 REJECT（如实即可，不要为了通过改答案）。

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


def run(episode: str, sid: str) -> int:
    st = cp.read_json(state_path(episode))
    if st.get("id") != sid:
        return 2
    env = cp.codex_env()
    exe = cp.codex_exe(env)
    d = state_dir(episode)
    stamp = sid.split("-", 1)[-1]
    pfile, log, last = d / f"review_{stamp}.prompt.md", d / f"review_{stamp}.jsonl", d / f"review_{stamp}.last.txt"
    pfile.write_text(reviewer_prompt(episode, [Path(r) for r in st["requests"]], f"codex-review-subthread-{sid}"),
                     encoding="utf-8")
    rc = None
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
    st = cp.read_json(state_path(episode))
    res = results(st)
    st.update(status="DONE", exit_code=rc, finished_at=datetime.now(timezone.utc).isoformat(), results=res,
              all_pass=bool(res) and all(r["status"] == "PASS" for r in res), log=str(log))
    cp.write_json(state_path(episode), st)
    cp.note(f"{episode} 审核子线程结束：" + "，".join(f"{Path(r['request']).name.replace('_request.json', '')} "
                                                     f"{r['status']}" for r in res))
    cp.spawn_follow_up_tick()
    return 0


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
