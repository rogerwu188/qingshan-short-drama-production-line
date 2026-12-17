#!/usr/bin/env python3
"""HopsAPI router transport for gpt-image-2 images (owner decision 2026-10-30).

Every image the line generates (character plates / headshots / busts / multi-view sheets, prop and
location cards, space-map-driven keyframes and start frames, keyframe redos) moves from Giggle
``gpt-image-2-pro`` (11 credits/image) to HopsAPI ``gpt-image-2``.  TTS and BGM stay on Giggle; video
already uses HopsAPI (``tools/hopsapi_video_client.py``, whose HTTP / upload / query / settlement
helpers this module reuses — there is still exactly one HTTP implementation).

The durable submitters keep every guard (intent-before-POST, fingerprint store, harvested-binding
reuse, reviewed-request digest, whole-batch prompt gate) and only swap the transport:
``tools/submit_giggle_character_asset_plan.py`` (S3) and ``tools/submit_giggle_image_manifest.py``
(S5 keyframes, start frames and redos).  ``tools/harvest_giggle_image_batch.py`` dispatches HopsAPI
task ids here, downloads to the exact file name the Giggle harvest uses and writes the settled
``cost`` onto the transaction.  The submission fingerprint is the logical request (task, prompt,
reference shas, logical model, aspect, resolution) and does NOT include the provider, so switching
provider never re-POSTs a bound task.

Provider switch
---------------
``image_provider`` = ``hopsapi`` | ``giggle``: env ``NALU_IMAGE_PROVIDER`` wins, then
``generation.image_provider`` in the runtime ``qingshan.json``, else ``hopsapi`` when
``HOPSAPI_API_KEY`` is set and ``giggle`` otherwise (the Giggle path stays as the rollback).

Facts from the paid probe (2026-10-30, ~/Desktop/nalu_lab_preview/hopsapi_image_probe/)
-------------------------------------------------------------------------------------
* POST {base}/router/task/create {task:"Txt2Img"|"Img2Img", model:"gpt-image-2", input:{prompt,
  images:[<=16 public HTTPS URLs from file-stream-upload with an explicit MIME], resolution:"WxH",
  quality:"high", output_format:"png", aspect_ratio:"9:16"}}.
* REQUIRED_ASPECT_RATIO_V1 (2026-12-15, ROAN job_1cc5998c6a3d41ca250f on 10.1.101.2): the router now
  REQUIRES ``input.aspect_ratio``; a request without it is refused uncharged with HTTP 400
  "Unsupported aspect_ratio ''. Supported values: 21:9, 16:9, 3:2, 4:3, 5:4, 1:1, 4:5, 3:4, 2:3, 9:16,
  9:21" (the 2026-10-30 probe found it unsupported).  Every create carries one of
  ``SUPPORTED_ASPECT_RATIOS`` next to ``resolution`` (see ``provider_aspect_ratio``); never empty.
* RESOLUTION_TIER_V1 (same day, same box, once the ratio was sent): ``input.resolution`` is now a square size
  TIER, not the pixel size: HTTP 400 "Unsupported resolution '1152x2048' for mode 'pro'. Supported values:
  1024x1024, 2048x2048, 4096x4096".  The engine still plans a pixel size (``map_resolution``; fingerprints,
  estimates and ``prepared["resolution"]`` keep it); the payload sends ``aspect_ratio`` from that size plus
  the smallest tier whose edge covers its long side (1152x2048 -> 9:16 + 2048x2048).  See ``provider_resolution``.
* GET {base}/router/tasks/{id}: status 0/1/2/3/4, ``results[0].urls[0]``, ``cost`` in credits
  (100 = 1 USD, same unit as Giggle).  Keyframe E09-S02-04 at high: 0.97 credits, 66 s, identity
  0.725 (Giggle 0.68).  Txt2Img low: 0.13.
* A 16000x2200 reference (the E09 global space-map panorama) makes the provider fail every task
  with 424 "Provider error"; shrinking it to a 2048 px long side fixed it.  Hence the reference
  preprocessing rule below.

Reference preprocessing (before upload; the files on disk are never changed)
---------------------------------------------------------------------------
A reference whose long side > 4096 px, or whose aspect ratio > 3:1, or whose file is > 20 MB is
resized (Lanczos) to a 2048 px long side (aspect kept) and re-encoded PNG (JPEG q90 if the PNG is
still > 20 MB).  Every reference's original and sent sha256 / size / dims are recorded on the
transaction.  Other references are uploaded byte-for-byte.

The API key is read from ``HOPSAPI_API_KEY`` and never printed, logged or written anywhere.  When the optional
``HOPSAPI_IMAGE_API_KEY`` is set (env, else the engine ``.env``; owner 2026-12-04, temporary), every image call
here (reference upload, create, query, health probe / canary, outage evidence) uses that key instead, and each
image transaction records ``image_key: secondary``; video / LLM keep ``HOPSAPI_API_KEY``.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import math
import os
import re
import struct
import sys
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import Any, Callable

try:
    import hopsapi_video_client as hops
except ModuleNotFoundError:  # imported as tools.hopsapi_image_client
    from tools import hopsapi_video_client as hops

PROVIDER_HOPSAPI = hops.PROVIDER_HOPSAPI
PROVIDER_GIGGLE = hops.PROVIDER_GIGGLE
PROVIDERS = hops.PROVIDERS
PROVIDER_ENV = "NALU_IMAGE_PROVIDER"
API_KEY_ENV = hops.API_KEY_ENV
GIGGLE_KEY_ENV = hops.GIGGLE_KEY_ENV
try:
    from tools import image_model_policy as _policy
except ModuleNotFoundError:  # pragma: no cover - flat tools/ on sys.path
    import image_model_policy as _policy  # type: ignore[no-redef]
#: the model of every picture: one setting, ``hopsapi_image.model`` in configs/IMAGE_MODEL_CAPABILITY_REGISTRY_v1.json
MODEL = _policy.hopsapi_image_model()
#: the only model that takes ``aspect_ratio`` + a resolution tier and bills its references (retired 2026-12-17)
ASPECT_MODEL = "gpt-image-2"
#: IMAGE_FALLBACK_V1 (written when the main model was gpt-image-2; ROAN "Everyday finds" E02, 2026-12-16): gpt-image-2 refused every task for hours (424, then 403
#: "Model not available") and a whole line waited on ten start frames.  A series whose look has been checked on another
#: model (tools/image_model_trial.py) may name it in ``qingshan.json generation.image_fallback_model``; it serves only
#: while the main model has been refusing for ``image_fallback_after_minutes``.  Off by default: a refusal waits and is
#: retried, no line moves to another model by itself.  These models take the pixel size itself and refuse
#: ``aspect_ratio`` (HTTP 400); flat list price per picture, credits.
#: ``image_fallback_after_minutes: 0`` = do not wait: the named model draws EVERY picture of the series (identity
#: cards, location stills, start frames, their edits), so one episode never mixes two looks ("Everyday finds" E03,
#: 2026-12-17: gpt-image-2 had left the price list and identity cards had no fallback at all).
FALLBACK_MODELS = _policy.hopsapi_flat_prices()
FALLBACK_AFTER_MINUTES = 60
_SERVING: str | None = None


def serving_model() -> str:
    """The model a create is made with now (:func:`serving`, else the series' own model, else :data:`MODEL`); evidence
    about outages is read per model."""
    return _SERVING or series_model() or MODEL


def series_model(config_path: str | Path | None = None, environ: dict[str, str] | None = None) -> str:
    """The checked model that draws the whole series (``image_fallback_after_minutes: 0``), else ''."""
    path = hops._config_path(config_path, environ)
    try:
        stamp = path.stat().st_mtime_ns if path else 0
    except OSError:
        stamp = 0
    key = (str(path), stamp, (os.environ if environ is None else environ).get("NALU_IMAGE_FALLBACK_MODEL"))
    if key not in _SERIES_MODEL:   # read per store row: one file read per config version
        _SERIES_MODEL.clear()
        _SERIES_MODEL[key] = fallback_model(config_path, environ) if fallback_after_minutes(config_path, environ) == 0 else ""
    return _SERIES_MODEL[key]


_SERIES_MODEL: dict[tuple, str] = {}


@contextlib.contextmanager
def serving(model: str):
    """Every request built, recorded and judged inside uses ``model``.  Process-wide: the submitter's worker threads
    must see it, and one submitter process serves one model at a time."""
    global _SERVING
    if model not in (MODEL, ASPECT_MODEL) and model not in FALLBACK_MODELS:
        raise ValueError(f"HOPSAPI_IMAGE_MODEL_UNKNOWN:{model}")
    before, _SERVING = _SERVING, model
    try:
        yield model
    finally:
        _SERVING = before
#: the engine's logical image model (manifests, fingerprints, digests keep naming it): the image
#: registry's active SKU (tools/image_model_policy.py; gpt-image-2-fast @1K since seq=54/56).  Both
#: 1K and 2K tiers map to the probe-verified HopsAPI pixel size below.
try:
    from tools.image_model_policy import ACTIVE_IMAGE_MODEL as LOGICAL_MODEL
except ModuleNotFoundError:  # pragma: no cover - flat tools/ on sys.path
    from image_model_policy import ACTIVE_IMAGE_MODEL as LOGICAL_MODEL  # type: ignore[no-redef]
TXT2IMG = "Txt2Img"
IMG2IMG = "Img2Img"
MAX_IMAGES = 16
QUALITIES = ("low", "medium", "high", "auto")
DEFAULT_QUALITY = "high"
OUTPUT_FORMAT = "png"
#: planning price per image when the reference count is unknown (one reference: an identity card / a still edit).
#: Override (flat, every image): env HOPSAPI_IMAGE_CREDITS_PER_IMAGE or qingshan.json
#: generation.hopsapi_image_credits_per_image.
#: IMAGE_PRICE_BY_REFERENCES_V1 (H3 A/B 2026-12-08: keyframes settled 2.54-5.06 cr against the flat 1.2 plan; L02 E02's
#: S5 keyframe with 9 references settled 8.5 / 8.66): gpt-image-2 high 1152x2048 bills the reference images as input.
#: 316 settled fleet + Mac-line tasks (medians): 0 refs 0.85, 1 ref 1.63, 2 refs 2.05, 6 refs 5.96, 8 refs 7.76,
#: 9 refs 8.56 -> BASE + PER_REFERENCE x references.
IMAGE_BASE_CREDITS = Decimal("0.85")
IMAGE_CREDITS_PER_REFERENCE = Decimal("0.85")
DEFAULT_CREDITS_PER_IMAGE = Decimal(str(FALLBACK_MODELS.get(MODEL) or IMAGE_BASE_CREDITS + IMAGE_CREDITS_PER_REFERENCE))

# provider size limits (gpt-image-2): edges multiple of 16, max edge 3840, long:short <= 3:1,
# total pixels 655,360 .. 8,294,400 (= 3840x2160)
SIZE_MULTIPLE = 16
MAX_EDGE = 3840
MAX_RATIO = 3.0
MIN_PIXELS = 655_360
MAX_PIXELS = 8_294_400
#: engine aspect -> provider pixel size (long side 2048).  9:16 1152x2048 is ACCEPTED by the provider, but the image
#: it returns is 1024x1536 (2:3; JA-01 probe 2026-11-19) -- see normalise_portrait_9_16.
SIZE_BY_ASPECT = {
    "9:16": "1152x2048",
    "16:9": "2048x1152",
    "2:3": "1024x1536",
    "3:2": "1536x1024",
    "3:4": "1536x2048",
    "4:3": "2048x1536",
    "4:5": "1632x2048",
    "5:4": "2048x1632",
    "1:1": "2048x2048",
}

#: REQUIRED_ASPECT_RATIO_V1: the ratios the router accepts for ``input.aspect_ratio`` (verbatim from its
#: 2026-12-15 HTTP 400).  9:16 is the vertical default.
SUPPORTED_ASPECT_RATIOS = ("21:9", "16:9", "3:2", "4:3", "5:4", "1:1", "4:5", "3:4", "2:3", "9:16", "9:21")
DEFAULT_ASPECT_RATIO = "9:16"
#: RESOLUTION_TIER_V1: the only ``input.resolution`` values the router accepts (mode 'pro', 2026-12-15 HTTP 400)
RESOLUTION_TIERS = ("1024x1024", "2048x2048", "4096x4096")
#: an authored ratio is kept when the pixel size sent with it is within this relative distance of it
ASPECT_MATCH_TOLERANCE = 0.03

# reference preprocessing rule (see module docstring)
REF_MAX_LONG_SIDE = 4096
REF_MAX_ASPECT = 3.0
REF_MAX_BYTES = 20 * 1024 * 1024
REF_TARGET_LONG_SIDE = 2048
REF_JPEG_QUALITY = 90
#: CONTEXT_REFERENCE_DOWNSCALE_V1 (cost, 2026-12-09): HopsAPI bills gpt-image-2 by tokens, and image-input tokens
#: grow with the uploaded reference's pixel size -- the line's "0.85 per reference" was the price of a 1152x2048
#: reference.  A paid probe on two real 9-reference keyframes (L02 E06-S01-10, L03 E04-S01-01) with every reference
#: sent at a 1024 px long side cost 4.38 / 4.31 instead of 8.57 / 8.52, with the same composition, wardrobe and
#: faces.  Keyframe submitters send the NON-identity references (location plate/still, wardrobe, prop/creature plates,
#: diagrams) at this long side; character face plates keep their full size.  Only the bytes on the wire change:
#: bindings, digests and fingerprints keep the on-disk shas.  NALU_IMAGE_CONTEXT_REF_LONG_SIDE=0 turns it off.
CONTEXT_REF_LONG_SIDE_ENV = "NALU_IMAGE_CONTEXT_REF_LONG_SIDE"
CONTEXT_REF_LONG_SIDE_DEFAULT = 1024


def context_reference_long_side(environ: dict[str, str] | None = None) -> int | None:
    """The long side (px) non-identity keyframe references are sent at; None = sent as on disk."""
    env = os.environ if environ is None else environ
    raw = str(env.get(CONTEXT_REF_LONG_SIDE_ENV) or "").strip().lower()
    if raw in ("0", "off", "none", "false"):
        return None
    try:
        value = int(raw) if raw else CONTEXT_REF_LONG_SIDE_DEFAULT
    except ValueError:
        value = CONTEXT_REF_LONG_SIDE_DEFAULT
    return value if value >= 256 else None


class ImageTransportError(hops.HopsapiError):
    """A pre-intent HopsAPI image failure (nothing was POSTed, nothing was charged)."""


# --------------------------------------------------------------------------- #
# provider switch, quality, planning price
# --------------------------------------------------------------------------- #
def resolve_image_provider(config_path: str | Path | None = None,
                           environ: dict[str, str] | None = None) -> dict[str, str]:
    """{provider, source}.  env NALU_IMAGE_PROVIDER > qingshan.json generation.image_provider >
    hopsapi when HOPSAPI_API_KEY is set, else giggle.  An unknown explicit value fails closed."""
    env = os.environ if environ is None else environ
    explicit = str(env.get(PROVIDER_ENV) or "").strip().lower()
    if explicit:
        if explicit not in PROVIDERS:
            raise ValueError(f"{PROVIDER_ENV}={explicit!r} is not one of {PROVIDERS}")
        return {"provider": explicit, "source": f"ENV:{PROVIDER_ENV}"}
    configured = str(hops._generation_config(config_path, env).get("image_provider") or "").strip().lower()
    if configured:
        if configured not in PROVIDERS:
            raise ValueError(f"qingshan.json generation.image_provider={configured!r} is not one of {PROVIDERS}")
        return {"provider": configured, "source": "QINGSHAN_JSON:generation.image_provider"}
    if str(env.get(API_KEY_ENV) or "").strip():
        return {"provider": PROVIDER_HOPSAPI, "source": f"DEFAULT:{API_KEY_ENV}_PRESENT"}
    return {"provider": PROVIDER_GIGGLE, "source": f"DEFAULT:{API_KEY_ENV}_ABSENT"}


def image_provider(config_path: str | Path | None = None, environ: dict[str, str] | None = None) -> str:
    return resolve_image_provider(config_path, environ)["provider"]


def required_key_env(provider: str) -> str:
    return API_KEY_ENV if provider == PROVIDER_HOPSAPI else GIGGLE_KEY_ENV


def image_quality(config_path: str | Path | None = None, environ: dict[str, str] | None = None) -> str:
    """env HOPSAPI_IMAGE_QUALITY > qingshan.json generation.hopsapi_image_quality > high."""
    env = os.environ if environ is None else environ
    for raw in (env.get("HOPSAPI_IMAGE_QUALITY"), hops._generation_config(config_path, env).get("hopsapi_image_quality")):
        value = str(raw or "").strip().lower()
        if value:
            if value not in QUALITIES:
                raise ValueError(f"HopsAPI image quality {value!r} is not one of {QUALITIES}")
            return value
    return DEFAULT_QUALITY


def _flat_override(config_path: str | Path | None, environ: dict[str, str] | None) -> Decimal | None:
    env = os.environ if environ is None else environ
    if str(env.get("HOPSAPI_IMAGE_CREDITS_PER_IMAGE") or "").strip() or \
            str(hops._generation_config(config_path, env).get("hopsapi_image_credits_per_image") or "").strip():
        return hops._decimal_setting("HOPSAPI_IMAGE_CREDITS_PER_IMAGE", "hopsapi_image_credits_per_image",
                                     DEFAULT_CREDITS_PER_IMAGE, config_path, environ)
    return None


def credits_per_image(config_path: str | Path | None = None, environ: dict[str, str] | None = None,
                      references: int | None = None) -> Decimal:
    """Planning price of one image: the configured flat rate when one is set, else BASE + PER_REFERENCE x the
    image's reference count (one reference when unknown)."""
    flat = _flat_override(config_path, environ)
    if flat is not None:
        return flat
    if serving_model() in FALLBACK_MODELS:
        return Decimal(str(FALLBACK_MODELS[serving_model()]))
    refs = 1 if references is None else max(0, int(references))
    return IMAGE_BASE_CREDITS + IMAGE_CREDITS_PER_REFERENCE * refs


def estimated_task_credits(*, config_path: str | Path | None = None,
                           environ: dict[str, str] | None = None, references: int | None = None) -> float:
    """Planning exposure of ONE image task (unrounded; the ledger sums these)."""
    return float(credits_per_image(config_path, environ, references))


def estimated_batch_credits(images: int, *, config_path: str | Path | None = None,
                            environ: dict[str, str] | None = None,
                            references: list[int] | None = None) -> int:
    """Planning price for ``images`` image tasks, rounded up.  ``references``: each task's reference count (the
    S5 keyframes carry 6-9); a task without a count is priced at one reference."""
    count = max(0, int(images or 0))
    if not count:
        return 0
    refs = list(references or [])[:count]
    total = sum((credits_per_image(config_path, environ, r) for r in refs), Decimal(0))
    total += Decimal(count - len(refs)) * credits_per_image(config_path, environ)
    return int(total.to_integral_value(rounding=ROUND_CEILING))


# --------------------------------------------------------------------------- #
# size mapping
# --------------------------------------------------------------------------- #
def valid_size(width: int, height: int) -> list[str]:
    """Reasons a WxH is not a valid gpt-image-2 size (empty = valid)."""
    problems: list[str] = []
    if width % SIZE_MULTIPLE or height % SIZE_MULTIPLE:
        problems.append("EDGE_NOT_MULTIPLE_OF_16")
    if max(width, height) > MAX_EDGE:
        problems.append("EDGE_ABOVE_3840")
    if max(width, height) > MAX_RATIO * min(width, height):
        problems.append("ASPECT_ABOVE_3_TO_1")
    if not MIN_PIXELS <= width * height <= MAX_PIXELS:
        problems.append("PIXELS_OUT_OF_RANGE")
    return problems


def map_resolution(aspect_ratio: Any = "9:16", resolution: Any = None) -> str:
    """The provider pixel size for the engine's requested aspect (and size hint).

    An explicit valid ``WxH`` hint is passed through; the engine's ``1K``/``2K`` tiers map to the
    long-side-2048 size of the aspect (9:16 -> 1152x2048, probe-verified).  Unknown aspects are
    derived (long side 2048, short side rounded to 16) and validated."""
    hint = str(resolution or "").strip().lower()
    match = re.fullmatch(r"(\d+)\s*x\s*(\d+)", hint)
    if match:
        width, height = int(match.group(1)), int(match.group(2))
        problems = valid_size(width, height)
        if problems:
            raise ValueError(f"HOPSAPI_IMAGE_SIZE_INVALID:{width}x{height}:{','.join(problems)}")
        return f"{width}x{height}"
    aspect = str(aspect_ratio or "9:16").strip()
    if aspect in SIZE_BY_ASPECT:
        return SIZE_BY_ASPECT[aspect]
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)", aspect)
    if not match:
        raise ValueError(f"HOPSAPI_IMAGE_ASPECT_UNPARSEABLE:{aspect}")
    a, b = float(match.group(1)), float(match.group(2))
    if a <= 0 or b <= 0:
        raise ValueError(f"HOPSAPI_IMAGE_ASPECT_UNPARSEABLE:{aspect}")
    long_side = 2048
    short = max(SIZE_MULTIPLE, int(round(long_side * min(a, b) / max(a, b) / SIZE_MULTIPLE)) * SIZE_MULTIPLE)
    width, height = (long_side, short) if a >= b else (short, long_side)
    problems = valid_size(width, height)
    if problems:
        raise ValueError(f"HOPSAPI_IMAGE_ASPECT_UNSUPPORTED:{aspect}:{','.join(problems)}")
    return f"{width}x{height}"


# --------------------------------------------------------------------------- #
# reference preprocessing
# --------------------------------------------------------------------------- #
def image_dimensions(data: bytes) -> tuple[int, int] | None:
    """(width, height) from PNG / JPEG / WEBP headers without Pillow (None when unknown)."""
    head = bytes(data[:32])
    if head.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
        return struct.unpack(">II", data[16:24])
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        chunk = head[12:16]
        if chunk == b"VP8X" and len(data) >= 30:
            return (1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little"))
        if chunk == b"VP8 " and len(data) >= 30:
            return (struct.unpack("<H", data[26:28])[0] & 0x3FFF, struct.unpack("<H", data[28:30])[0] & 0x3FFF)
        if chunk == b"VP8L" and len(data) >= 25:
            bits = int.from_bytes(data[21:25], "little")
            return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
        return None
    if head.startswith(b"\xff\xd8"):
        index = 2
        while index + 9 < len(data):
            if data[index] != 0xFF:
                index += 1
                continue
            marker = data[index + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                index += 2
                continue
            length = struct.unpack(">H", data[index + 2:index + 4])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                height, width = struct.unpack(">HH", data[index + 5:index + 9])
                return width, height
            index += 2 + length
    return None


def preprocessing_reasons(size: tuple[int, int] | None, byte_count: int) -> list[str]:
    reasons: list[str] = []
    if size:
        width, height = size
        if max(width, height) > REF_MAX_LONG_SIDE:
            reasons.append(f"LONG_SIDE_ABOVE_{REF_MAX_LONG_SIDE}")
        if min(width, height) > 0 and max(width, height) > REF_MAX_ASPECT * min(width, height):
            reasons.append("ASPECT_ABOVE_3_TO_1")
    if byte_count > REF_MAX_BYTES:
        reasons.append("FILE_ABOVE_20MB")
    return reasons


def preprocess_reference(data: bytes, name: str = "", max_long_side: int | None = None) -> tuple[bytes, str, dict[str, Any]]:
    """(bytes to upload, MIME, note).  Applies the reference rule; never touches the source file.
    ``max_long_side`` (CONTEXT_REFERENCE_DOWNSCALE_V1): also shrink to that long side when the image is larger."""
    original_mime = hops.sniff_mime(data, name)
    size = image_dimensions(data)
    note: dict[str, Any] = {
        "source": Path(str(name)).name, "original_sha256": hashlib.sha256(data).hexdigest(),
        "original_bytes": len(data), "original_size": list(size) if size else None,
        "original_mime": original_mime,
    }
    def all_reasons(dims):
        found = preprocessing_reasons(dims, len(data))
        if max_long_side and dims and max(dims) > max_long_side:
            found.append(f"COST_LONG_SIDE_ABOVE_{max_long_side}")
        return found
    reasons = all_reasons(size)
    if size is None and len(data) <= REF_MAX_BYTES:
        try:  # an unknown header: ask Pillow when it is there; otherwise send as is
            from PIL import Image  # noqa: PLC0415
            with Image.open(io.BytesIO(data)) as probe:
                size = probe.size
            note["original_size"] = list(size)
            reasons = all_reasons(size)
        except Exception:  # noqa: BLE001
            pass
    if not reasons:
        note.update({"preprocessed": False, "sent_sha256": note["original_sha256"], "sent_bytes": len(data),
                     "sent_size": note["original_size"], "sent_mime": original_mime})
        return data, original_mime, note
    try:
        from PIL import Image  # noqa: PLC0415
    except ImportError:
        raise ImageTransportError(f"REFERENCE_PREPROCESS_REQUIRES_PILLOW:{note['source']}:{','.join(reasons)}") from None
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        width, height = image.size
        target_long = min(REF_TARGET_LONG_SIDE, max_long_side or REF_TARGET_LONG_SIDE)
        scale = min(1.0, target_long / max(width, height)) if reasons == [f"COST_LONG_SIDE_ABOVE_{max_long_side}"] \
            else target_long / max(width, height)
        target = (max(1, round(width * scale)), max(1, round(height * scale)))
        work = image
        if work.mode not in ("RGB", "RGBA", "L", "LA"):
            work = work.convert("RGBA" if "A" in work.mode or "transparency" in work.info else "RGB")
        resized = work.resize(target, Image.LANCZOS)
    buffer = io.BytesIO()
    resized.save(buffer, format="PNG", optimize=True)
    out, mime = buffer.getvalue(), "image/png"
    if len(out) > REF_MAX_BYTES:
        buffer = io.BytesIO()
        resized.convert("RGB").save(buffer, format="JPEG", quality=REF_JPEG_QUALITY, optimize=True)
        out, mime = buffer.getvalue(), "image/jpeg"
    note.update({"preprocessed": True, "reasons": reasons, "resample": "LANCZOS",
                 "sent_sha256": hashlib.sha256(out).hexdigest(), "sent_bytes": len(out),
                 "sent_size": list(target), "sent_mime": mime})
    return out, mime, note


def select_references(paths: list[Any], limit: int = MAX_IMAGES) -> tuple[list[Any], list[dict[str, Any]]]:
    """Keep the engine's priority order; drop the lowest-priority extras beyond ``limit`` (recorded)."""
    items = list(paths or [])
    kept, dropped = items[:limit], items[limit:]
    notes = [{"index": limit + offset + 1, "reference": str(value),
              "reason": f"HOPSAPI_IMG2IMG_MAX_{limit}_REFERENCES_LOWEST_PRIORITY_DROPPED"}
             for offset, value in enumerate(dropped)]
    return kept, notes


# --------------------------------------------------------------------------- #
# request
# --------------------------------------------------------------------------- #
def _ratio_value(text: str) -> float | None:
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*[:x]\s*(\d+(?:\.\d+)?)", str(text or "").strip().lower())
    if not match:
        return None
    a, b = float(match.group(1)), float(match.group(2))
    return a / b if a > 0 and b > 0 else None


def _nearest_supported(value: float) -> str:
    return min(SUPPORTED_ASPECT_RATIOS, key=lambda ratio: abs(math.log(_ratio_value(ratio) / value)))


def provider_aspect_ratio(aspect_ratio: Any = None, resolution: Any = None) -> str:
    """REQUIRED_ASPECT_RATIO_V1: the ``input.aspect_ratio`` to send -- always one of SUPPORTED_ASPECT_RATIOS.

    The authored ratio (``9:16``, ``9x16``, ``9：16``) wins when it is supported and agrees with the pixel size
    sent (``WxH`` ``resolution``); otherwise the supported ratio nearest to the pixel size (or to the authored
    ratio when there is no pixel size); 9:16 when neither says anything."""
    authored = str(aspect_ratio or "").strip().lower().replace("\uff1a", ":").replace(" ", "")
    authored = authored.replace("x", ":") if re.fullmatch(r"\d+(?:\.\d+)?x\d+(?:\.\d+)?", authored) else authored
    authored_value = _ratio_value(authored)
    size_value = _ratio_value(resolution) if re.fullmatch(r"\s*\d+\s*x\s*\d+\s*", str(resolution or "")) else None
    if authored in SUPPORTED_ASPECT_RATIOS and (
            size_value is None or abs(authored_value / size_value - 1) <= ASPECT_MATCH_TOLERANCE):
        return authored
    if size_value is not None:
        return _nearest_supported(size_value)
    if authored_value is not None:
        return _nearest_supported(authored_value)
    return DEFAULT_ASPECT_RATIO


def provider_resolution(resolution: Any) -> str:
    """RESOLUTION_TIER_V1: the ``input.resolution`` tier for a planned pixel size -- the smallest of
    RESOLUTION_TIERS whose edge covers the long side (a tier passes through unchanged)."""
    text = str(resolution or "").strip().lower().replace(" ", "")
    if text in RESOLUTION_TIERS:
        return text
    match = re.fullmatch(r"(\d+)x(\d+)", text)
    if not match:
        raise ValueError(f"HOPSAPI_IMAGE_SIZE_INVALID:{resolution}")
    long_side = max(int(match.group(1)), int(match.group(2)))
    for tier in RESOLUTION_TIERS:
        if long_side <= int(tier.split("x")[0]):
            return tier
    return RESOLUTION_TIERS[-1]


def build_image_request(*, prompt: str, image_urls: list[str], resolution: str,
                        quality: str = DEFAULT_QUALITY, output_format: str = OUTPUT_FORMAT,
                        aspect_ratio: Any = None) -> dict[str, Any]:
    """Txt2Img with no references, Img2Img with 1..16.  ``resolution`` is the planned pixel size; the payload
    carries the shape as ``aspect_ratio`` (REQUIRED_ASPECT_RATIO_V1: always a non-empty member of
    SUPPORTED_ASPECT_RATIOS) and the size as a ``resolution`` tier (RESOLUTION_TIER_V1: one of RESOLUTION_TIERS)."""
    if not str(prompt or "").strip():
        raise ValueError("HOPSAPI_IMAGE_PROMPT_EMPTY")
    if len(image_urls) > MAX_IMAGES:
        raise ValueError(f"HOPSAPI_IMG2IMG_TOO_MANY_IMAGES:{len(image_urls)}>{MAX_IMAGES}")
    match = re.fullmatch(r"(\d+)x(\d+)", str(resolution))
    if not match or valid_size(int(match.group(1)), int(match.group(2))):
        raise ValueError(f"HOPSAPI_IMAGE_SIZE_INVALID:{resolution}")
    if quality not in QUALITIES:
        raise ValueError(f"HOPSAPI_IMAGE_QUALITY_INVALID:{quality}")
    data: dict[str, Any] = {"prompt": prompt}
    if image_urls:
        data["images"] = list(image_urls)
    ratio = provider_aspect_ratio(aspect_ratio, resolution)
    if ratio not in SUPPORTED_ASPECT_RATIOS:  # defensive: never send an empty / unsupported ratio
        raise ValueError(f"HOPSAPI_IMAGE_ASPECT_RATIO_UNSUPPORTED:{ratio!r}")
    data.update({"resolution": provider_resolution(resolution), "aspect_ratio": ratio, "quality": quality,
                 "output_format": output_format})
    if serving_model() != ASPECT_MODEL:
        data.pop("aspect_ratio")
        data["resolution"] = str(resolution)
    return {"task": IMG2IMG if image_urls else TXT2IMG, "model": serving_model(), "input": data}


def prepare_request(*, prompt: str, reference_paths: list[Any], aspect_ratio: Any = "9:16",
                    resolution: Any = None, task_key: str = "image", quality: str | None = None,
                    read: Callable[[Any], bytes] | None = None,
                    reference_long_sides: list[int | None] | None = None) -> dict[str, Any]:
    """Free, pre-intent: select (<=16), preprocess and upload every reference, map the size and build
    the create payload.  Returns {payload, uploads, reference_notes, dropped_references, resolution,
    quality}.  Any failure here means nothing was POSTed and nothing was charged."""
    size = map_resolution(aspect_ratio, resolution)
    chosen_quality = quality or image_quality()
    kept, dropped = select_references(reference_paths)
    key = re.sub(r"[^A-Za-z0-9._-]+", "-", str(task_key)).strip("-.") or "image"
    reader = read or (lambda value: Path(value).read_bytes())
    uploads: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    for index, value in enumerate(kept, 1):
        cap = (reference_long_sides[index - 1] if reference_long_sides and index - 1 < len(reference_long_sides)
               else None)
        data, mime, note = preprocess_reference(reader(value), str(value), max_long_side=cap)
        note["index"] = index
        notes.append(note)
        with hops.image_key_scope():  # image refs live with the key that creates the image task
            uploads.append(hops.upload_bytes(data, file_name=f"{key}-ref{index}.{hops.EXT_BY_MIME[mime]}",
                                             upload_path="images", mime=mime))
    payload = build_image_request(prompt=prompt, image_urls=[row["url"] for row in uploads],
                                  resolution=size, quality=chosen_quality, aspect_ratio=aspect_ratio)
    return {"payload": payload, "uploads": uploads, "reference_notes": notes,
            "dropped_references": dropped, "resolution": size, "quality": chosen_quality,
            "aspect_ratio": provider_aspect_ratio(aspect_ratio, size)}


def intent_fields(prepared: dict[str, Any], *, estimated_credits: float | None = None) -> dict[str, Any]:
    """The provider block every HopsAPI image transaction carries (no secrets, no prompt text)."""
    payload = prepared["payload"]
    uploads = prepared["uploads"]
    return {
        "provider": PROVIDER_HOPSAPI, "provider_endpoint": "POST /router/task/create",
        "hopsapi_key_fingerprint": image_key_fingerprint(),
        # which HopsAPI account billed this image (owner 2026-12-04): "secondary" = HOPSAPI_IMAGE_API_KEY
        "image_key": image_key_label(),
        "provider_task": payload["task"], "provider_model": payload["model"],
        "provider_resolution": prepared["resolution"], "provider_quality": prepared["quality"],
        "provider_resolution_tier": payload["input"].get("resolution"),
        "provider_aspect_ratio": payload["input"].get("aspect_ratio"),
        "estimated_credits": (estimated_task_credits(references=len(uploads)) if estimated_credits is None
                              else estimated_credits),
        "sent_reference_sha256": [row["sha256"] for row in uploads],
        "sent_reference_mime_types": [row["mime_type"] for row in uploads],
        "uploaded_reference_urls": [row["url"] for row in uploads],
        "upload_expires_at": [row.get("expires_at") for row in uploads],
        "reference_preprocessing": prepared["reference_notes"],
        "dropped_references": prepared["dropped_references"],
        "provider_request_sha256": hashlib.sha256(json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest(),
        "provider_request_input": {k: v for k, v in payload["input"].items() if k != "prompt"},
    }


def _paid_context_active() -> bool:
    """True inside a durable submitter (env flag, giggle_api_client.durable_generation_context or the
    paid video context).  The client may be loaded flat or as tools.*; check both."""
    if os.environ.get("QINGSHAN_DURABLE_SUBMITTER_CONTEXT") == "1":
        return True
    for name in ("tools.giggle_api_client", "giggle_api_client"):
        module = sys.modules.get(name)
        if module is None:
            continue
        durable = getattr(module, "_DURABLE_GENERATION_CONTEXT", None)
        if durable is not None and durable.get():
            return True
        depth = getattr(module, "_PAID_VIDEO_SUBMISSION_CONTEXT_DEPTH", None)
        if depth is not None and depth.get() > 0:
            return True
    return False


def create_image_task(payload: dict[str, Any]) -> dict[str, Any]:
    """ONE create POST, never retried (no idempotency key).  Raises HopsapiNotCharged (provably no
    task) or HopsapiResponseLost (maybe charged; never resent automatically)."""
    if not _paid_context_active():
        raise SystemExit("paid HopsAPI image transport blocked before network: invoke a durable image "
                         "submitter; a direct POST cannot bypass the transaction and prompt gates")
    if payload.get("model") != serving_model() or payload.get("task") not in (TXT2IMG, IMG2IMG):
        raise SystemExit("paid HopsAPI image submission blocked: only Txt2Img / Img2Img with the serving model is authorised")
    if payload["task"] == IMG2IMG and not (payload.get("input") or {}).get("images"):
        raise SystemExit("paid HopsAPI image submission blocked: Img2Img without references")
    with hops.image_key_scope():
        return hops.post_create(payload)


# --------------------------------------------------------------------------- #
# query / download / settlement
# --------------------------------------------------------------------------- #
def image_key_label() -> str:
    """'secondary' when HOPSAPI_IMAGE_API_KEY serves image calls, else 'primary' (non-secret)."""
    with hops.image_key_scope():
        return hops.key_label()


def image_key_fingerprint() -> str | None:
    with hops.image_key_scope():
        return hops.key_fingerprint()


def query_task(task_id: str) -> dict[str, Any]:
    """GET an image task (free) with the image key.  When HOPSAPI_IMAGE_API_KEY is configured and the
    task is unknown to it (404: created under HOPSAPI_API_KEY before the switch), ask once more with
    HOPSAPI_API_KEY, so a task bound before the switch is still harvested rather than written off."""
    with hops.image_key_scope():
        secondary = hops.image_key_active()
        try:
            return hops.query_task(task_id)
        except hops.HopsapiHTTPError as exc:
            if not secondary or exc.status != 404 or not str(os.environ.get(API_KEY_ENV) or "").strip():
                raise
            first = exc
    try:
        return hops.query_task(task_id)
    except hops.HopsapiHTTPError as exc:
        if exc.status == 404:
            raise first from None
        raise
record_settlement = hops.record_settlement
is_hopsapi_task_id = hops.is_hopsapi_task_id


def verify_image_bytes(data: bytes) -> str:
    if len(data) < 1024:
        raise hops.HopsapiError(f"DOWNLOADED_FILE_TOO_SMALL_FOR_AN_IMAGE:{len(data)}B")
    try:
        mime = hops.sniff_mime(data, "")
    except hops.HopsapiError:
        raise hops.HopsapiError("DOWNLOADED_FILE_IS_NOT_AN_IMAGE") from None
    if not mime.startswith("image/"):
        raise hops.HopsapiError(f"DOWNLOADED_FILE_IS_NOT_AN_IMAGE:{mime}")
    return mime


def download_image(url: str, destination: Path, fetch: Callable[[str], bytes] | None = None) -> dict[str, Any]:
    """Download, verify (magic bytes; Pillow decode when available) and land atomically.  A non-PNG
    body bound for a ``.png`` name is converted to PNG with Pillow (refused without it)."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    data = (fetch or hops._download_bytes)(url)
    mime = verify_image_bytes(data)
    size = image_dimensions(data)
    try:
        from PIL import Image  # noqa: PLC0415
    except ImportError:
        Image = None  # type: ignore[assignment]
    if Image is not None:
        try:
            with Image.open(io.BytesIO(data)) as probe:
                probe.verify()
            with Image.open(io.BytesIO(data)) as image:
                size = image.size
                if destination.suffix.lower() == ".png" and mime != "image/png":
                    buffer = io.BytesIO()
                    image.save(buffer, format="PNG")
                    data, mime = buffer.getvalue(), "image/png"
        except Exception as exc:  # noqa: BLE001
            raise hops.HopsapiError(f"DOWNLOADED_IMAGE_UNDECODABLE:{type(exc).__name__}") from None
    elif destination.suffix.lower() == ".png" and mime != "image/png":
        raise hops.HopsapiError(f"DOWNLOADED_IMAGE_NOT_PNG_AND_PILLOW_UNAVAILABLE:{mime}")
    temporary = destination.with_suffix(destination.suffix + ".part")
    temporary.write_bytes(data)
    temporary.replace(destination)
    return {"path": str(destination), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "mime_type": mime, "size": list(size) if size else None}


# --------------------------------------------------------------------------- #
# aspect normalisation (owner 2026-11-19, JA-01 anime probe)
# --------------------------------------------------------------------------- #
#: gpt-image-2 answers a 1152x2048 (9:16) request with 1024x1536 (2:3): it has no true 9:16 size.  H3 renders 9:16
#: (768x1344), so a 2:3 keyframe made H3 re-compose its opening frame (probe: both characters faced the camera at 0 s
#: and turned to each other by 0.5 s).  The landed image is therefore normalised locally, for free, BEFORE anything
#: hashes, reviews or uploads it: the 2:3 frame is centre-cropped to 9:16 (864x1536 from 1024x1536).  Only the
#: sides go (7.8 % each), never the top, so heads are never cut; the payload, its fingerprint and the price are
#: unchanged, and Q1 reviews exactly the frame H3 receives.
PORTRAIT_9_16 = 9 / 16
ASPECT_TOLERANCE = 0.005
#: a landed image wider than this is not a near-9:16 answer (e.g. a square): it is left as is and reported
MAX_SIDE_CROP_FRACTION = 0.20


#: 16:9 twin (owner 2026-12-02, landscape support): a 2048x1152 request came back 1752x897 (~1.95:1, wider than
#: 16:9) at quality low; the sides are centre-cropped to 16:9.  A frame TALLER than 16:9 (e.g. a 3:2 answer) loses
#: a quarter of the excess rows at the top and three quarters at the bottom (headroom kept, nothing centred on the
#: chin).  The same MAX_SIDE_CROP_FRACTION bounds the side crop.
LANDSCAPE_16_9 = 16 / 9
_TARGET_RATIOS = {"9:16": PORTRAIT_9_16, "16:9": LANDSCAPE_16_9}


#: SQUARE_COVER_CROP_V1 (2026-12-15): after the router change (REQUIRED_ASPECT_RATIO_V1 / RESOLUTION_TIER_V1) a 9:16
#: request at the 2048x2048 tier came back as true 2048x2048 square content (ROAN E01 S3 on 10.1.101.2).  A square
#: answer to a non-square request is recorded as this finding; keyframes, start frames and location stills are then
#: cover-cropped to the requested ratio around the detected faces (InsightFace via face_deshine), else the centre, so
#: a square never reaches H3.  Identity / prop cards keep the square (callers pass square_cover=False).
SQUARE_RETURNED = "IMAGE_ASPECT_SQUARE_RETURNED"
SQUARE_TOLERANCE = 0.03


def is_square(width: int, height: int) -> bool:
    return width > 0 and height > 0 and abs(width / float(height) - 1.0) <= SQUARE_TOLERANCE


def _detect_faces(image: Any) -> list[tuple[int, int, int, int]]:
    """(x, y, w, h) face boxes from the engine's InsightFace detector (face_deshine); [] when unavailable."""
    try:
        try:
            from tools import face_deshine as _fd  # noqa: PLC0415
        except ImportError:
            import face_deshine as _fd  # type: ignore  # noqa: PLC0415
        detector = _fd.face_detector()
        if detector is None:
            return []
        import numpy as np  # noqa: PLC0415
        frame = np.asarray(image.convert("RGB"))[:, :, ::-1].copy()  # BGR, as cv2 / InsightFace expect
        return [tuple(int(v) for v in box) for box in detector(frame)]
    except Exception:  # noqa: BLE001 -- a missing detector only means a centre crop
        return []


def subject_cover_box(width: int, height: int, aspect: str,
                      faces: list[tuple[int, int, int, int]] | None = None) -> tuple[tuple[int, int, int, int], str]:
    """The largest ``aspect`` box inside width x height, centred on the union of ``faces`` (clamped to the frame),
    else on the frame centre (portrait) / upper-biased (landscape).  Returns (box, method)."""
    target = _TARGET_RATIOS[aspect]
    faces = [f for f in (faces or []) if f[2] > 0 and f[3] > 0]
    if width / float(height) > target:  # too wide: keep full height, choose the columns
        crop_w = int(round(height * target))
        crop_w -= crop_w % 2
        if faces:
            left_edge = min(f[0] for f in faces)
            right_edge = max(f[0] + f[2] for f in faces)
            centre = (left_edge + right_edge) / 2.0
            method = "SUBJECT_COVER_CROP"
        else:
            centre, method = width / 2.0, "CENTRE_COVER_CROP"
        left = int(round(min(max(centre - crop_w / 2.0, 0), width - crop_w)))
        return (left, 0, left + crop_w, height), method
    crop_h = int(round(width / target))  # too tall: keep full width, choose the rows
    crop_h -= crop_h % 2
    if faces:
        top_edge = min(f[1] for f in faces)
        bottom_edge = max(f[1] + f[3] for f in faces)
        centre = (top_edge + bottom_edge) / 2.0
        top = int(round(min(max(centre - crop_h / 2.0, 0), height - crop_h)))
        return (0, top, width, top + crop_h), "SUBJECT_COVER_CROP"
    top = (height - crop_h) // 4
    return (0, top, width, top + crop_h), "UPPER_BIASED_COVER_CROP"


#: folder beside a cropped frame that keeps the square answer when the crop cut a face
UNCUT_DIR = "_uncut_square"


def faces_cut(box: tuple[int, int, int, int], faces: list[tuple[int, int, int, int]] | None) -> int:
    """How many real faces (>= half the largest one's width) the crop ``box`` cuts or drops (E14 S02-06: two people at
    the two edges of a square; the 9:16 crop went through both faces)."""
    real = [f for f in faces or [] if f[2] > 0 and f[2] >= 0.5 * max(g[2] for g in faces)]
    return sum(1 for x, y, w, h in real if x < box[0] or y < box[1] or x + w > box[2] or y + h > box[3])


#: SQUARE_UNSTRETCH_V1 (ROAN E01 S3 on 10.1.101.2, 2026-12-15): part of the square answers are not square pictures but
#: the complete 9:16 picture scaled sideways to 2048x2048 (6 of 18 plates: faces wider than tall, a table with slab
#: legs, FACE_COUNT_ZERO).  Cropping one keeps the distortion and throws the sides away; scaling it back returns the
#: whole requested frame.  Upscaling one axis moves that axis' spectrum down by 16/9, so the two axes' spectra are
#: compared as they are and with that shift; measured margin on the 18 plates: stretched >= +0.13, true <= -0.13.
UNSTRETCH_FACTOR = 16 / 9
STRETCH_SPECTRUM_YES = 0.04
STRETCH_SPECTRUM_NO = -0.08
#: a margin this clear is never overruled by a face: a head seen from the side is narrow even when stretched (焚骨宴 E14
#: S04-01 2026-12-16: margin +0.262, profile 0.64 -> a stretched picture was cropped; 18 frames: stretched >= +0.143,
#: true -0.306)
STRETCH_SPECTRUM_CLEAR = 0.13
UPRIGHT_FACE_MAX = 0.85   # width / height (in the stretched axis' terms): no stretched upright face is this narrow
STRETCHED_FACE_MIN = 1.15


def stretch_spectrum_margin(image: Any, aspect: str = "9:16") -> float | None:
    """> 0: the square's spectra fit an ``aspect`` picture stretched to a square; < 0: a true square; None: no detail
    to measure / numpy unavailable."""
    try:
        import numpy as np  # noqa: PLC0415
    except ImportError:
        return None
    pixels = np.asarray(image.convert("L"), dtype=float)
    side = min(pixels.shape)
    if side < 256 or float(pixels.std()) < 1.0:
        return None
    pixels = pixels[:side, :side]
    if aspect == "16:9":  # stretched vertically
        pixels = pixels.T

    def profile(rows: Any) -> Any:
        rows = (rows - rows.mean(axis=1, keepdims=True)) * np.hanning(rows.shape[1])
        return np.log10((np.abs(np.fft.rfft(rows, axis=1)) ** 2).mean(axis=0) + 1e-9)

    stretched_axis, other_axis = profile(pixels), profile(pixels.T)
    count = len(stretched_axis)
    half = max(2, int(count * 0.012))

    def at(values: Any, freqs: Any) -> Any:
        return np.array([values[max(0, int(f * count) - half):int(f * count) + half + 1].mean() for f in freqs])

    freqs = np.linspace(0.12, 0.55, 40)
    measured = at(stretched_axis, freqs)
    as_is = float(np.std(measured - at(other_axis, freqs)))
    shifted = float(np.std(measured - at(other_axis, np.minimum(0.99, freqs * UNSTRETCH_FACTOR))))
    return round(as_is - shifted, 3)


def stretched_square(image: Any, aspect: str, faces: list[tuple[int, int, int, int]] | None = None
                     ) -> tuple[bool, dict[str, Any]]:
    """Is this square answer an ``aspect`` picture scaled to a square?  The spectra decide; an upright face of normal
    proportions vetoes, and a face's proportions decide when the spectra do not."""
    margin = stretch_spectrum_margin(image, aspect)
    face = max((f for f in faces or [] if f[2] > 0 and f[3] > 0), key=lambda f: f[2] * f[3], default=None)
    # in the terms of a sideways stretch (16:9: a vertical one, so the ratio is inverted)
    ratio = None if face is None else round(face[2] / face[3] if aspect != "16:9" else 0.5 * face[3] / face[2], 3)
    evidence = {"spectrum_margin": margin, "face_ratio": ratio}
    if margin is not None and margin >= STRETCH_SPECTRUM_CLEAR:
        return True, evidence
    if ratio is not None and ratio <= UPRIGHT_FACE_MAX:
        return False, evidence
    if margin is not None and margin >= STRETCH_SPECTRUM_YES:
        return True, evidence
    if margin is not None and margin <= STRETCH_SPECTRUM_NO:
        return False, evidence
    return bool(ratio is not None and ratio >= STRETCHED_FACE_MIN), evidence


def _unstretched(image: Any, aspect: str) -> Any:
    """The square scaled back to ``aspect`` along the stretched axis only (2048x2048 -> 1152x2048 / 2048x1152)."""
    from PIL import Image  # noqa: PLC0415
    width, height = image.size
    short = int(round(min(width, height) / UNSTRETCH_FACTOR))
    short -= short % 2
    return image.resize((short, height) if aspect != "16:9" else (width, short), Image.LANCZOS)


def unstretch_square_file(path: Path | str, aspect: str = "9:16") -> dict[str, Any]:
    """SQUARE_UNSTRETCH_V1 alone, in place: a stretched square is scaled back, anything else is left untouched (no
    crop).  Never raises."""
    path = Path(path)
    aspect = "16:9" if str(aspect).strip().lower().replace("x", ":") == "16:9" else "9:16"
    try:
        from PIL import Image  # noqa: PLC0415
        with Image.open(path) as image:
            image.load()
            size = list(image.size)
            if not is_square(*image.size):
                return {"status": "UNCHANGED", "original_size": size, "size": size}
            stretched, evidence = stretched_square(image, aspect, _detect_faces(image))
            note = {"finding": SQUARE_RETURNED, "original_size": size, "target_aspect": aspect,
                    "stretch_evidence": evidence}
            if not stretched:
                return {**note, "status": "UNCHANGED", "size": size}
            fixed = _unstretched(image, aspect)
            temporary = path.with_suffix(path.suffix + ".part")
            fixed.save(temporary, format="PNG")
        temporary.replace(path)
        return {**note, "status": "UNSTRETCHED", "size": list(fixed.size)}
    except Exception as exc:  # noqa: BLE001 -- never lose a paid image
        return {"status": "SKIPPED_ERROR", "error": f"{type(exc).__name__}:{str(exc)[:200]}"}


def _aspect_crop_box(width: int, height: int, aspect: str) -> tuple[str, Any, float | None]:
    """('UNCHANGED' | 'CROP' | 'TOO_WIDE', box_and_method, side_fraction) for one frame (shared by both twins)."""
    target = _TARGET_RATIOS[aspect]
    ratio = width / float(height)
    if abs(ratio - target) <= ASPECT_TOLERANCE * (target / PORTRAIT_9_16 if aspect == "16:9" else 1):
        return "UNCHANGED", None, None
    if ratio > target:
        target_w = int(round(height * target))
        target_w -= target_w % 2
        removed = (width - target_w) / float(width)
        if removed > MAX_SIDE_CROP_FRACTION:
            return "TOO_WIDE", None, round(removed, 4)
        left = (width - target_w) // 2
        return "CROP", ((left, 0, left + target_w, height), "CENTRE_CROP_SIDES"), None
    target_h = int(round(width / target))
    target_h -= target_h % 2
    if aspect == "9:16":
        return "CROP", ((0, 0, width, target_h), "TOP_ANCHORED_CROP_BOTTOM"), None
    top = (height - target_h) // 4
    return "CROP", ((0, top, width, top + target_h), "UPPER_BIASED_CROP_TOP_BOTTOM"), None


def normalise_to_aspect(path: Path | str, aspect: str = "9:16", *, square_cover: bool = False) -> dict[str, Any]:
    """Crop a landed image to a true ``aspect`` (9:16 / 16:9) in place (PNG, lossless).  Never raises.

    SQUARE_COVER_CROP_V1: a square answer is recorded (``finding`` IMAGE_ASPECT_SQUARE_RETURNED); with
    ``square_cover`` (keyframes, start frames, location stills) it is cover-cropped around the faces, else left as is
    (identity / prop cards).

    Returns ``{"status": UNCHANGED | CROPPED | SKIPPED_*, "original_size", "size", "method"}``.  Portrait: a frame
    taller than 9:16 keeps its top (heads) and loses only bottom rows.  Landscape: see LANDSCAPE_16_9."""
    path = Path(path)
    aspect = "16:9" if str(aspect).strip().lower().replace("x", ":") == "16:9" else "9:16"
    try:
        from PIL import Image  # noqa: PLC0415
    except ImportError:
        return {"status": "SKIPPED_PILLOW_UNAVAILABLE"}
    try:
        with Image.open(path) as image:
            image.load()
            width, height = image.size
            result: dict[str, Any] = {"original_size": [width, height], "target_aspect": aspect}
            square = is_square(width, height)
            faces: list[tuple[int, int, int, int]] = []
            if square:
                result["finding"] = SQUARE_RETURNED
                faces = _detect_faces(image)
                stretched, result["stretch_evidence"] = stretched_square(image, aspect, faces)
                if stretched:  # SQUARE_UNSTRETCH_V1: cards and frames alike, and nothing is cropped
                    fixed = _unstretched(image, aspect)
                    temporary = path.with_suffix(path.suffix + ".part")
                    fixed.save(temporary, format="PNG")
                    temporary.replace(path)
                    return {**result, "status": "UNSTRETCHED", "size": list(fixed.size)}
            verdict, plan, removed = _aspect_crop_box(width, height, aspect)
            if square and square_cover:
                plan = subject_cover_box(width, height, aspect, faces)
                verdict = "CROP"
                result["faces_detected"] = len(faces)
                result["faces_cut"] = faces_cut(plan[0], faces)
                if result["faces_cut"]:  # the uncut answer is kept: keyframe_face_repair.py reframes it
                    uncut = path.parent / UNCUT_DIR / path.name  # own folder: harvest globs match the stem
                    uncut.parent.mkdir(parents=True, exist_ok=True)
                    image.save(uncut, format="PNG")
                    result["uncut_original"] = str(uncut)
            if verdict == "UNCHANGED":
                return {**result, "status": "UNCHANGED", "size": [width, height]}
            if verdict == "TOO_WIDE":
                return {**result, "status": ("SKIPPED_NOT_A_NEAR_PORTRAIT_FRAME" if aspect == "9:16"
                                             else "SKIPPED_NOT_A_NEAR_LANDSCAPE_FRAME"),
                        "size": [width, height], "side_crop_fraction_needed": removed}
            box, method = plan
            cropped = image.crop(box)
            temporary = path.with_suffix(path.suffix + ".part")
            cropped.save(temporary, format="PNG")
        temporary.replace(path)
        return {**result, "status": "CROPPED", "method": method, "crop_box": list(box),
                "size": [box[2] - box[0], box[3] - box[1]]}
    except Exception as exc:  # noqa: BLE001 -- normalisation must never lose a paid image
        return {"status": "SKIPPED_ERROR", "error": f"{type(exc).__name__}:{str(exc)[:200]}"}


def normalise_portrait_9_16(path: Path | str, *, square_cover: bool = False) -> dict[str, Any]:
    """Centre-crop a landed portrait image to a true 9:16 in place (PNG, lossless).  Never raises.

    Returns ``{"status": UNCHANGED | CROPPED | SKIPPED_*, "original_size", "size", "method"}``.  A frame taller than
    9:16 keeps its top (heads) and loses only bottom rows."""
    return normalise_to_aspect(path, "9:16", square_cover=square_cover)


def aspect_bytes(data: bytes, aspect: str = "9:16") -> tuple[bytes, dict[str, Any]]:
    """Send-time twin of :func:`normalise_to_aspect` for an H3 START FRAME (@Image1) held in memory.  Returns
    (bytes to send, note); a frame needing more than MAX_SIDE_CROP_FRACTION is sent as is and reported, except a
    square (SQUARE_COVER_CROP_V1: always cover-cropped around the faces -- a square never reaches H3).  Never
    raises."""
    aspect = "16:9" if str(aspect).strip().lower().replace("x", ":") == "16:9" else "9:16"
    try:
        import io  # noqa: PLC0415
        from PIL import Image  # noqa: PLC0415
    except ImportError:
        return data, {"status": "SKIPPED_PILLOW_UNAVAILABLE"}
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            width, height = image.size
            note: dict[str, Any] = {"original_size": [width, height], "target_aspect": aspect}
            verdict, plan, removed = _aspect_crop_box(width, height, aspect)
            if is_square(width, height):
                faces = _detect_faces(image)
                stretched, evidence = stretched_square(image, aspect, faces)
                note.update({"finding": SQUARE_RETURNED, "faces_detected": len(faces), "stretch_evidence": evidence})
                if stretched:  # SQUARE_UNSTRETCH_V1
                    fixed = _unstretched(image, aspect)
                    fixed = fixed.convert("RGB") if fixed.mode not in ("RGB", "L") else fixed
                    out = io.BytesIO()
                    fixed.save(out, format="JPEG", quality=92)
                    return out.getvalue(), {**note, "status": "UNSTRETCHED", "size": list(fixed.size),
                                            "format": "JPEG"}
                plan = subject_cover_box(width, height, aspect, faces)
                verdict = "CROP"
            if verdict == "UNCHANGED":
                return data, {**note, "status": "UNCHANGED"}
            if verdict == "TOO_WIDE":
                return data, {**note, "status": ("NOT_PORTRAIT_SENT_AS_IS" if aspect == "9:16"
                                                 else "NOT_LANDSCAPE_SENT_AS_IS"),
                              "side_crop_fraction_needed": removed}
            box, method = plan
            out = io.BytesIO()
            cropped = image.crop(box)
            cropped = cropped.convert("RGB") if cropped.mode not in ("RGB", "L") else cropped
            cropped.save(out, format="JPEG", quality=92)
        return out.getvalue(), {**note, "status": "CROPPED", "method": method, "crop_box": list(box),
                                "size": [box[2] - box[0], box[3] - box[1]], "format": "JPEG"}
    except Exception as exc:  # noqa: BLE001 -- never lose the reference
        return data, {"status": "SKIPPED_ERROR", "error": f"{type(exc).__name__}:{str(exc)[:200]}"}


def portrait_9_16_bytes(data: bytes) -> tuple[bytes, dict[str, Any]]:
    """Send-time twin of :func:`normalise_portrait_9_16` for an H3 START FRAME (@Image1) held in memory (owner
    2026-11-19: two 16:9 letterboxed shots in a 9:16 episode; start frames harvested before the landing crop, through
    the Giggle route or from an approved original photo still reach H3 at 2:3 or wider).  Same rule: a near-portrait
    frame is centre-cropped to 9:16 (sides only; a taller frame loses bottom rows), a frame needing more than
    MAX_SIDE_CROP_FRACTION is left as is and reported.  Returns (bytes to send, note).  Never raises."""
    return aspect_bytes(data, "9:16")


def terminal_failed_binding(transaction: dict[str, Any]) -> bool:
    """A bound HopsAPI image task that settled as failed/cancelled (not charged, no image)."""
    return (str(transaction.get("provider") or "").lower() == PROVIDER_HOPSAPI
            and transaction.get("state") == "SUBMITTED_TASK_ID_BOUND"
            and str(transaction.get("remote_terminal_state") or transaction.get("provider_remote_status") or "").lower()
            in hops.TERMINAL_FAILED
            and not transaction.get("provider_cost_credits"))


# --------------------------------------------------------------------------- #
# provider-side 424 outages (lab E10/E11, 2026-10-30/31)
# --------------------------------------------------------------------------- #
#: A HopsAPI image task that settles status 3 with ``code: 424`` "Provider error (request id: aitk-…)"
#: at zero cost is the upstream gpt-image-2 channel refusing, not our request: E10's 27 keyframes failed
#: twice (21:37Z, 21:54Z) and then 21/27 of the byte-identical requests (same prompt sha, same reference
#: shas) completed at 22:12Z; E11 7/27 completed, 20 failed twice; at 07:4xZ on 2026-10-31 a
#: previously-completed E11 request, the failed ones and a reference-free Txt2Img "red apple" probe all
#: failed the same way.  Such failures settle within seconds; a healthy task stays processing for
#: ~60 s.  So: never fire a whole batch into an outage (canary first), and refuse a new batch while
#: the store's most recent attempts are an unbroken run of these failures (cooldown).
#: Device …1324 E01 S5 (2026-11-06): ONE task (a child stealing a steamed bun, child headshot + rotten
#: quilt refs) was rejected deterministically by the provider's content filter -- also wrapped as a
#: zero-cost 424 "Provider error" -- while the same-scale request from another machine succeeded.  Every
#: retry probed that same task, so the cooldown never ended and 35 keyframes waited forever.  A 424
#: run is an outage only when it spans at least ``OUTAGE_MIN_DISTINCT_TASKS`` different tasks; the
#: batch canary rotates to a different pending task after a 424 (submit_giggle_image_manifest).
PROVIDER_ERROR_CODE = 424
OUTAGE_MIN_FAILURES = 3
OUTAGE_MIN_DISTINCT_TASKS = 2
OUTAGE_COOLDOWN_SECONDS = 900
CANARY_WAIT_SECONDS = 75
CANARY_POLL_SECONDS = 5


def _int_setting(env_name: str, default: int, environ: dict[str, str] | None = None) -> int:
    env = os.environ if environ is None else environ
    try:
        return max(0, int(str(env.get(env_name) or "").strip()))
    except ValueError:
        return default


def is_provider_error_failure(status: dict[str, Any]) -> bool:
    """A settled status (query_task shape) or a transaction that is the uncharged upstream 424."""
    remote = str(status.get("remote_status") or status.get("provider_remote_status")
                 or status.get("remote_terminal_state") or "").lower()
    if remote not in hops.TERMINAL_FAILED:
        return False
    cost = status.get("cost", status.get("provider_cost_credits"))
    if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost > 0:
        return False
    code = status.get("provider_code", status.get("provider_failure_code"))
    text = str(status.get("error") or status.get("provider_failure") or "")
    return code == PROVIDER_ERROR_CODE or str(code) == str(PROVIDER_ERROR_CODE) or text.startswith("Provider error")


_REQUEST_ID = re.compile(r"request id:\s*([A-Za-z0-9._:-]+)", re.IGNORECASE)


def provider_request_id(text: Any) -> str | None:
    """The upstream request id inside a 424 message ("Provider error (request id: aitk-…)")."""
    match = _REQUEST_ID.search(str(text or ""))
    return match.group(1).rstrip(").") if match else None


def task_identity(path: Path, row: dict[str, Any]) -> str:
    """Which task a stored transaction belongs to (retired ``.terminal-*`` attempts included)."""
    key = str(row.get("task_key") or "").strip() or Path(path).stem.split(".terminal-")[0].split("__")[0]
    return f"{Path(path).parent.name}/{key}"


def _parse_utc(value: Any) -> float | None:
    from datetime import datetime  # noqa: PLC0415
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def recent_provider_outage(store_root: Path, *, now: float | None = None,
                           environ: dict[str, str] | None = None) -> dict[str, Any] | None:
    """The outage in force, or None.  Reads every HopsAPI image transaction under ``store_root``
    (all episodes, retired ``.terminal-*`` records included), orders the SETTLED attempts by intent
    time and looks at the trailing run after the last completed one: ``OUTAGE_MIN_FAILURES`` or more
    uncharged 424s, from at least ``OUTAGE_MIN_DISTINCT_TASKS`` different tasks, whose newest settled
    less than the cooldown ago = outage.  The same task failing again and again is that task's
    content/parameter rejection, not an outage.  Free (no network).
    Env: HOPSAPI_IMAGE_OUTAGE_COOLDOWN_SECONDS (0 disables), HOPSAPI_IMAGE_OUTAGE_MIN_FAILURES,
    HOPSAPI_IMAGE_OUTAGE_MIN_DISTINCT_TASKS."""
    import time as _time  # noqa: PLC0415
    cooldown = _int_setting("HOPSAPI_IMAGE_OUTAGE_COOLDOWN_SECONDS", OUTAGE_COOLDOWN_SECONDS, environ)
    minimum = max(1, _int_setting("HOPSAPI_IMAGE_OUTAGE_MIN_FAILURES", OUTAGE_MIN_FAILURES, environ))
    distinct = max(1, _int_setting("HOPSAPI_IMAGE_OUTAGE_MIN_DISTINCT_TASKS", OUTAGE_MIN_DISTINCT_TASKS, environ))
    if not cooldown:
        return None
    now = _time.time() if now is None else now
    settled: list[tuple[float, bool, float, str, str]] = []
    same_key = _evidence_key_fingerprint()
    for path in Path(store_root).glob("*/*.json"):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(row, dict) or str(row.get("provider") or "").lower() != PROVIDER_HOPSAPI:
            continue
        if same_key and row.get("hopsapi_key_fingerprint") != same_key:
            continue  # another key's 424s say nothing about the image key's channel
        if row.get("provider_model") != serving_model() or row.get("image_model_trial"):
            continue
        if row.get("reference_isolation_probe"):
            # tools/isolate_rejected_reference.py single-reference probes are a diagnosis of ONE task's
            # references (some fail by design); they say nothing about the provider's health.
            continue
        remote = str(row.get("provider_remote_status") or row.get("remote_terminal_state") or "").lower()
        if remote != "completed" and remote not in hops.TERMINAL_FAILED:
            continue
        started = _parse_utc(row.get("intent_recorded_at"))
        observed = _parse_utc(row.get("remote_terminal_observed_at") or row.get("provider_status_observed_at"))
        if started is None:
            continue
        settled.append((started, is_provider_error_failure(row), observed or started,
                        str(row.get("task_id") or ""), task_identity(path, row)))
    settled.sort()
    run: list[tuple[float, bool, float, str, str]] = []
    for item in reversed(settled):
        if not item[1]:
            break
        run.append(item)
    if len(run) < minimum or len({item[4] for item in run}) < distinct:
        return None
    last = max(item[2] for item in run)
    if now - last >= cooldown:
        return None
    from datetime import datetime, timezone  # noqa: PLC0415
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    return {"blocker": "HOPSAPI_IMAGE_PROVIDER_OUTAGE", "consecutive_provider_errors": len(run),
            "distinct_failed_tasks": sorted({item[4] for item in run})[:10],
            "last_failure_observed_at": iso(last), "retry_after_utc": iso(last + cooldown),
            "cooldown_seconds": cooldown, "latest_task_ids": [item[3] for item in run[:5]],
            "rule": ("the most recent HopsAPI gpt-image-2 attempts are an unbroken run of uncharged 424 "
                     "'Provider error' settlements across different tasks (upstream refusal, not the "
                     "request): no POST until retry_after_utc, then the next batch starts with one canary task")}


#: Device …1324 E01 S5 (2026-11-06, engine 842d4dd): a story about a 6-year-old girl in a poor mining
#: family had many keyframes content-rejected (each a zero-cost 424) while 14/35 keyframes of the same
#: batch and another machine's 9-reference requests succeeded in the same hour.  After a neutral rewrite
#: the two first probes (S01-01, S01-02) were rejected again and "two different tasks 424" held the other
#: 19 tasks as an outage they never were.  So two different 424 probes are only an outage when the
#: CHANNEL is broken: no HopsAPI image task in the store completed within ``HEALTH_WINDOW_SECONDS`` AND a
#: neutral reference-free Txt2Img health probe also fails (one per batch decision, its verdict cached
#: ``HEALTH_PROBE_CACHE_SECONDS`` in the store).  Healthy channel = every 424 is that task's rejection;
#: the canary keeps rotating (at most ``MAX_REJECTED_PROBES`` rejected probes, then the rest is POSTed).
HEALTH_WINDOW_SECONDS = 3600
HEALTH_PROBE_CACHE_SECONDS = 900
MAX_REJECTED_PROBES = 5
HEALTH_PROBE_TASK_KEY = "HOPSAPI-IMAGE-HEALTH-PROBE"
HEALTH_PROBE_PROMPT = "A plain grey river stone on a white table, soft daylight, photo."
HEALTH_PROBE_RESOLUTION = "1024x1024"
HEALTH_PROBE_QUALITY = "low"
HEALTH_PROBE_ESTIMATED_CREDITS = FALLBACK_MODELS.get(MODEL, 0.2)  # a flat price does not fall with the size


def _evidence_key_fingerprint() -> str | None:
    """With HOPSAPI_IMAGE_API_KEY configured, the outage / health evidence is that key's tasks only (its
    fingerprint); otherwise None = every HopsAPI image task counts (one key, unchanged behaviour)."""
    with hops.image_key_scope():
        return hops.key_fingerprint() if hops.image_key_active() else None


def _store_rows(store_root: Path):
    same_key = _evidence_key_fingerprint()
    for path in Path(store_root).glob("*/*.json"):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (isinstance(row, dict) and str(row.get("provider") or "").lower() == PROVIDER_HOPSAPI
                and row.get("provider_model") == serving_model() and not row.get("image_model_trial")
                and (not same_key or row.get("hopsapi_key_fingerprint") == same_key)):
            yield path, row


def fallback_model(config_path: str | Path | None = None, environ: dict[str, str] | None = None) -> str:
    """The series' checked fallback model (env NALU_IMAGE_FALLBACK_MODEL > generation.image_fallback_model); '' = off,
    also for a name that is not in :data:`FALLBACK_MODELS` (a typo must not stop a line)."""
    env = os.environ if environ is None else environ
    for raw in (env.get("NALU_IMAGE_FALLBACK_MODEL"), hops._generation_config(config_path, env).get("image_fallback_model")):
        value = str(raw or "").strip().lower()
        if value:
            return value if value in FALLBACK_MODELS else ""
    return ""


def fallback_after_minutes(config_path: str | Path | None = None, environ: dict[str, str] | None = None) -> int:
    env = os.environ if environ is None else environ
    try:
        return max(0, int(hops._generation_config(config_path, env).get("image_fallback_after_minutes", FALLBACK_AFTER_MINUTES)))
    except (TypeError, ValueError):
        return FALLBACK_AFTER_MINUTES


#: a create the provider turned down because the model or its own server is not there (never a content refusal)
_MODEL_REFUSED = re.compile(r"model not available|no available|HTTP 5\d\d", re.I)


def model_refused(text: Any) -> bool:
    return bool(_MODEL_REFUSED.search(str(text or "")))


def refusing_minutes(store_root: Path, *, now: float | None = None) -> float:
    """How long the MAIN model has been refusing without one success (424s and "Model not available"), from the store;
    0 when fewer than three refusals of two tasks say so or the newest is more than two hours old.  Free."""
    import time as _time  # noqa: PLC0415
    now = _time.time() if now is None else now
    refused: list[tuple[float, str]] = []
    worked = 0.0
    for path in Path(store_root).glob("*/*.json"):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(row, dict) or row.get("provider_model") != MODEL or row.get("image_model_trial") \
                or row.get("reference_isolation_probe"):
            continue
        at = _parse_utc(row.get("intent_recorded_at"))
        if at is None:
            continue
        if str(row.get("provider_remote_status") or "").lower() == "completed":
            worked = max(worked, at)
        elif is_provider_error_failure(row) or (row.get("state") == "NOT_CHARGED_RETRYABLE" and model_refused(row.get("error"))):
            refused.append((at, task_identity(path, row)))
    refused = [r for r in refused if r[0] > worked]
    if len(refused) < OUTAGE_MIN_FAILURES or len({r[1] for r in refused}) < OUTAGE_MIN_DISTINCT_TASKS \
            or now - max(r[0] for r in refused) > 7200:
        return 0.0
    return (now - min(r[0] for r in refused)) / 60


def recent_successful_task(store_root: Path, *, now: float | None = None,
                           environ: dict[str, str] | None = None) -> dict[str, Any] | None:
    """The newest HopsAPI gpt-image-2 task in the store (any episode, any task, probes included) that
    COMPLETED within ``HEALTH_WINDOW_SECONDS`` (env HOPSAPI_IMAGE_HEALTH_WINDOW_SECONDS), or None.
    Evidence that the channel works now.  Free (no network)."""
    import time as _time  # noqa: PLC0415
    window = _int_setting("HOPSAPI_IMAGE_HEALTH_WINDOW_SECONDS", HEALTH_WINDOW_SECONDS, environ)
    now = _time.time() if now is None else now
    best: tuple[float, Path, dict[str, Any]] | None = None
    for path, row in _store_rows(store_root):
        if str(row.get("provider_remote_status") or "").lower() != "completed":
            continue
        observed = _parse_utc(row.get("provider_status_observed_at") or row.get("provider_cost_recorded_at")
                              or row.get("response_recorded_at") or row.get("intent_recorded_at"))
        if observed is None or now - observed > window or observed - now > 300:
            continue
        if best is None or observed > best[0]:
            best = (observed, path, row)
    if best is None:
        return None
    return {"task_key": best[2].get("task_key"), "task_id": best[2].get("task_id"),
            "transaction": str(best[1]), "completed_observed_at": best[2].get("provider_status_observed_at"),
            "age_seconds": int(now - best[0]), "window_seconds": window}


def cached_health_probe(store_root: Path, *, now: float | None = None,
                        environ: dict[str, str] | None = None) -> dict[str, Any] | None:
    """The newest health-probe verdict in the store decided less than ``HEALTH_PROBE_CACHE_SECONDS`` ago
    (env HOPSAPI_IMAGE_HEALTH_PROBE_CACHE_SECONDS, 0 = never cached), or None.  A probe that was POSTed
    but never decided (response lost, interrupted) also counts while it is fresh: it is not re-POSTed
    and proves nothing, so it reads as not healthy."""
    import time as _time  # noqa: PLC0415
    ttl = _int_setting("HOPSAPI_IMAGE_HEALTH_PROBE_CACHE_SECONDS", HEALTH_PROBE_CACHE_SECONDS, environ)
    if not ttl:
        return None
    now = _time.time() if now is None else now
    best: tuple[float, Path, dict[str, Any]] | None = None
    for path, row in _store_rows(store_root):
        if not row.get("hopsapi_health_probe"):
            continue
        decided = _parse_utc(row.get("health_probe_decided_at") or row.get("intent_recorded_at"))
        if decided is None or now - decided >= ttl:
            continue
        if best is None or decided > best[0]:
            best = (decided, path, row)
    if best is None:
        return None
    row = best[2]
    outcome = str(row.get("health_probe_outcome") or "UNDECIDED")
    return {"outcome": outcome, "healthy": outcome == "HEALTHY", "task_id": row.get("task_id"),
            "transaction": str(best[1]), "decided_at": row.get("health_probe_decided_at"),
            "provider_request_id": provider_request_id(row.get("provider_failure")),
            "age_seconds": int(now - best[0]), "cache_seconds": ttl, "cached": True}


def health_probe_request() -> dict[str, Any]:
    """The fixed neutral Txt2Img (no references, 1024x1024, quality low) in prepare_request's shape."""
    return {"payload": build_image_request(prompt=HEALTH_PROBE_PROMPT, image_urls=[],
                                           resolution=HEALTH_PROBE_RESOLUTION, quality=HEALTH_PROBE_QUALITY,
                                           aspect_ratio="1:1"),
            "uploads": [], "reference_notes": [], "dropped_references": [],
            "resolution": HEALTH_PROBE_RESOLUTION, "quality": HEALTH_PROBE_QUALITY}


def canary_check(task_id: str, transaction: Path | None = None, *,
                 query: Callable[[str], dict[str, Any]] | None = None,
                 wait_seconds: int | None = None, poll_seconds: int = CANARY_POLL_SECONDS,
                 sleep: Callable[[float], None] | None = None,
                 clock: Callable[[], float] | None = None) -> dict[str, Any]:
    """Poll ONE freshly bound task (free GETs) before the rest of a batch is POSTed.

    PROVIDER_ERROR when it settles as the uncharged 424 (the settlement is written onto its
    transaction so the next attempt retires it); HEALTHY when it completes or is still queued /
    processing after ``wait_seconds`` (424s settle within seconds); OTHER for any other terminal
    failure or an unreadable status (the batch proceeds: that is not an outage signal)."""
    import time as _time  # noqa: PLC0415
    query = query or query_task
    sleep = sleep or _time.sleep
    clock = clock or _time.monotonic
    wait = _int_setting("HOPSAPI_IMAGE_CANARY_WAIT_SECONDS", CANARY_WAIT_SECONDS) if wait_seconds is None else wait_seconds
    deadline = clock() + wait
    status: dict[str, Any] = {}
    while True:
        try:
            status = query(task_id)
        except hops.HopsapiError as exc:
            status = {"remote_status": "unknown", "error": str(exc)[:200]}
        remote = str(status.get("remote_status") or "unknown")
        if remote == "completed":
            return {"outcome": "HEALTHY", "task_id": task_id, "remote_status": remote}
        if remote in hops.TERMINAL_FAILED:
            if transaction is not None:
                record_settlement(Path(transaction), task_id, status,
                                  now=_time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime()))
            outcome = "PROVIDER_ERROR" if is_provider_error_failure(status) else "OTHER"
            return {"outcome": outcome, "task_id": task_id, "remote_status": remote,
                    "provider_code": status.get("provider_code"), "error": status.get("error"),
                    "provider_request_id": provider_request_id(status.get("error"))}
        if clock() >= deadline:
            return {"outcome": "HEALTHY", "task_id": task_id, "remote_status": remote,
                    "note": f"still {remote} after {wait}s (a 424 settles within seconds)"}
        sleep(poll_seconds)


def retire_terminal_failed(path: Path, transaction: dict[str, Any]) -> Path | None:
    """Move a terminal-failed (uncharged) bound HopsAPI image transaction aside so the same
    fingerprint may POST a new attempt; the retired record stays in the store for the ledger.
    Returns the retired path, or None when the transaction is not terminal-failed."""
    if not terminal_failed_binding(transaction):
        return None
    task_id = re.sub(r"[^A-Za-z0-9._-]+", "-", str(transaction.get("task_id") or "unknown"))
    retired = Path(path).with_name(f"{Path(path).stem}.terminal-{task_id}.json")
    os.replace(path, retired)
    return retired


# --------------------------------------------------------------------------- #
# Giggle-shaped adapters (giggle_api_client.generate_image / query_task callers)
# --------------------------------------------------------------------------- #
GIGGLE_STATUS = {"completed": "completed", "failed": "failed", "cancelled": "cancelled",
                 "queued": "pending", "processing": "processing", "unknown": "unknown"}


def giggle_shaped_status(status: dict[str, Any]) -> dict[str, Any]:
    return {"code": 200, "provider": PROVIDER_HOPSAPI,
            "data": {"task_id": status.get("task_id"), "status": GIGGLE_STATUS.get(status.get("remote_status"), "unknown"),
                     "urls": list(status.get("urls") or []), "cost": status.get("cost"),
                     "error": status.get("error")}}


def generate_image_compat(*, prompt: str, reference_paths: list[Any], aspect_ratio: Any, resolution: Any,
                          task_key: str = "image") -> dict[str, Any]:
    """One image through HopsAPI for a caller written against Giggle's response shape
    ({data:{task_id}}).  The caller still owns its own transaction record."""
    prepared = prepare_request(prompt=prompt, reference_paths=reference_paths, aspect_ratio=aspect_ratio,
                               resolution=resolution, task_key=task_key)
    response = create_image_task(prepared["payload"])
    return {"code": 200, "provider": PROVIDER_HOPSAPI, "data": {"task_id": str(response["task_id"])},
            "hopsapi_request": intent_fields(prepared)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HopsAPI image provider helper (no network for these commands).")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("resolve-provider", help="print hopsapi|giggle (env > qingshan.json > key presence)")
    est = sub.add_parser("estimate", help="planning credits for N gpt-image-2 images via HopsAPI")
    est.add_argument("--images", type=int, required=True)
    size = sub.add_parser("size", help="provider pixel size for an engine aspect")
    size.add_argument("--aspect-ratio", default="9:16")
    size.add_argument("--resolution", default=None)
    args = parser.parse_args(argv)
    if args.cmd == "resolve-provider":
        print(image_provider())
        return 0
    if args.cmd == "size":
        print(map_resolution(args.aspect_ratio, args.resolution))
        return 0
    print(json.dumps({"planned_credits": estimated_batch_credits(args.images),
                      "credits_per_image": str(credits_per_image()), "quality": image_quality()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
