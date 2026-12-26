"""Typed loader for `config/video.toml` (no secrets or billing account IDs)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG_PATH = ROOT / "config" / "video.toml"


@dataclass(frozen=True)
class GcpProfile:
    name: str
    project_id: str
    quota_project_id: str
    currency: str
    monthly_budget: float
    breaker_limit: float
    adc_file: str
    enabled: bool = True
    earliest_expiry: str | None = None
    notes: str = ""

    @property
    def resolved_adc_path(self) -> Path:
        return Path(self.adc_file).expanduser()


@dataclass(frozen=True)
class ModelsConfig:
    script_backend: str = "agy"
    script_agy_model: str = "gemini-helium-xhigh"
    script_vertex_fallback: str = "gemini-4-neon"
    script_vertex_location: str = "global"
    tts: str = "gemini-3.8-flash-tts"
    tts_location: str = "global"
    veo: str = "veo-3.1-fast-generate-001"
    veo_canary: str = "veo-3.1-lite-generate-001"
    veo_location: str = "us-central1"
    image: str = "gemini-3-pro-image"
    image_location: str = "global"


@dataclass(frozen=True)
class VoicesConfig:
    strategist: str = "Charon"
    skeptic: str = "Kore"
    strategist_style: str = ""
    skeptic_style: str = ""


@dataclass(frozen=True)
class EpisodeConfig:
    width: int = 1920
    height: int = 1080
    fps: int = 24
    sample_rate: int = 48000
    min_words: int = 1150
    max_words: int = 1480
    target_runtime_min_s: int = 540
    target_runtime_max_s: int = 720
    caption_max_chars_per_line: int = 42
    caption_max_lines: int = 2
    caption_safe_bottom_px: int = 180
    pause_same_speaker_ms: int = 180
    pause_turn_handoff_ms: int = 320
    pause_act_break_ms: int = 900
    end_slate_hold_ms: int = 15000
    veo_max_total_s: int = 75
    schema_version: str = "1.0"
    act_word_caps: dict[str, int] = field(default_factory=dict)
    pronounce_hints: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class CacheConfig:
    ledger_path: str = ".cache/video_assets/usage_ledger.jsonl"
    tts_cache_dir: str = ".cache/video_assets/tts"
    veo_cache_dir: str = ".cache/video_assets/veo"
    backdrop_cache_dir: str = ".cache/video_assets/backdrops"


@dataclass(frozen=True)
class YouTubeConfig:
    category_id: str = "27"
    default_privacy: str = "unlisted"
    contains_synthetic_media: bool = True
    dashboard_url: str = "https://weekly-market-dashboard.vercel.app"
    client_secret_file: str = "~/.config/market_research/youtube_client_secret.json"
    token_file: str = "~/.config/market_research/youtube_token.json"


@dataclass(frozen=True)
class VideoConfig:
    models: ModelsConfig
    voices: VoicesConfig
    episode: EpisodeConfig
    cache: CacheConfig
    youtube: YouTubeConfig
    gcp_profiles: tuple[GcpProfile, ...]


def load_video_config(path: Path | None = None) -> VideoConfig:
    cfg_path = DEFAULT_CONFIG_PATH if path is None else path
    raw = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    ep_raw = dict(raw.get("episode", {}))
    caps_raw = {str(k): int(v) for k, v in (ep_raw.pop("act_word_caps", {}) or {}).items()}
    hints_raw = {str(k): str(v) for k, v in (ep_raw.pop("pronounce_hints", {}) or {}).items()}
    profiles = tuple(GcpProfile(**p) for p in raw.get("gcp_profiles", []))
    return VideoConfig(
        models=ModelsConfig(**raw.get("models", {})),
        voices=VoicesConfig(**raw.get("voices", {})),
        episode=EpisodeConfig(**ep_raw, act_word_caps=caps_raw, pronounce_hints=hints_raw),
        cache=CacheConfig(**raw.get("cache", {})),
        youtube=YouTubeConfig(**raw.get("youtube", {})),
        gcp_profiles=profiles,
    )
