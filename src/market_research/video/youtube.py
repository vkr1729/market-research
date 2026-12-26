"""YouTube Data API v3 resumable uploader (OAuth In Production, `containsSyntheticMedia=True`)."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import YouTubeConfig

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
MAX_THUMBNAIL_BYTES = 2 * 1024 * 1024


def _atomic_write_text(path: Path, text: str, *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.stem}.{os.getpid()}.tmp{path.suffix}")
    try:
        if mode is not None:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
            os.chmod(tmp, mode)
        else:
            tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def sanitize_text(text: str, max_len: int) -> str:
    """Strip disallowed YouTube angle brackets `<`/`>` and trim safely to `max_len`."""
    cleaned = str(text).replace("<", "").replace(">", "").strip()
    return cleaned[:max_len]


def trim_tags(tags: list[Any], max_total_chars: int = 500) -> list[str]:
    """Deduplicate, coerce safely, drop <2-char / >100-char tags, and honor YouTube's 500-char cap."""
    out: list[str] = []
    seen: set[str] = set()
    used = 0
    for raw in tags:
        if raw is None or isinstance(raw, bool):
            continue
        cleaned = str(raw).replace("<", "").replace(">", "").strip()
        if len(cleaned) < 2 or len(cleaned) > 100:
            continue
        t = cleaned
        low = t.lower()
        if low in seen:
            continue
        # Quotes around multi-word tags count +2 chars, commas count +1.
        cost = len(t) + (2 if " " in t else 0) + (1 if out else 0)
        if used + cost > max_total_chars:
            break
        out.append(t)
        seen.add(low)
        used += cost
    return out


def build_description(
    *,
    summary: str,
    chapters_text: str,
    dashboard_url: str,
    week: str,
) -> str:
    parts = [
        summary.strip(),
        "",
        "Chapters",
        chapters_text.strip(),
        "",
        f"Full interactive dashboard, 106-series appendix & source links ({week}):",
        dashboard_url,
        "",
        "Disclosure: Educational macro & market-structure analysis only — not investment advice or a solicitation. "
        "Narration and selected b-roll/artwork include AI-assisted synthetic media.",
    ]
    return sanitize_text("\n".join(parts), 5000)


def _load_youtube_service(cfg: YouTubeConfig) -> Any:
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    secret_path = Path(cfg.client_secret_file).expanduser()
    token_path = Path(cfg.token_file).expanduser()
    creds: Credentials | None = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not secret_path.exists():
                raise FileNotFoundError(f"YouTube OAuth client JSON missing: {secret_path}")
            flow = InstalledAppFlow.from_client_secrets_file(str(secret_path), SCOPES)
            creds = flow.run_local_server(port=0)
        token_path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(token_path.parent, 0o700)
        _atomic_write_text(token_path, creds.to_json(), mode=0o600)
    return build("youtube", "v3", credentials=creds)


def upload_episode(
    *,
    video_path: Path,
    thumbnail_path: Path | None,
    captions_path: Path | None,
    title: str,
    description: str,
    tags: list[Any],
    privacy: str,
    cfg: YouTubeConfig,
    out_manifest: Path,
    week: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Upload MP4 + thumbnail + SRT captions and write `published.json` safely."""
    safe_title = sanitize_text(title, 100)
    safe_desc = sanitize_text(description, 5000)
    safe_tags = trim_tags(tags)
    if privacy not in ("public", "unlisted", "private"):
        raise ValueError(f"Invalid YouTube privacy status: {privacy!r}")

    if thumbnail_path is not None and thumbnail_path.exists():
        thumb_size = thumbnail_path.stat().st_size
        if thumb_size > MAX_THUMBNAIL_BYTES:
            raise ValueError(
                f"Thumbnail exceeds YouTube 2 MB limit ({thumb_size:,} > {MAX_THUMBNAIL_BYTES:,} bytes): {thumbnail_path}"
            )

    if dry_run:
        return {
            "dry_run": True,
            "week": week,
            "title": safe_title,
            "privacy_requested": privacy,
            "tags_count": len(safe_tags),
            "description_len": len(safe_desc),
            "contains_synthetic_media": bool(cfg.contains_synthetic_media),
        }

    from googleapiclient.http import MediaFileUpload

    yt = _load_youtube_service(cfg)
    body = {
        "snippet": {
            "title": safe_title,
            "description": safe_desc,
            "tags": safe_tags,
            "categoryId": cfg.category_id,
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": bool(cfg.contains_synthetic_media),
        },
    }
    media = MediaFileUpload(str(video_path), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = None
    while resp is None:
        _status, resp = req.next_chunk()

    if not isinstance(resp, dict) or not resp.get("id"):
        raise RuntimeError(f"YouTube videos.insert returned unexpected payload: {resp!r}")
    vid_id = str(resp["id"])
    if not VIDEO_ID_RE.match(vid_id):
        raise RuntimeError(f"Unexpected YouTube video ID returned: {vid_id!r}")
    actual_privacy = str((resp.get("status") or {}).get("privacyStatus", ""))
    warnings: list[str] = []
    if actual_privacy != privacy:
        warnings.append(
            f"YouTube returned privacyStatus={actual_privacy!r} (requested {privacy!r}). "
            "Unverified API projects may lock uploads to 'private' until completing the YouTube API Compliance Audit."
        )

    # Persist published.json immediately after videos.insert so follow-up failures cannot orphan/duplicate.
    published: dict[str, Any] = {
        "week": week,
        "video_id": vid_id,
        "url": f"https://www.youtube.com/watch?v={vid_id}",
        "title": safe_title,
        "privacy_requested": privacy,
        "privacy_actual": actual_privacy,
        "thumbnail_uploaded": False,
        "captions_uploaded": False,
        "warning": " | ".join(warnings),
        "published_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    _atomic_write_text(out_manifest, json.dumps(published, indent=2))

    if thumbnail_path is not None and thumbnail_path.exists():
        mime = "image/jpeg" if thumbnail_path.suffix.lower() in (".jpg", ".jpeg") else "image/png"
        try:
            yt.thumbnails().set(
                videoId=vid_id,
                media_body=MediaFileUpload(str(thumbnail_path), mimetype=mime),
            ).execute()
            published["thumbnail_uploaded"] = True
        except Exception as exc:  # noqa: BLE001 — preserve published.json after live video insert
            warnings.append(f"thumbnail upload failed: {type(exc).__name__}: {exc}")

    if captions_path is not None and captions_path.exists():
        try:
            yt.captions().insert(
                part="snippet",
                body={
                    "snippet": {
                        "videoId": vid_id,
                        "language": "en",
                        "name": "English",
                        "isDraft": False,
                    }
                },
                media_body=MediaFileUpload(str(captions_path), mimetype="application/x-subrip"),
            ).execute()
            published["captions_uploaded"] = True
        except Exception as exc:  # noqa: BLE001 — preserve published.json after live video insert
            warnings.append(f"captions upload failed: {type(exc).__name__}: {exc}")

    published["warning"] = " | ".join(warnings)
    _atomic_write_text(out_manifest, json.dumps(published, indent=2))
    return published
