"""Reconciliation logic — bring the loopback subprocesses in line
with the current PipeWire graph.

Also hosts the event-stream debounce loop that coalesces bursts of
``pw-mon`` events into a single reconcile pass.
"""

from __future__ import annotations

import json
import logging
import select
import subprocess
import time
from collections.abc import Callable
from typing import IO

from .constants import COMBINE_NAME, EVENT_DEBOUNCE_SECS
from .loopback import (
    State,
    retarget,
    spawn_mirror,
    spawn_primary,
    stop,
)
from .pw import (
    PwObject,
    find_speaker_sink,
    get_default_sink_name,
    list_sink_names,
    loopback_output_node_id,
    pw_dump,
    read_metadata_sink,
    run,
)
from .routing import apply_routing
from .speaker_volume import reconcile_speaker_volume

logger = logging.getLogger("default-plus-speaker-sink")


def revert_combine_as_default() -> None:
    """Drop any user attempt to designate the combine as the system default.

    GNOME / pavucontrol write the user choice into the
    ``default.configured.audio.sink`` metadata; WirePlumber persists
    it across reboots. Combined with ``priority.session = 0`` this
    watcher guarantees the combine never becomes the system default —
    auto election skips it, manual election is immediately reverted.
    """
    configured = read_metadata_sink("default.configured.audio.sink")
    if configured != COMBINE_NAME:
        return
    logger.warning("default.configured.audio.sink was set to %s — reverting", COMBINE_NAME)
    # Clearing the configured key sends WP back to its automatic
    # election (find-best-default-node) — which skips the combine
    # thanks to its priority.session = 0.
    run(["pw-metadata", "-d", "0", "default.configured.audio.sink"])
    # If the resolved default already followed, drop it too so the
    # auto-elected sink takes over on the next reconcile tick.
    if read_metadata_sink("default.audio.sink") == COMBINE_NAME:
        run(["pw-metadata", "-d", "0", "default.audio.sink"])


def desired_targets(dump: list[PwObject]) -> tuple[str | None, str | None]:
    """Return (primary_target, mirror_target) for the current state.

    The speaker sink is discovered dynamically via
    :func:`pw.find_speaker_sink` rather than hardcoded.

    Collapse to Speaker-only in three cases — no duplication needed
    or duplication would create a loop:

    * default is missing / unknown
    * default is the Speaker itself (would duplicate to the same sink)
    * default is the combine itself (would pump the combine into itself)

    Collapse to default-only when no speaker is discoverable on the
    system (combine becomes a transparent loopback in that case).
    """
    default = get_default_sink_name()
    sinks = list_sink_names(dump)
    speaker = find_speaker_sink(dump)

    speaker_available = speaker is not None and speaker in sinks
    default_usable = (
        default is not None and default != COMBINE_NAME and default in sinks and default != speaker
    )

    if not default_usable:
        return (speaker if speaker_available else None, None)

    if not speaker_available:
        return (default, None)

    return (default, speaker)


def ensure_loopbacks(state: State, dump: list[PwObject]) -> None:
    """Reconcile loopback subprocess state to match the desired routing.

    Where possible, we **retarget** an existing loopback's output
    stream via ``pw-metadata target.object`` instead of killing and
    respawning the subprocess. Killing the primary tears down the
    combine sink node — every UI bound to that node (GNOME shell
    volume slider in particular) gets desynchronised when the node
    disappears and reappears under a fresh id.
    """
    primary_target, mirror_target = desired_targets(dump)

    # Detect crashed children — we may need to respawn from scratch.
    if state.primary is not None and state.primary.poll() is not None:
        logger.warning("primary loopback died (rc=%s)", state.primary.returncode)
        state.primary = None
        state.primary_target = None
    if state.mirror is not None and state.mirror.poll() is not None:
        logger.warning("mirror loopback died (rc=%s)", state.mirror.returncode)
        state.mirror = None
        state.mirror_target = None

    _reconcile_loopback(
        state,
        dump,
        kind="primary",
        target=primary_target,
        spawn=spawn_primary,
    )
    _reconcile_loopback(
        state,
        dump,
        kind="mirror",
        target=mirror_target,
        spawn=spawn_mirror,
    )


def _reconcile_loopback(
    state: State,
    dump: list[PwObject],
    *,
    kind: str,
    target: str | None,
    spawn: Callable[[str], subprocess.Popen[str]],
) -> None:
    """Bring one loopback (``primary`` or ``mirror``) in line with ``target``.

    Cases:

    * not running, no target needed → noop
    * not running, target needed → spawn
    * running, no target needed → stop (the combine sink lives in the
      primary; collapsing primary tears it down — but that's the only
      sane action when *no* output exists at all)
    * running, target unchanged → noop
    * running, target changed → retarget via metadata; only fall back
      to kill+respawn if the metadata write fails
    """
    proc = getattr(state, kind)
    current_target = getattr(state, f"{kind}_target")

    if proc is None:
        if target is None:
            return
        setattr(state, kind, spawn(target))
        setattr(state, f"{kind}_target", target)
        logger.info("started %s loopback %s → %s", kind, COMBINE_NAME, target)
        return

    if current_target == target:
        return

    if target is None:
        stop(proc)
        setattr(state, kind, None)
        setattr(state, f"{kind}_target", None)
        logger.info("stopped %s loopback (no target)", kind)
        return

    node_id = loopback_output_node_id(dump, proc.pid)
    if node_id is not None and retarget(node_id, target):
        setattr(state, f"{kind}_target", target)
        logger.info("retargeted %s loopback → %s", kind, target)
        return

    # Metadata route failed — fall back to a respawn so we don't get stuck.
    stop(proc)
    setattr(state, kind, spawn(target))
    setattr(state, f"{kind}_target", target)
    logger.info("respawned %s loopback → %s (retarget failed)", kind, target)


def reconcile(state: State) -> None:
    try:
        dump = pw_dump()
    except (subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        logger.warning("pw-dump failed: %s", exc)
        return
    revert_combine_as_default()
    ensure_loopbacks(state, dump)
    reconcile_speaker_volume(state, dump)
    apply_routing(dump, state.rules, state.routed_streams)


#: Every pw-dump / pw-metadata / wpctl the daemon runs connects as a client:
#: reacting to client events would re-trigger reconcile forever.
IGNORED_EVENT_TYPES = frozenset({"PipeWire:Interface:Client"})


class EventFilter:
    """Classify ``pw-mon`` output line by line.

    An event is a header (``added:`` / ``changed:`` / ``removed:``)
    followed by ``id:`` and, except for removals, ``type:``. Removals
    carry no type, so the type of every object seen is remembered.
    """

    def __init__(self) -> None:
        self._kind: str | None = None
        self._id: int | None = None
        self._types: dict[int, str] = {}

    def feed(self, line: str) -> bool:
        """Return True when ``line`` completes a relevant event."""
        key, _, value = line.strip().partition(" ")
        if key in {"added:", "changed:", "removed:"}:
            self._kind, self._id = key, None
            return False
        if self._kind is None:
            return False
        if key == "id:" and self._id is None:
            try:
                self._id = int(value)
            except ValueError:
                self._kind = None
                return True
            if self._kind == "removed:":
                self._kind = None
                return self._types.pop(self._id, None) not in IGNORED_EVENT_TYPES
            return False
        if key == "type:":
            obj_type = value.split(" ", 1)[0]
            if self._id is not None:
                self._types[self._id] = obj_type
            self._kind = None
            return obj_type not in IGNORED_EVENT_TYPES
        return False


def process_event_stream(stream: IO[str], state: State) -> None:
    """Read pw-mon lines and coalesce bursts of relevant events into one reconcile."""
    events = EventFilter()
    while True:
        line = stream.readline()
        if not line:
            return
        if not events.feed(line):
            continue
        # Drain follow-up events for up to EVENT_DEBOUNCE_SECS so a
        # single user action triggers a single reconcile.
        deadline = time.monotonic() + EVENT_DEBOUNCE_SECS
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            rlist, _, _ = select.select([stream], [], [], remaining)
            if not rlist:
                break
            more = stream.readline()
            if not more:
                reconcile(state)
                return
            events.feed(more)
        reconcile(state)
