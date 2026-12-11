from __future__ import annotations
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any

@dataclass
class Event:
    platform: str          # "ga4" | "meta"
    name: str
    source: str            # "browser" | "server"
    event_id: str | None = None
    timestamp: datetime | None = None
    value: float | None = None
    currency: str | None = None
    transaction_id: str | None = None
    params: dict[str, Any] = field(default_factory=dict)
    origin: str = ""       # file / URL host, never a full query string

    @property
    def label(self) -> str:
        return f"{self.platform}/{self.source}:{self.name}" + (f"#{self.event_id}" if self.event_id else "")

    def to_dict(self) -> dict:
        d = asdict(self)
        d["timestamp"] = self.timestamp.isoformat() if self.timestamp else None
        return d

@dataclass(frozen=True)
class Finding:
    rule: str
    severity: str          # error | warning | info
    message: str
    fix: str
    event: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

def parse_time(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.replace(".", "", 1).isdigit()):
        ts = float(value)
        if ts > 10_000_000_000:  # milliseconds
            ts /= 1000
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

def to_float(value: Any) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None
