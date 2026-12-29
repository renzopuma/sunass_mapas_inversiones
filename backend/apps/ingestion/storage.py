from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from django.conf import settings


def mef_snapshot_key(scope_key: str, captured_at: datetime | None = None) -> str:
    captured_at = captured_at or datetime.now(timezone.utc)
    return (
        f"raw/investments/mef/{captured_at:%Y/%m}/"
        f"{captured_at:%Y%m%dT%H%M%SZ}-{scope_key[:16]}.json"
    )


def store_mef_snapshot(records: list[dict[str, Any]], scope_key: str) -> str:
    """Guarda el payload crudo en almacenamiento local (`MEDIA_ROOT/raw/...`)."""
    captured_at = datetime.now(timezone.utc)
    key = mef_snapshot_key(scope_key, captured_at)
    base_dir = Path(getattr(settings, "MEDIA_ROOT", Path(settings.BASE_DIR) / "media"))
    target = base_dir / key
    target.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(records, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    tmp_path = target.with_suffix(".json.tmp")
    tmp_path.write_text(body, encoding="utf-8")
    tmp_path.replace(target)
    return f"file://{target}"
