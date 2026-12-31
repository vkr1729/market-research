"""Veo 3.1 b-roll cache (inline bytes, 4|6|8s, 24fps, bt709) and local Lato thumbnail compositor."""

from __future__ import annotations

import filecmp
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from .config import ROOT, VideoConfig
from .gcp import VertexClientPool

VEO_PROMPTS: dict[str, tuple[str, int]] = {
    "opening_horizon": (
        "Slow cinematic aerial pan over calm dark ocean water reflecting opposing warm amber and cool teal horizon light at dusk, minimalist editorial film photography, zero text, zero numbers, zero logos, zero charts, zero people.",
        6,
    ),
    "closing_desk": (
        "Slow moody dolly shot across a dark minimalist walnut and slate architectural desk illuminated by soft twilight window glow, subtle shallow depth of field, institutional documentary mood, zero text, zero screens, zero logos, zero people.",
        6,
    ),
    "macro_liquidity": (
        "Dark macro slow-motion ribbons of deep obsidian water catching subtle silver-blue caustic light patterns, calm atmospheric motion, zero text, zero numbers, zero logos, zero charts.",
        6,
    ),
    "gold_vault": (
        "Slow serene camera glide past warm sunlit architectural limestone walls and softly brushed muted brass panels in gentle daylight shadows, calm editorial documentary atmosphere, zero text, zero numbers, zero coins with markings, zero logos, zero charts, zero people.",
        6,
    ),
    "equities_hall": (
        "Warm daylight neoclassical exchange atrium with grand pale travertine hall, tall quiet arched windows casting soft diagonal light, subtle slow dolly glide forward, calm institutional documentary mood, zero text, zero numbers, zero logos, zero charts, zero screens, zero people.",
        6,
    ),
    "rates_treasury": (
        "Stately pale limestone treasury portico columns catching crisp late-afternoon sunlight, gentle architectural shadow play, subtle slow lateral pan, calm editorial documentary look, zero text, zero numbers, zero logos, zero charts, zero flags with text, zero people.",
        6,
    ),
    "credit_bridge": (
        "Calm architectural limestone-and-steel suspension bridge spanning a quiet misty river at soft golden dawn, subtle slow aerial drift, warm muted documentary tone, zero text, zero numbers, zero logos, zero charts, zero people.",
        6,
    ),
    "global_globe": (
        "Serene sunlit library gallery with warm oak tables and a soft brushed-brass architectural globe in shallow depth of field, calm slow lateral glide, warm editorial documentary photography, zero text, zero country labels, zero numbers, zero logos, zero charts, zero people.",
        6,
    ),
    "atrium_dawn": (
        "Slow meditative glide past tall muted limestone colonnade arches in an empty neoclassical atrium at soft dawn, warm archival stone light casting subtle diagonal shafts across pale travertine floors, calm editorial documentary atmosphere, zero text, zero numbers, zero logos, zero charts, zero people.",
        4,
    ),
}

_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/lato/Lato-Black.ttf",
    "/usr/share/fonts/truetype/lato/Lato-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)


def _pick_font(size: int) -> Any:
    from PIL import ImageFont

    for fp in _FONT_CANDIDATES:
        if Path(fp).exists():
            return ImageFont.truetype(fp, size)
    return ImageFont.load_default()


def veo_rate_usd(model: str, resolution: str = "720p", *, has_audio: bool = False) -> float:
    """Vertex AI `us-central1` per-second rate keyed by `(model_tier, resolution, has_audio)`."""
    m = (model or "").lower()
    res = (resolution or "720p").lower()
    is_1080 = res == "1080p"
    if "lite" in m:
        if has_audio:
            return 0.08 if is_1080 else 0.05
        return 0.05 if is_1080 else 0.03
    if "fast" in m:
        if has_audio:
            return 0.15 if is_1080 else 0.10
        return 0.10 if is_1080 else 0.08
    return 0.40 if has_audio else 0.20


def probe_veo_durations_frames(veo_dir: Path, *, fps: int = 24) -> dict[str, int]:
    """Probe each staged Veo MP4 duration via `ffprobe` and convert to frame count."""
    out: dict[str, int] = {}
    if not veo_dir.exists():
        return out
    for mp4 in sorted(veo_dir.glob("*.mp4")):
        if mp4.name.startswith("."):
            continue
        res = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(mp4),
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        dur_s = float(res)
        if dur_s > 0:
            out[mp4.stem] = max(1, round(dur_s * fps))
    return out


def transcode_veo_clip(src_mp4: Path, dst_mp4: Path, *, width: int = 1920, height: int = 1080, fps: int = 24) -> Path:
    """Conform Veo clip atomically to muted 1080p24 H.264 with short GOP and complete bt709 VUI tags."""
    dst_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp4 = dst_mp4.with_name(f".{dst_mp4.stem}.{os.getpid()}.tmp.mp4")
    try:
        subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(src_mp4),
                "-an",
                "-vf", f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},fps={fps}",
                "-c:v", "libx264", "-crf", "20", "-preset", "medium", "-g", str(fps),
                "-pix_fmt", "yuv420p",
                "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709",
                "-movflags", "+faststart",
                str(tmp_mp4),
            ],
            check=True,
        )
        os.replace(tmp_mp4, dst_mp4)
        return dst_mp4
    finally:
        tmp_mp4.unlink(missing_ok=True)


def ensure_veo_clip(
    theme: str,
    pool: VertexClientPool,
    cfg: VideoConfig,
    *,
    model: str | None = None,
    duration_seconds: int | None = None,
    resolution: str = "720p",
    public_veo_dir: Path | None = None,
    week: str = "",
) -> Path:
    """Return cached conformed MP4 path for `(theme, dur, resolution, model)`, generating only if absent."""
    if theme not in VEO_PROMPTS:
        raise KeyError(f"Unknown Veo theme {theme!r}; expected one of {sorted(VEO_PROMPTS)}")
    prompt, default_dur = VEO_PROMPTS[theme]
    dur = default_dur if duration_seconds is None else duration_seconds
    if dur not in (4, 6, 8):
        raise ValueError(f"Veo 3.1 duration_seconds must be 4, 6, or 8 (got {dur}).")

    use_model = cfg.models.veo if model is None else model
    model_tag = re.sub(r"[^a-z0-9-]+", "-", use_model.lower()).strip("-")
    cache_dir = ROOT / cfg.cache.veo_cache_dir
    raw_mp4 = cache_dir / f"{theme}_{dur}s_{resolution}_{model_tag}.{os.getpid()}.raw.mp4"
    clean_mp4 = cache_dir / f"{theme}_{dur}s_{resolution}_{model_tag}.mp4"
    if not clean_mp4.exists():
        rate_usd = veo_rate_usd(use_model, resolution, has_audio=False)
        est_cost_usd = round(dur * rate_usd, 6)

        def _call(client: Any, _profile: Any) -> bytes:
            from google.genai import types

            op = client.models.generate_videos(
                model=use_model,
                source=types.GenerateVideosSource(prompt=prompt),
                config=types.GenerateVideosConfig(
                    aspect_ratio="16:9",
                    duration_seconds=dur,
                    generate_audio=False,
                    resolution=resolution,
                ),
            )
            for _ in range(60):
                if op.done:
                    break
                time.sleep(5)
                op = client.operations.get(op)
            if not op.done or getattr(op, "error", None):
                raise RuntimeError(f"Veo generation failed for {theme}: {getattr(op, 'error', 'timeout')}")
            vid = op.response.generated_videos[0].video
            data = getattr(vid, "video_bytes", None)
            if not data:
                raise RuntimeError(f"Veo returned no inline video_bytes (uri={getattr(vid, 'uri', None)}). Configure GCS fallback.")
            return bytes(data)

        mp4_bytes, _ = pool.run(
            kind="veo",
            model=use_model,
            location=cfg.models.veo_location,
            est_cost_usd=est_cost_usd,
            fn=_call,
            week=week,
            meta={"theme": theme, "duration_s": dur, "resolution": resolution},
        )
        cache_dir.mkdir(parents=True, exist_ok=True)
        raw_mp4.write_bytes(mp4_bytes)
        try:
            transcode_veo_clip(raw_mp4, clean_mp4, width=cfg.episode.width, height=cfg.episode.height, fps=cfg.episode.fps)
        finally:
            raw_mp4.unlink(missing_ok=True)

    if public_veo_dir is not None:
        public_veo_dir.mkdir(parents=True, exist_ok=True)
        staged = public_veo_dir / f"{theme}.mp4"
        if not staged.exists() or not filecmp.cmp(clean_mp4, staged, shallow=False):
            tmp_staged = staged.with_name(f".{staged.stem}.{os.getpid()}.tmp.mp4")
            try:
                shutil.copy2(clean_mp4, tmp_staged)
                os.replace(tmp_staged, staged)
            finally:
                tmp_staged.unlink(missing_ok=True)
        return staged
    return clean_mp4


def render_thumbnail(
    backdrop_path: Path,
    *,
    hook_words: str,
    badge_text: str,
    out_png: Path,
    out_jpg: Path | None = None,
    max_jpg_bytes: int = 200_000,
) -> tuple[Path, Path | None]:
    """Composite crisp text-free backdrop + 3–4 word Lato hook + single giant badge (1280×720)."""
    from PIL import Image, ImageDraw

    W, H = 1280, 720
    img = Image.open(backdrop_path).convert("RGBA")
    # Cover-crop to 16:9 1280x720
    src_ratio = img.width / img.height
    dst_ratio = W / H
    if src_ratio > dst_ratio:
        new_w = int(img.height * dst_ratio)
        left = (img.width - new_w) // 2
        img = img.crop((left, 0, left + new_w, img.height))
    elif src_ratio < dst_ratio:
        new_h = int(img.width / dst_ratio)
        top = (img.height - new_h) // 2
        img = img.crop((0, top, img.width, top + new_h))
    img = img.resize((W, H), Image.Resampling.LANCZOS)

    # Dark left-to-right gradient scrim so typography pops at 160x90px.
    scrim = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(scrim)
    for x in range(W):
        alpha = int(max(0.0, min(1.0, 1.0 - x / (W * 0.92))) * 210)
        sd.line([(x, 0), (x, H)], fill=(11, 14, 20, alpha))
    img = Image.alpha_composite(img, scrim)

    draw = ImageDraw.Draw(img)
    # 1 giant badge top-left (leaves bottom-right clear of YT timestamp pill!)
    if badge_text:
        bx0, by0 = 68, 66
        pad_x, pad_y = 28, 16
        max_badge_w = W - bx0 * 2 - pad_x * 2
        bsize = 54
        bfont = _pick_font(bsize)
        bb = draw.textbbox((0, 0), badge_text, font=bfont)
        while bsize > 28 and (bb[2] - bb[0]) > max_badge_w:
            bsize -= 4
            bfont = _pick_font(bsize)
            bb = draw.textbbox((0, 0), badge_text, font=bfont)
        bw, bh = bb[2] - bb[0], bb[3] - bb[1]
        draw.rounded_rectangle(
            [bx0, by0, bx0 + bw + pad_x * 2, by0 + bh + pad_y * 2],
            radius=16,
            fill=(45, 212, 191, 240),  # Okabe-Ito-shifted teal
        )
        draw.text((bx0 + pad_x, by0 + pad_y - bb[1]), badge_text, font=bfont, fill=(11, 14, 20, 255))

    # 3-4 word stacked headline (max 2 lines), auto-shrunk to fit long words safely.
    words = hook_words.upper().split()
    mid = max(1, len(words) // 2) if len(words) >= 3 else len(words)
    lines = [" ".join(words[:mid])]
    if mid < len(words):
        lines.append(" ".join(words[mid:]))
    stroke_w = 7
    max_text_w = W - 70 - 60
    hsize = 124 if len(lines) == 2 else 138
    hfont = _pick_font(hsize)
    while hsize > 48:
        widest = max(
            (draw.textbbox((0, 0), ln, font=hfont, stroke_width=stroke_w)[2] for ln in lines),
            default=0,
        )
        if widest <= max_text_w:
            break
        hsize -= 4
        hfont = _pick_font(hsize)
    line_step = max(int(hsize * 1.18), 64)
    y = 240
    for idx, line in enumerate(lines):
        color = (248, 250, 252, 255) if idx == 0 else (251, 146, 60, 255)  # off-white + amber
        draw.text((70, y), line, font=hfont, fill=color, stroke_width=stroke_w, stroke_fill=(11, 14, 20, 235))
        y += line_step

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out_png, "PNG", optimize=True)

    saved_jpg: Path | None = None
    if out_jpg is not None:
        out_jpg.parent.mkdir(parents=True, exist_ok=True)
        rgb = img.convert("RGB")
        for q in (88, 80, 72, 64, 56):
            rgb.save(out_jpg, "JPEG", quality=q, optimize=True)
            if out_jpg.stat().st_size <= max_jpg_bytes:
                break
        saved_jpg = out_jpg
    return out_png, saved_jpg
