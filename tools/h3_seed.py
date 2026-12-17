"""H3_SEED_V1: every MiniMax-H3 request through HopsAPI carries a seed, and the seed is kept with the clip.

Paid test 2026-12-17 (480p, reference images + sound): the same request with the same ``input.seed`` returns a
byte-identical clip; the gateway refuses a non-integer.  The status response does not return a seed, so a take can
only be reproduced when this engine chose and recorded the number itself.

The same seed with a small change (one hand action in the prompt, one recoloured object in the start frame) keeps
staging, camera and timing much closer than another seed does, but not the rest pixel for pixel: small details still
move.  It is a closer retake, not an edit.

* ``qingshan.json`` ``generation.h3_seed`` = ``record`` (default, also when the key is absent; line owner
  2026-12-17) | ``off``; env ``NALU_H3_SEED_MODE`` wins.
* ``NALU_H3_SEED="E14-VU-001=123456"`` (comma list) sends exactly that seed for a unit, whatever the mode: the only
  way a rendered take's seed is used again.  One pin buys one take; a later retake draws a fresh seed.  To use the
  same number once more, tag the pin: ``E14-VU-001=123456#2``.

One take, one seed: an attempt that delivered no clip (declined, 424, lost response) is sent again with the seed it
had, so a resend is never mistaken for a new take.  A seed must never stop a line: a create refused because of it is
sent once more without it (``hopsapi_video_client.create_task``), and after two zero-cost provider failures with the
seed every third attempt goes without.  The choice is ``h3_seed`` on the transaction and on the clip's poll row.
"""
from __future__ import annotations

import json
import os
import random
import re
import sys
from pathlib import Path
from typing import Any, Callable

MODE_ENV = "NALU_H3_SEED_MODE"
PIN_ENV = "NALU_H3_SEED"
CONFIG_KEY = "h3_seed"
RECORD, OFF = "record", "off"
MAX_SEED = 2**31 - 1
#: drawn seeds have six digits, the size that was tested with the gateway, and easy to type back in
DRAW_RANGE = (100_000, 999_999)
FAILED_ARCHIVE = ".zero_cost_failed."  # video_live_binding.ZERO_COST_ARCHIVE_INFIX
NOT_RENDERED = ("failed", "cancelled")
Draw = Callable[[int, int], int]


def mode(generation: dict[str, Any] | None = None, environ: dict[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    value = env.get(MODE_ENV) or None
    if value is None:
        value = (generation or {}).get(CONFIG_KEY)
    if value is None:
        return RECORD
    text = str(value).strip().lower()
    if text in (OFF, "false", "no", "0", "none"):
        return OFF
    if text not in (RECORD, "", "on", "true", "yes", "1"):
        print(f"[h3-seed] {value!r} is not {RECORD!r} or {OFF!r}: seeds are recorded", file=sys.stderr, flush=True)
    return RECORD


def pins(environ: dict[str, str] | None = None) -> dict[str, tuple[int, str]]:
    """{unit: (seed, the pin as written)}.  A malformed pin raises: it was asked for, so never send another seed."""
    env = os.environ if environ is None else environ
    out: dict[str, tuple[int, str]] = {}
    for part in str(env.get(PIN_ENV) or "").split(","):
        part = part.strip()
        if not part:
            continue
        unit, _, text = part.partition("=")
        number = text.partition("#")[0].strip()
        if not unit.strip() or not number.isdecimal() or not 1 <= int(number) <= MAX_SEED:
            raise ValueError(f"H3_SEED_PIN_INVALID:{part} (expected UNIT=1..{MAX_SEED}; nothing sent, not charged)")
        out[unit.strip()] = (int(number), part)
    return out


def _read(path: Path) -> dict[str, Any]:
    try:
        row = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return row if isinstance(row, dict) else {}


def _record(row: dict[str, Any]) -> dict[str, Any]:
    value = row.get("h3_seed")
    return value if isinstance(value, dict) else {}


def _own(path: Path, transaction: Path) -> bool:
    """This transaction or an archived attempt of it: the same take, not another one."""
    return path.parent == transaction.parent and path.name.startswith(transaction.name)


def _other_takes(transaction: Path) -> list[dict[str, Any]]:
    """The episode's other rows, the ones a retake moved into a sub-folder included."""
    return [_read(path) for path in transaction.parent.rglob("*.json*") if not _own(path, transaction)]


def _rendered(row: dict[str, Any]) -> bool:
    return bool(row.get("task_id")) and row.get("remote_terminal_state") not in NOT_RENDERED


def held(record: dict[str, Any] | None) -> int | None:
    """The number an attempt stands for, also when it was finally sent without it."""
    for key in ("seed", "held"):
        value = (record or {}).get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


def fresh(used: set[int] | None = None, draw: Draw | None = None) -> dict[str, Any]:
    draw = draw or random.SystemRandom().randint
    seed = draw(*DRAW_RANGE)
    while seed in (used or set()):
        seed = draw(*DRAW_RANGE)
    return {"seed": seed, "source": "random"}


def again(previous: dict[str, Any], *, failures: int = 0) -> dict[str, Any]:
    """The record of a resend: the same take, so the same seed; without it after two provider failures with it."""
    record = {"seed": held(previous), "source": previous.get("source") or "random",
              "resend": int(previous.get("resend") or 0) + 1}
    if previous.get("pin"):
        record["pin"] = previous["pin"]
    if failures % 3 == 2:
        record.update(seed=None, held=held(previous), unsent="PROVIDER_FAILED_TWICE_WITH_SEED")
    return record


def choose(task: dict[str, Any], transaction: Path, generation: dict[str, Any] | None = None,
           environ: dict[str, str] | None = None, draw: Draw | None = None) -> dict[str, Any] | None:
    """The ``h3_seed`` record for this request, or None (off and nothing pinned)."""
    transaction = Path(transaction)
    wanted = pins(environ)
    pin = wanted.get(str(task.get("task_key"))) or wanted.get(str(task.get("unit_id")))
    active = mode(generation, environ) == RECORD
    if not active and not pin:
        return None
    others = _other_takes(transaction)
    # The submitter only gets here when this transaction never delivered a clip: whatever it holds is a lost attempt.
    previous = _record(_read(transaction))
    if pin and not any(_record(row).get("pin") == pin[1] and _rendered(row) for row in others):
        if previous.get("pin") != pin[1]:
            return {"seed": pin[0], "source": "pinned", "pin": pin[1]}
        active = True  # the pinned attempt delivered nothing: the same take again
    if not active:
        return None  # off, and the pin has bought its take
    if held(previous) is not None:
        failures = sum(1 for path in transaction.parent.glob("*")
                       if path.name.startswith(transaction.name + FAILED_ARCHIVE))
        return again(previous, failures=failures)
    return fresh({n for n in (held(_record(row)) for row in others) if n is not None}, draw)


def refuse_same_request(task: dict[str, Any], transaction: Path, digest: str) -> None:
    """A rendered take's seed with nothing else changed returns that take's file: never buy it a second time."""
    for row in _other_takes(Path(transaction)):
        if _rendered(row) and (row.get("request_content_fingerprint") or {}).get("digest") == digest:
            raise ValueError(f"{task.get('task_key')} H3_SEED_SAME_REQUEST: take {row.get('task_id')} already is this "
                             "prompt, these references and this seed; change one of them (nothing sent, not charged)")


def refused(message: Any) -> bool:
    """The gateway's refusal names the seed field (2026-12-17: ``'input.seed' must be an integer``)."""
    return re.search(r"\bseed\b", str(message), re.I) is not None


def sent(record: dict[str, Any] | None, payload: dict[str, Any]) -> dict[str, Any] | None:
    """The record after the create call: create_task takes the seed out of the payload when it had to resend."""
    if record is None or record.get("seed") is None or "seed" in (payload.get("input") or {}):
        return record
    return {**record, "seed": None, "held": record["seed"], "unsent": "REFUSED_BY_PROVIDER"}


def record_returned(row: dict[str, Any], seed: Any) -> None:
    """Keep a seed the provider reports (it returned none on 2026-12-17)."""
    if isinstance(seed, int) and not isinstance(seed, bool) and seed > 0:
        record = row.setdefault("h3_seed", {"seed": seed, "source": "provider"})
        record["provider_returned"] = seed
