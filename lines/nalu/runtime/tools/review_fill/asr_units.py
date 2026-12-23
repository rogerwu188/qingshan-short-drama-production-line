#!/usr/bin/env python3
"""asr_units.py --videos <dir> --out <json> [--lang <code>]: local faster-whisper (small, cpu int8) transcript per unit mp4.

ASR_UNITS_EPISODE_LANGUAGE_V1 (device 10.1.101.23 E01 CODE_BLOCKER 2026-12-23): the transcript is taken in the
episode's dialogue language. Before this every video was transcribed as zh, so English units read back as Chinese
gibberish and the post_gen_plot reviewer rejected correct English dialogue. Order: --lang, else the episode brief's
dialogue_language (episode taken from --episode or the E<nn> in the videos path, runtime from NALU_RUNTIME_ROOT),
else qingshan.json project.language, else zh.
"""
import argparse, glob, json, os, re, sys
from pathlib import Path

_TOOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def _read_json(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def resolve_language(lang=None, videos="", episode="", runtime=None):
    """The dialogue language code to transcribe in (see the module doc for the order)."""
    if str(lang or "").strip():
        return str(lang).strip().lower()
    runtime = runtime if runtime is not None else os.environ.get("NALU_RUNTIME_ROOT", "")
    if runtime:
        ep = str(episode or "").strip()
        if not ep:
            hits = re.findall(r"(?<![A-Za-z0-9])(E\d{2,3})(?![0-9])", str(videos or ""))
            ep = hits[-1] if hits else ""
        if ep:
            got = str(_read_json(Path(runtime) / "briefs" / f"{ep}_PRODUCTION_BRIEF.json").get("dialogue_language") or "")
            if got.strip():
                return got.strip().lower()
        proj = _read_json(Path(runtime) / "qingshan.json").get("project")
        got = str(proj.get("language") or "") if isinstance(proj, dict) else ""
        if got.strip():
            return got.strip().lower()
    return "zh"


def whisper_code(language):
    """faster-whisper's code for a dialogue language (lang_profile when available)."""
    try:
        sys.path.append(_TOOLS)
        import lang_profile
        return lang_profile.profile(language).whisper or language
    except Exception:
        return language


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--videos", required=True); ap.add_argument("--out", required=True); ap.add_argument("--units", default="")
    ap.add_argument("--lang", default="", help="dialogue language (zh/en/es/ja/ko); default: the episode brief's")
    ap.add_argument("--episode", default="", help="episode id for the brief lookup; default: the E<nn> in --videos")
    a = ap.parse_args(argv)
    language = whisper_code(resolve_language(a.lang, a.videos, a.episode))
    try:  # low-memory boxes (nalu_lowmem): one heavy QA process at a time; never blocks the tool from running
        sys.path.append(_TOOLS)
        import nalu_lowmem; nalu_lowmem.hold_for_process("asr_units")
    except Exception:
        pass
    from faster_whisper import WhisperModel
    m = WhisperModel("small", device="cpu", compute_type="int8")
    vids = sorted(glob.glob(os.path.join(a.videos, "*.mp4")))
    if a.units: keep = set(a.units.split(",")); vids = [v for v in vids if os.path.basename(v)[:-4] in keep]
    out = json.load(open(a.out)) if os.path.exists(a.out) else {}
    # the transcript's language sits in a sidecar (readers iterate the units); transcripts from before
    # ASR_UNITS_EPISODE_LANGUAGE_V1 have none and were always zh
    side = a.out + ".lang"
    prior = (open(side).read().strip() if os.path.exists(side) else "zh") if out else language
    if prior != language:
        out = {}
    with open(side, "w") as fh:
        fh.write(language)
    for v in vids:
        uid = os.path.basename(v)[:-4]
        if uid in out: continue
        segs, _ = m.transcribe(v, language=language, vad_filter=True)
        out[uid] = [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()} for s in segs]
        json.dump(out, open(a.out, "w"), ensure_ascii=False, indent=1)
    json.dump(out, open(a.out, "w"), ensure_ascii=False, indent=1)
    print(json.dumps({"asr_language": language, **{k: " / ".join(x["text"] for x in v) for k, v in out.items()}},
                     ensure_ascii=False)[:3000])


if __name__ == "__main__":
    main()
