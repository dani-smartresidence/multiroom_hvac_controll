"""Add-on options and paths."""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field, fields
from pathlib import Path

_LOGGER = logging.getLogger(__name__)


def normalize_base(value: str | None) -> str:
    """'/camera', 'camera/', '' -> '/camera', '/camera', ''."""
    value = (value or "").strip().strip("/")
    return f"/{value}" if value else ""


@dataclass
class Options:
    public_url: str = "http://homeassistant.local:8080"
    base_path: str = "/camera"
    default_language: str = "ro"
    room_label: str = "qr_room"
    lead_time_label: str = "precondition_lead"
    outdoor_sensor: str = ""
    min_temp: float = 16.0
    max_temp: float = 25.0
    temp_step: float = 0.1
    default_target_temp: float = 21.0
    default_lead_minutes: int = 45
    schedule_days: int = 7
    allow_mode_change: bool = False
    publish_precondition_sensors: bool = True
    rate_limit_seconds: int = 3
    max_changes_per_hour: int = 60
    trust_proxy_headers: bool = False
    help_text: str = "Întrebați la recepție."
    pin_remember_hours: int = 24
    pin_max_attempts: int = 5
    pin_lockout_minutes: int = 10
    hold_default_minutes: int = 120
    hold_max_hours: int = 12
    hold_end_action: str = "off"
    setback_temp: float = 16.0
    readable_codes: bool = True
    guest_preset_heat: str = "home"
    guest_preset_eco: str = "away"
    manual_end: str = "eco"  # eco | room_settings
    restore_after_events: bool = True
    frost_temp: float = 10.0
    hysteresis_minus: float = 0.3  # heating starts when the room is at or below target − this
    hysteresis_plus: float = 0.3   # and stops at target + this; negative: stops before the target (rooms that overshoot)
    min_switch_minutes: int = 10
    coast_drop: float = 0.5
    max_coast_minutes: int = 45
    max_preheat_hours: float = 6.0
    setback_horizon_hours: float = 8.0
    late_margin_minutes: int = 10
    weather_entity: str = ""
    notify_service: str = ""

    @classmethod
    def load(cls, path: Path) -> "Options":
        data: dict = {}
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
        known = {f.name for f in fields(cls)}
        opts = cls(**{k: v for k, v in data.items() if k in known and v is not None})
        opts.public_url = opts.public_url.rstrip("/")
        opts.base_path = normalize_base(opts.base_path)
        if opts.default_language not in ("ro", "en"):
            opts.default_language = "ro"
        if opts.hysteresis_plus <= -opts.hysteresis_minus:
            # The stop point must be above the start point, or the circuit would switch every minute.
            _LOGGER.warning("hysteresis_plus %.1f is not above -hysteresis_minus; using %.1f",
                            opts.hysteresis_plus, round(0.1 - opts.hysteresis_minus, 1))
            opts.hysteresis_plus = round(0.1 - opts.hysteresis_minus, 1)
        return opts

    @property
    def hysteresis(self) -> tuple[float, float]:
        """(minus, plus) for controller.wants_heat."""
        return (self.hysteresis_minus, self.hysteresis_plus)


@dataclass
class Paths:
    data: Path = field(default_factory=lambda: Path(os.environ.get("PORTAL_DATA_DIR", "/data")))
    config: Path = field(default_factory=lambda: Path(os.environ.get("PORTAL_CONFIG_DIR", "/config")))

    @property
    def options(self) -> Path:
        return self.data / "options.json"

    @property
    def tokens(self) -> Path:
        return self.data / "tokens.json"

    @property
    def audit(self) -> Path:
        return self.data / "audit.jsonl"

    @property
    def holds(self) -> Path:
        return self.data / "holds.json"

    @property
    def defaults(self) -> Path:
        return self.data / "room_defaults.json"

    @property
    def access(self) -> Path:
        return self.data / "room_access.json"

    @property
    def room_settings(self) -> Path:
        return self.data / "room_settings.json"

    @property
    def linked(self) -> Path:
        return self.data / "linked.json"

    @property
    def apartments(self) -> Path:
        return self.data / "apartments.json"

    @property
    def apartment_tokens(self) -> Path:
        return self.data / "apartment_tokens.json"

    @property
    def apartment_pins(self) -> Path:
        return self.data / "apartment_pins.json"

    @property
    def pauses(self) -> Path:
        return self.data / "pauses.json"

    @property
    def heat_causes(self) -> Path:
        return self.data / "heat_causes.json"

    @property
    def pins(self) -> Path:
        return self.data / "pins.json"

    @property
    def control(self) -> Path:
        return self.data / "control.json"

    @property
    def topology(self) -> Path:
        return self.data / "topology.json"

    @property
    def heating_db(self) -> Path:
        return self.data / "heating.db"

    @property
    def rooms_override(self) -> Path:
        return self.config / "rooms.yaml"


@dataclass
class HAConnection:
    ws_url: str
    rest_url: str
    token: str

    @classmethod
    def from_env(cls) -> "HAConnection":
        sup = os.environ.get("SUPERVISOR_TOKEN")
        if sup:
            return cls("ws://supervisor/core/websocket", "http://supervisor/core/api", sup)
        # Local development against a normal HA instance with a long-lived token.
        base = os.environ.get("HA_URL", "http://localhost:8123").rstrip("/")
        token = os.environ.get("HA_TOKEN", "")
        ws = base.replace("https://", "wss://").replace("http://", "ws://") + "/api/websocket"
        return cls(ws, base + "/api", token)
