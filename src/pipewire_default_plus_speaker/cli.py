"""Command-line entry point: long-running daemon driver.

Subscribes to ``pw-mon`` events, runs the reconcile loop, and handles
graceful shutdown on SIGTERM / SIGINT.
"""

from __future__ import annotations

import json
import logging
import signal
import subprocess
import sys
import time

from .config import load_config
from .loopback import State, stop
from .pw import pw_dump
from .reconcile import process_event_stream, reconcile
from .speaker_volume import load_saved_volume, restore_speaker_volume

logger = logging.getLogger("default-plus-speaker-sink")


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    config = load_config()
    state = State(
        rules=config.rules,
        mirror_volume=config.mirror_volume,
        mirror_unmute=config.mirror_unmute,
        saved_speaker_volume=load_saved_volume(),
    )

    def cleanup(*_: object) -> None:
        logger.info("shutting down")
        try:
            restore_speaker_volume(state, pw_dump())
        except (subprocess.CalledProcessError, json.JSONDecodeError) as exc:
            logger.warning("could not restore the speaker volume: %s", exc)
        stop(state.mirror)
        stop(state.primary)
        sys.exit(0)

    signal.signal(signal.SIGTERM, cleanup)
    signal.signal(signal.SIGINT, cleanup)

    reconcile(state)

    # Subscribe to events. A single user action (e.g. switching the
    # default sink in GNOME) emits a burst of events — debouncing
    # them into a single reconcile lowers IPC churn and avoids racing
    # the external state propagation (notably the GNOME shell volume
    # slider rebind).
    while True:
        proc = subprocess.Popen(
            ["pw-mon", "--no-colors"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        assert proc.stdout is not None
        process_event_stream(proc.stdout, state)
        rc = proc.wait()
        logger.warning("pw-mon exited (rc=%s), restarting in 2s", rc)
        time.sleep(2)
