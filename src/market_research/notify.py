"""One alert per problem. `send` is publish.send_message, which mails ALERT_EMAIL only, never the reader list."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from .stages import atomic_json


def send_once(key: str, subject: str, body: str, *, state: Path, send: Callable[[str, str], None]) -> bool:
    """Send unless this exact problem was reported before. A failed send is tried again at the next tick."""
    try:
        sent = json.loads(state.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        sent = {}
    if key in sent:
        return False
    send(subject, body)
    sent[key] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    atomic_json(state, dict(list(sent.items())[-200:]))
    return True
