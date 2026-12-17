"""User configuration loaded from ``~/.config/pipewire-default-plus-speaker/config.toml``.

Every key is optional; a missing file means built-in defaults:

* ``rules`` — stream routing rules (see :mod:`routing`). Absent →
  :data:`routing.DEFAULT_RULES`; an explicit ``rules = []`` disables
  routing.
* ``mirror_volume`` — volume (``wpctl`` / GNOME scale, ``1.0`` = 100 %)
  forced on the speaker while it only carries the mirror (see
  :mod:`speaker_volume`). Absent → the speaker volume is never touched.
"""

from __future__ import annotations

import logging
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .routing import DEFAULT_RULES, Rule

logger = logging.getLogger("default-plus-speaker-sink")

CONFIG_PATH = Path.home() / ".config" / "pipewire-default-plus-speaker" / "config.toml"


@dataclass(frozen=True)
class Config:
    rules: list[Rule]
    mirror_volume: float | None = None
    mirror_unmute: bool = False


def load_config() -> Config:
    if not CONFIG_PATH.exists():
        logger.info("no config at %s, using defaults", CONFIG_PATH)
        return Config(rules=list(DEFAULT_RULES))
    try:
        with CONFIG_PATH.open("rb") as f:
            data = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        logger.warning("config unreadable, using defaults: %s", exc)
        return Config(rules=list(DEFAULT_RULES))

    config = Config(
        rules=_parse_rules(data),
        mirror_volume=_parse_mirror_volume(data),
        mirror_unmute=data.get("mirror_unmute") is True,
    )
    logger.info(
        "loaded config from %s: %d routing rule(s), mirror_volume=%s, mirror_unmute=%s",
        CONFIG_PATH,
        len(config.rules),
        config.mirror_volume,
        config.mirror_unmute,
    )
    return config


def _parse_rules(data: dict[str, Any]) -> list[Rule]:
    if "rules" not in data:
        return list(DEFAULT_RULES)
    rules: list[Rule] = []
    for entry in data["rules"] or []:
        if not isinstance(entry, dict):
            logger.warning("skipping malformed rule entry: %r", entry)
            continue
        target = entry.get("target")
        match = entry.get("match") or {}
        if not isinstance(target, str) or not isinstance(match, dict):
            logger.warning("skipping malformed rule entry: %r", entry)
            continue
        rules.append(Rule(target=target, match={str(k): str(v) for k, v in match.items()}))
    return rules


def _parse_mirror_volume(data: dict[str, Any]) -> float | None:
    value = data.get("mirror_volume")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        logger.warning("ignoring invalid mirror_volume: %r", value)
        return None
    # wpctl reports volumes with two decimals: a finer target would never
    # compare equal and every reconcile would rewrite it.
    return round(float(value), 2)
