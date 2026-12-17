"""Force the speaker volume while the speaker only carries the mirror.

While the mirror loopback runs, the default sink is another output
(typically a headset): the speaker plays nothing but the mirrored
streams, so its sink volume *is* the mirror volume. That volume is
applied by the hardware mixer at the very end of the chain, so a gain
on the mirror stream cannot lift the level above it without clipping —
the speaker sink volume itself has to change. The default sink is never
touched: mirrored streams keep playing there at its usual volume.

The user's own speaker volume is saved before the first override and
restored as soon as the mirror stops (e.g. the speaker became the
default) or the daemon shuts down. It is persisted on disk so that
after a crash the next start restores it, instead of mistaking the
forced value for the user's.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .pw import PwObject, get_volume, node_id_by_name, run

if TYPE_CHECKING:
    from .loopback import State

logger = logging.getLogger("default-plus-speaker-sink")

SAVED_VOLUME_PATH = (
    Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    / "pipewire-default-plus-speaker"
    / "speaker-volume.json"
)

#: ``wpctl get-volume`` prints two decimals.
VOLUME_TOLERANCE = 0.005


@dataclass(frozen=True)
class SavedVolume:
    sink: str
    volume: float
    restore_mute: bool = False


def load_saved_volume() -> SavedVolume | None:
    try:
        data = json.loads(SAVED_VOLUME_PATH.read_text())
        return SavedVolume(
            sink=str(data["sink"]),
            volume=float(data["volume"]),
            restore_mute=data.get("restore_mute") is True,
        )
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, KeyError) as exc:
        logger.warning("ignoring unreadable %s: %s", SAVED_VOLUME_PATH, exc)
        return None


def _persist(saved: SavedVolume | None) -> None:
    try:
        if saved is None:
            SAVED_VOLUME_PATH.unlink(missing_ok=True)
        else:
            SAVED_VOLUME_PATH.parent.mkdir(parents=True, exist_ok=True)
            SAVED_VOLUME_PATH.write_text(json.dumps(asdict(saved)))
    except OSError as exc:
        logger.warning("cannot persist %s: %s", SAVED_VOLUME_PATH, exc)


def _set_volume(node_id: int, volume: float) -> bool:
    proc = run(["wpctl", "set-volume", str(node_id), f"{volume:.2f}"])
    if proc.returncode != 0:
        logger.warning("set volume of node %d failed: %s", node_id, proc.stderr.strip())
        return False
    return True


def _set_mute(node_id: int, muted: bool) -> bool:
    proc = run(["wpctl", "set-mute", str(node_id), "1" if muted else "0"])
    if proc.returncode != 0:
        logger.warning("set mute of node %d failed: %s", node_id, proc.stderr.strip())
        return False
    return True


def reconcile_speaker_volume(state: State, dump: list[PwObject]) -> None:
    forced_sink = (
        state.mirror_target
        if state.mirror is not None and state.mirror_volume is not None
        else None
    )
    saved = state.saved_speaker_volume
    if saved is not None and (
        saved.sink != forced_sink or (saved.restore_mute and not state.mirror_unmute)
    ):
        restore_speaker_volume(state, dump)
        if state.saved_speaker_volume is not None:
            return
        saved = None
    if forced_sink is None or state.mirror_volume is None:
        return

    node_id = node_id_by_name(dump, forced_sink)
    levels = get_volume(node_id) if node_id is not None else None
    if node_id is None or levels is None:
        return
    current, muted = levels
    if saved is None or (state.mirror_unmute and muted and not saved.restore_mute):
        state.saved_speaker_volume = SavedVolume(
            sink=forced_sink,
            volume=current if saved is None else saved.volume,
            restore_mute=state.mirror_unmute and muted,
        )
        _persist(state.saved_speaker_volume)
    if abs(current - state.mirror_volume) > VOLUME_TOLERANCE:
        if not _set_volume(node_id, state.mirror_volume):
            return
        logger.info(
            "forced %s volume %.2f → %.2f while mirroring",
            forced_sink,
            current,
            state.mirror_volume,
        )
    if state.mirror_unmute and muted and _set_mute(node_id, False):
        logger.info("unmuted %s while mirroring", forced_sink)


def restore_speaker_volume(state: State, dump: list[PwObject]) -> None:
    """Put back the user's speaker volume, if one was saved.

    Kept for a later pass when the sink is currently absent.
    """
    saved = state.saved_speaker_volume
    if saved is None:
        return
    node_id = node_id_by_name(dump, saved.sink)
    if node_id is None or (saved.restore_mute and not _set_mute(node_id, True)):
        return
    if not _set_volume(node_id, saved.volume):
        return
    logger.info("restored %s volume → %.2f", saved.sink, saved.volume)
    state.saved_speaker_volume = None
    _persist(None)
