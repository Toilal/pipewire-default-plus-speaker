"""Lifecycle of the ``pw-loopback`` subprocesses.

The primary loopback creates the combine sink (``Audio/Sink``) and
pipes into the current default; the mirror captures the combine's
monitor port and pipes into the speaker.
"""

from __future__ import annotations

import logging
import subprocess
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .constants import COMBINE_DESCRIPTION, COMBINE_NAME
from .pw import run

if TYPE_CHECKING:
    from .routing import Rule
    from .speaker_volume import SavedVolume

logger = logging.getLogger("default-plus-speaker-sink")


@dataclass
class State:
    primary: subprocess.Popen[str] | None = None  # creates combine → DEFAULT
    mirror: subprocess.Popen[str] | None = None  # captures combine → SPEAKER
    primary_target: str | None = None
    mirror_target: str | None = None
    # Filled by cli.main() at startup. Rule and SavedVolume are forward refs
    # (TYPE_CHECKING imports): their modules import this one.
    rules: list[Rule] = field(default_factory=list)
    routed_streams: set[int] = field(default_factory=set)
    mirror_volume: float | None = None
    mirror_unmute: bool = False
    saved_speaker_volume: SavedVolume | None = None


def spawn_primary(target: str) -> subprocess.Popen[str]:
    """Launch the loopback that creates the combine and pipes into ``target``.

    ``priority.session = 0`` opts the combine out of WirePlumber's
    automatic default-sink election (default sinks have priority
    600-1200, real outputs > 1500). The combine is still selectable
    as a target by an app, but WirePlumber will never pick it on its
    own.
    """
    return subprocess.Popen(
        [
            "pw-loopback",
            "--capture-props",
            (
                "{ "
                f"media.class = Audio/Sink, "
                f"node.name = {COMBINE_NAME}, "
                f'node.description = "{COMBINE_DESCRIPTION}", '
                "priority.session = 0"
                " }"
            ),
            "--playback",
            target,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )


def spawn_mirror(target: str) -> subprocess.Popen[str]:
    """Launch the loopback that captures the combine and pipes into ``target``.

    The combine is an ``Audio/Sink``; ``--capture`` alone expects a
    real source and lets WirePlumber bind us to a wildcard mic
    instead. ``stream.capture.sink = true`` tells pw-loopback to
    capture the sink's monitor port — the audio we wanted to mirror.
    """
    return subprocess.Popen(
        [
            "pw-loopback",
            "--capture",
            COMBINE_NAME,
            "--capture-props",
            "{ stream.capture.sink = true }",
            "--playback",
            target,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )


def stop(proc: subprocess.Popen[str] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def retarget(node_id: int, target_object: str) -> bool:
    """Atomically redirect a node's playback target via metadata.

    The value is written verbatim (no surrounding quotes). When invoked
    from a shell, quoting around the value is consumed by the shell
    before pw-metadata sees the argument; via subprocess.argv there is
    no shell, so any quotes we add become part of the stored string and
    later prevent WirePlumber's linker from matching ``node.name``.
    """
    proc = run(
        [
            "pw-metadata",
            str(node_id),
            "target.object",
            target_object,
        ]
    )
    if proc.returncode != 0:
        logger.warning(
            "retarget node %d → %s failed: %s",
            node_id,
            target_object,
            proc.stderr.strip(),
        )
        return False
    return True
