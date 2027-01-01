"""YouTube Data API v3 resumable uploader, playlist registry, privacy flip & desk pruning."""

from __future__ import annotations

import json
import os
import re
import time
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import DESK_IDS, ROOT, YouTubeConfig

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
MAX_THUMBNAIL_BYTES = 2 * 1024 * 1024
DEFAULT_PLAYLIST_REGISTRY = ROOT / ".cache" / "video_assets" / "youtube_playlists.json"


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


def _read_json_dict(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None
    return data if isinstance(data, dict) else None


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
    page_url: str | None = None,
    appendix_label: str | None = None,
    include_disclaimer: bool = True,
) -> str:
    link_url = page_url or dashboard_url
    if appendix_label:
        header = f"{appendix_label} ({week}):"
    elif page_url:
        header = f"Full essay, schematic, charts & source links ({week}):"
    else:
        header = f"Full interactive dashboard, 106-series appendix & source links ({week}):"
    parts = [
        summary.strip(),
        "",
        "Chapters",
        chapters_text.strip(),
        "",
        header,
        link_url,
    ]
    if include_disclaimer:
        parts.extend([
            "",
            "Disclosure: Educational macro & market-structure analysis only — not investment advice or a solicitation. "
            "Narration and selected b-roll/artwork include AI-assisted synthetic media.",
        ])
    return sanitize_text("\n".join(parts), 5000)


class LoginExpired(RuntimeError):
    """The saved YouTube login no longer works and nobody is there to sign in."""


class QuotaExceeded(RuntimeError):
    """YouTube API daily quota exhausted; wait until after midnight Pacific time."""


def _is_yt_quota_error(exc: BaseException) -> bool:
    txt = str(exc)
    content = getattr(exc, "content", b"")
    raw = content.decode("utf-8", "ignore") if isinstance(content, (bytes, bytearray)) else str(content)
    blob = txt + " " + raw
    return "quotaExceeded" in blob or "dailyLimitExceeded" in blob


def _yt_retry(fn: Any, *, tries: int = 3) -> Any:
    """Retry transient YouTube API errors (L6). Never swallow QuotaExceeded or LoginExpired."""
    import time
    try:
        from google.auth.exceptions import RefreshError
    except ImportError:
        RefreshError = ()  # type: ignore[assignment,misc]
    last_exc: Exception | None = None
    for attempt in range(tries):
        try:
            return fn()
        except (LoginExpired, QuotaExceeded):
            raise
        except Exception as exc:  # noqa: BLE001 — googleapiclient raises HttpError/OSError variants
            if RefreshError and isinstance(exc, RefreshError):
                raise LoginExpired("YouTube login refresh failed. Run `uv run mr youtube-login` once.") from exc
            if _is_yt_quota_error(exc):
                raise QuotaExceeded(str(exc)) from exc
            status = getattr(getattr(exc, "resp", None), "status", None)
            if status == 401:
                raise LoginExpired("YouTube returned HTTP 401. Run `uv run mr youtube-login` once.") from exc
            transient = isinstance(exc, OSError) or status in (429, 500, 502, 503, 504)
            if not transient or attempt + 1 >= tries:
                raise
            last_exc = exc
            time.sleep(2 ** attempt)
    assert last_exc is not None
    raise last_exc


def _load_youtube_service(cfg: YouTubeConfig, *, interactive: bool | None = None) -> Any:
    interactive = os.environ.get("MR_UNATTENDED") != "1" if interactive is None else interactive
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    raw_secret = (cfg.client_secret_file or "").strip()
    raw_token = (cfg.token_file or "").strip()
    secret_path = Path(raw_secret).expanduser() if raw_secret else None
    token_path = Path(raw_token).expanduser() if raw_token else None
    if token_path is None:
        raise LoginExpired("YouTube token_file is not configured.")
    creds: Credentials | None = None
    if token_path.is_file():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except RefreshError as exc:
                raise LoginExpired("YouTube refused the saved login. Run `uv run mr youtube-login` once.") from exc
        elif not interactive:
            raise LoginExpired("No usable YouTube login is saved. Run `uv run mr youtube-login` once.")
        else:
            if secret_path is None or not secret_path.is_file():
                raise FileNotFoundError(f"YouTube OAuth client JSON missing: {secret_path}")
            flow = InstalledAppFlow.from_client_secrets_file(str(secret_path), SCOPES)
            creds = flow.run_local_server(port=0)
        token_path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(token_path.parent, 0o700)
        _atomic_write_text(token_path, creds.to_json(), mode=0o600)
    return build("youtube", "v3", credentials=creds)


def ensure_playlist(
    yt: Any,
    *,
    desk_id: str,
    title: str,
    description: str = "",
    registry_path: Path = DEFAULT_PLAYLIST_REGISTRY,
    privacy: str = "public",
) -> str:
    """Resolve `<desk_id>` playlist via local registry → `playlists.list(mine=True)` → `playlists.insert`."""
    safe_title = sanitize_text(title, 150)
    registry = _read_json_dict(registry_path) or {}
    cached = registry.get(desk_id)
    if isinstance(cached, str) and cached.strip():
        return cached.strip()

    # Check existing channel playlists before inserting (1 unit vs 50 units, avoids duplicates).
    want_low = safe_title.lower()
    page_token: str | None = None
    while True:
        kwargs: dict[str, Any] = {"part": "snippet", "mine": True, "maxResults": 50}
        if page_token:
            kwargs["pageToken"] = page_token
        resp = _yt_retry(lambda kw=kwargs: yt.playlists().list(**kw).execute())
        for item in resp.get("items") or []:
            if not isinstance(item, dict):
                continue
            item_title = str((item.get("snippet") or {}).get("title", "")).strip()
            item_id = str(item.get("id", "")).strip()
            if item_id and item_title.lower() == want_low:
                registry[desk_id] = item_id
                _atomic_write_text(registry_path, json.dumps(registry, indent=2))
                return item_id
        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    created = _yt_retry(lambda: yt.playlists().insert(
        part="snippet,status",
        body={
            "snippet": {
                "title": safe_title,
                "description": sanitize_text(description, 5000),
            },
            "status": {"privacyStatus": privacy},
        },
    ).execute())
    playlist_id = str((created or {}).get("id", "")).strip()
    if not playlist_id:
        raise RuntimeError(f"YouTube playlists.insert returned unexpected payload: {created!r}")
    registry[desk_id] = playlist_id
    _atomic_write_text(registry_path, json.dumps(registry, indent=2))
    return playlist_id


PLAYLIST_NOT_FOUND_BACKOFFS_S: tuple[float, ...] = (3.0, 6.0, 10.0)


def _is_playlist_not_found_404(exc: Exception) -> bool:
    """Return True strictly for YouTube HTTP 404 `playlistNotFound` replication-lag errors."""
    status = getattr(getattr(exc, "resp", None), "status", None)
    if status != 404:
        return False
    msg = str(exc)
    if "playlistNotFound" in msg:
        return True
    content = getattr(exc, "content", b"")
    if isinstance(content, (bytes, bytearray)):
        return b"playlistNotFound" in content
    return "playlistNotFound" in str(content)


def _execute_with_playlist_retry(
    call: Any,
    *,
    backoffs_s: tuple[float, ...] = PLAYLIST_NOT_FOUND_BACKOFFS_S,
) -> Any:
    """Retry a playlistItems call up to `len(backoffs_s)` times ONLY on 404 `playlistNotFound`."""
    for attempt in range(len(backoffs_s) + 1):
        try:
            return call()
        except Exception as exc:
            if attempt >= len(backoffs_s) or not _is_playlist_not_found_404(exc):
                raise
            time.sleep(backoffs_s[attempt])


def add_to_playlist(
    yt: Any,
    *,
    playlist_id: str,
    video_id: str,
    position: int | None = None,
    backoffs_s: tuple[float, ...] = PLAYLIST_NOT_FOUND_BACKOFFS_S,
) -> bool:
    """Insert `video_id` into `playlist_id` only if absent (1-unit `playlistItems.list` dedup)."""
    existing_ids: list[str] = []
    page_token: str | None = None
    while True:
        kwargs: dict[str, Any] = {
            "part": "contentDetails",
            "playlistId": playlist_id,
            "maxResults": 50,
        }
        if page_token:
            kwargs["pageToken"] = page_token
        resp = _execute_with_playlist_retry(
            lambda kw=kwargs: _yt_retry(lambda k=kw: yt.playlistItems().list(**k).execute()),
            backoffs_s=backoffs_s,
        )
        for item in resp.get("items") or []:
            if not isinstance(item, dict):
                continue
            vid = str((item.get("contentDetails") or {}).get("videoId") or "").strip()
            if not vid:
                vid = str(((item.get("snippet") or {}).get("resourceId") or {}).get("videoId") or "").strip()
            if vid:
                existing_ids.append(vid)
        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    if video_id in existing_ids:
        return False

    snippet: dict[str, Any] = {
        "playlistId": playlist_id,
        "resourceId": {"kind": "youtube#video", "videoId": video_id},
    }
    if position is not None:
        snippet["position"] = max(0, min(int(position), len(existing_ids)))
    _execute_with_playlist_retry(
        lambda: _yt_retry(lambda: yt.playlistItems().insert(part="snippet", body={"snippet": snippet}).execute()),
        backoffs_s=backoffs_s,
    )
    return True


def sync_weekly_playlist(
    *,
    week_dir: Path,
    week: str,
    cfg: YouTubeConfig,
    yt: Any | None = None,
    registry_path: Path = DEFAULT_PLAYLIST_REGISTRY,
    out_manifest: Path | None = None,
    desk_ids: tuple[str, ...] = DESK_IDS,
    dry_run: bool = False,
    privacy: str = "public",
    include_unlisted: bool = False,
) -> dict[str, Any]:
    """Create/sync frozen per-week `'All 6 Desks · <WEEK>'` playlist in canonical `DESK_IDS` order."""
    if privacy not in ("public", "unlisted", "private"):
        raise ValueError(f"Invalid YouTube privacy status: {privacy!r}")

    entries: list[tuple[str, str]] = []
    skipped_private: list[str] = []
    skipped_unlisted: list[str] = []
    for desk in desk_ids:
        pub = _read_json_dict(week_dir / "video" / "desks" / desk / "published.json")
        if not pub:
            continue
        vid_id = str(pub.get("video_id") or "").strip()
        if not VIDEO_ID_RE.match(vid_id):
            continue
        priv_actual = str(pub.get("privacy_actual") or "").strip()
        if priv_actual == "private":
            skipped_private.append(desk)
            continue
        if not include_unlisted and priv_actual != "public":
            skipped_unlisted.append(desk)
            continue
        entries.append((desk, vid_id))

    title = f"All 6 Desks · {week}" if len(entries) == 6 else f"Weekly Desks · {week}"
    registry_key = f"all-desks:{week}"
    description = (
        f"Frozen {week} macro briefing playlist across published desks. "
        f"Full dashboard: {cfg.dashboard_url.rstrip('/')}/{week}/dashboard.html"
    )
    manifest_path = out_manifest or (week_dir / "video" / "weekly_playlist.json")

    if dry_run:
        registry = _read_json_dict(registry_path) or {}
        existing_manifest = _read_json_dict(manifest_path) or {}
        existing_pid = str(registry.get(registry_key) or existing_manifest.get("playlist_id") or "").strip()
        return {
            "dry_run": True,
            "week": week,
            "registry_key": registry_key,
            "title": title,
            "video_ids": [vid_id for _d, vid_id in entries],
            "desks": [d for d, _vid_id in entries],
            "desk_count": len(entries),
            "expected_count": 6,
            "skipped_private": skipped_private,
            "skipped_unlisted": skipped_unlisted,
            **({"existing_playlist_id": existing_pid} if existing_pid else {}),
        }

    if not entries:
        raise ValueError(f"No eligible published desk videos found under {week_dir / 'video' / 'desks'}.")

    service = _load_youtube_service(cfg) if yt is None else yt
    playlist_id = ensure_playlist(
        service,
        desk_id=registry_key,
        title=title,
        description=description,
        registry_path=registry_path,
        privacy=privacy,
    )
    added = 0
    already_present = 0
    for idx, (_desk, vid_id) in enumerate(entries):
        if add_to_playlist(service, playlist_id=playlist_id, video_id=vid_id, position=idx):
            added += 1
        else:
            already_present += 1

    payload = {
        "week": week,
        "playlist_id": playlist_id,
        "url": f"https://www.youtube.com/playlist?list={playlist_id}",
        "title": title,
        "video_ids": [vid_id for _d, vid_id in entries],
        "desk_count": len(entries),
        "expected_count": 6,
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    _atomic_write_text(manifest_path, json.dumps(payload, indent=2))
    return {
        **payload,
        "added": added,
        "already_present": already_present,
        "skipped_private": skipped_private,
        "skipped_unlisted": skipped_unlisted,
    }


def flip_video_privacy(
    *,
    manifest_path: Path,
    target_privacy: str,
    cfg: YouTubeConfig,
    yt: Any | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Call `videos.list(part='status')` → `videos.update` preserving required disclosure flags."""
    if target_privacy not in ("public", "unlisted", "private"):
        raise ValueError(f"Invalid YouTube privacy status: {target_privacy!r}")
    published = _read_json_dict(manifest_path)
    if not published:
        raise FileNotFoundError(f"Missing or invalid published manifest: {manifest_path}")
    vid_id = str(published.get("video_id", "")).strip()
    if not VIDEO_ID_RE.match(vid_id):
        raise ValueError(f"Invalid video_id in {manifest_path}: {vid_id!r}")
    if dry_run:
        return {
            "dry_run": True,
            "video_id": vid_id,
            "privacy_current": published.get("privacy_actual"),
            "privacy_target": target_privacy,
        }

    service = _load_youtube_service(cfg) if yt is None else yt
    listed = _yt_retry(lambda: service.videos().list(part="status", id=vid_id).execute())
    items = (listed or {}).get("items") or []
    if not items or not isinstance(items[0], dict):
        raise RuntimeError(f"YouTube videos.list returned no item for video_id={vid_id!r}")
    cur_status = dict(items[0].get("status") or {})
    new_status: dict[str, Any] = {
        "privacyStatus": target_privacy,
        "selfDeclaredMadeForKids": bool(cur_status.get("selfDeclaredMadeForKids", False)),
        "containsSyntheticMedia": bool(
            cur_status.get("containsSyntheticMedia", cfg.contains_synthetic_media)
        ),
    }
    for keep_key in ("license", "embeddable", "publicStatsViewable"):
        if keep_key in cur_status:
            new_status[keep_key] = cur_status[keep_key]

    updated = _yt_retry(lambda: service.videos().update(
        part="status",
        body={"id": vid_id, "status": new_status},
    ).execute())
    actual_privacy = str(((updated or {}).get("status") or {}).get("privacyStatus", target_privacy))
    published["privacy_requested"] = target_privacy
    published["privacy_actual"] = actual_privacy
    published["privacy_flipped_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _atomic_write_text(manifest_path, json.dumps(published, indent=2))
    return published


def prune_desk_intermediates(
    video_dir: Path,
    *,
    out_dir: Path | None = None,
    require_published: bool = True,
) -> dict[str, Any]:
    """Prune `lines/`, `mix.wav`, and optional Remotion `raw_video.mp4` after verified upload."""
    if require_published:
        pub = _read_json_dict(video_dir / "published.json")
        if not pub or not VIDEO_ID_RE.match(str(pub.get("video_id", ""))):
            raise RuntimeError(
                f"Refusing to prune {video_dir}: missing verified published.json with valid video_id."
            )

    removed: list[str] = []
    freed = 0

    def _dir_bytes(path: Path) -> int:
        total = 0
        for p in path.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    continue
        return total

    lines_dir = video_dir / "lines"
    if lines_dir.exists():
        freed += _dir_bytes(lines_dir)
        shutil.rmtree(lines_dir)
        removed.append(str(lines_dir))

    mix_wav = video_dir / "mix.wav"
    if mix_wav.exists():
        freed += mix_wav.stat().st_size
        mix_wav.unlink()
        removed.append(str(mix_wav))

    if out_dir is not None:
        raw_mp4 = out_dir / "raw_video.mp4"
        if raw_mp4.exists():
            freed += raw_mp4.stat().st_size
            raw_mp4.unlink()
            removed.append(str(raw_mp4))

    return {"removed_paths": removed, "freed_bytes": freed}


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
    playlist_id: str | None = None,
    desk_id: str | None = None,
    playlist_title: str | None = None,
    playlist_description: str = "",
    playlist_registry_path: Path = DEFAULT_PLAYLIST_REGISTRY,
) -> dict[str, Any]:
    """Idempotently upload MP4 + thumbnail + SRT captions + playlist item and write `published.json`."""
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

    existing = _read_json_dict(out_manifest)
    existing_vid = str((existing or {}).get("video_id", "")).strip()
    has_existing = bool(existing and VIDEO_ID_RE.match(existing_vid))

    if dry_run:
        return {
            "dry_run": True,
            "week": week,
            "title": safe_title,
            "privacy_requested": privacy,
            "tags_count": len(safe_tags),
            "description_len": len(safe_desc),
            "contains_synthetic_media": bool(cfg.contains_synthetic_media),
            "would_skip_insert": has_existing,
            **({"existing_video_id": existing_vid} if has_existing else {}),
            **({"playlist_title": playlist_title} if playlist_title else {}),
        }

    from googleapiclient.http import MediaFileUpload

    yt = _load_youtube_service(cfg)
    warnings: list[str] = []

    if has_existing and existing is not None:
        # Resume only incomplete post-upload steps; NEVER re-upload an already inserted video_id.
        vid_id = existing_vid
        published = dict(existing)
        retry_thumb = not published.get("thumbnail_uploaded") and thumbnail_path is not None and thumbnail_path.exists()
        retry_captions = not published.get("captions_uploaded") and captions_path is not None and captions_path.exists()
        retry_playlist = bool(playlist_id or (desk_id and playlist_title)) and not published.get("playlist_added")
        drop_prefixes: tuple[str, ...] = tuple(
            prefix
            for active, prefix in (
                (bool(published.get("thumbnail_uploaded")) or retry_thumb, "thumbnail upload failed:"),
                (bool(published.get("captions_uploaded")) or retry_captions, "captions upload failed:"),
                (bool(published.get("playlist_added")) or retry_playlist, "playlist add failed:"),
            )
            if active
        )
        prior_raw = str(published.get("warning") or "")
        for part in (p.strip() for p in prior_raw.split(" | ") if p.strip()):
            if not (drop_prefixes and part.startswith(drop_prefixes)):
                warnings.append(part)
        actual_p = str(published.get("privacy_actual") or "")
        req_p = str(published.get("privacy_requested") or "")
        if actual_p and req_p and actual_p != req_p and not any("privacyStatus=" in w for w in warnings):
            warnings.append(f"YouTube returned privacyStatus={actual_p!r} (requested {req_p!r}).")
    else:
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
            _status, resp = _yt_retry(req.next_chunk)

        if not isinstance(resp, dict) or not resp.get("id"):
            raise RuntimeError(f"YouTube videos.insert returned unexpected payload: {resp!r}")
        vid_id = str(resp["id"])
        if not VIDEO_ID_RE.match(vid_id):
            raise RuntimeError(f"Unexpected YouTube video ID returned: {vid_id!r}")
        actual_privacy = str((resp.get("status") or {}).get("privacyStatus", ""))
        if actual_privacy != privacy:
            warnings.append(f"YouTube returned privacyStatus={actual_privacy!r} (requested {privacy!r}).")

        # Persist published.json immediately after videos.insert so follow-up failures cannot orphan/duplicate.
        published = {
            "week": week,
            "video_id": vid_id,
            "url": f"https://www.youtube.com/watch?v={vid_id}",
            "title": safe_title,
            "privacy_requested": privacy,
            "privacy_actual": actual_privacy,
            "thumbnail_uploaded": False,
            "captions_uploaded": False,
            "playlist_added": False,
            "warning": " | ".join(warnings),
            "published_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        _atomic_write_text(out_manifest, json.dumps(published, indent=2))

    if not published.get("thumbnail_uploaded") and thumbnail_path is not None and thumbnail_path.exists():
        mime = "image/jpeg" if thumbnail_path.suffix.lower() in (".jpg", ".jpeg") else "image/png"
        try:
            _yt_retry(lambda: yt.thumbnails().set(
                videoId=vid_id,
                media_body=MediaFileUpload(str(thumbnail_path), mimetype=mime),
            ).execute())
            published["thumbnail_uploaded"] = True
        except QuotaExceeded:
            published["warning"] = " | ".join(warnings)
            _atomic_write_text(out_manifest, json.dumps(published, indent=2))
            raise
        except LoginExpired:
            published["warning"] = " | ".join(warnings)
            _atomic_write_text(out_manifest, json.dumps(published, indent=2))
            raise
        except Exception as exc:  # noqa: BLE001 — preserve published.json after live video insert
            warnings.append(f"thumbnail upload failed: {type(exc).__name__}: {exc}")

    if not published.get("captions_uploaded") and captions_path is not None and captions_path.exists():
        try:
            _yt_retry(lambda: yt.captions().insert(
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
            ).execute())
            published["captions_uploaded"] = True
        except QuotaExceeded:
            published["warning"] = " | ".join(warnings)
            _atomic_write_text(out_manifest, json.dumps(published, indent=2))
            raise
        except LoginExpired:
            published["warning"] = " | ".join(warnings)
            _atomic_write_text(out_manifest, json.dumps(published, indent=2))
            raise
        except Exception as exc:  # noqa: BLE001 — preserve published.json after live video insert
            warnings.append(f"captions upload failed: {type(exc).__name__}: {exc}")

    wants_playlist = bool(playlist_id or (desk_id and playlist_title))
    if wants_playlist and not published.get("playlist_added"):
        try:
            target_pl = playlist_id or published.get("playlist_id")
            if not target_pl:
                assert desk_id and playlist_title
                target_pl = ensure_playlist(
                    yt,
                    desk_id=desk_id,
                    title=playlist_title,
                    description=playlist_description,
                    registry_path=playlist_registry_path,
                )
            add_to_playlist(yt, playlist_id=str(target_pl), video_id=vid_id)
            published["playlist_id"] = str(target_pl)
            published["playlist_added"] = True
        except (QuotaExceeded, LoginExpired):
            published["warning"] = " | ".join(warnings)
            _atomic_write_text(out_manifest, json.dumps(published, indent=2))
            raise
        except Exception as exc:  # noqa: BLE001 — preserve published.json after live video insert
            warnings.append(f"playlist add failed: {type(exc).__name__}: {exc}")

    published["warning"] = " | ".join(warnings)
    _atomic_write_text(out_manifest, json.dumps(published, indent=2))
    return published
