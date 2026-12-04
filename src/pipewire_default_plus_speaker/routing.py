"""Automatic stream-to-sink routing based on declarative rules.

A rule names a ``target`` sink and a set of property predicates that
identify which streams should be retargeted to that sink. At every
reconcile pass, streams matching a rule have their ``target.object``
written via ``pw-metadata`` — same mechanism we use to retarget the
loopbacks themselves.

Why this lives in the daemon rather than in WirePlumber's
``stream.rules``: WP's static rules silently failed in practice to
apply ``target.object`` to Slack/Chromium streams on this stack
(WP 0.5.13). Doing it from the daemon gives us a debuggable, single
source of truth that uses the same ``pw-metadata`` path already
exercised by the loopback retarget code.

Rules come from the ``rules`` key of the user config (see
:mod:`config`); if it is absent, :data:`DEFAULT_RULES` is used (which
routes Slack notifications to the combine sink). Manual user choices are
preserved: if a stream already carries a ``target.object`` or
``node.target`` property, it is never overwritten.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from .constants import COMBINE_NAME
from .loopback import retarget
from .pw import PwObject

logger = logging.getLogger("default-plus-speaker-sink")


@dataclass(frozen=True)
class Rule:
    """A single routing rule.

    ``match`` is a flat mapping of PipeWire property names to expected
    string values; **all** entries must match (AND) for a stream to
    qualify. ``target`` is the ``node.name`` of the sink to route to.
    """

    target: str
    match: dict[str, str]

    def matches(self, props: dict[str, Any]) -> bool:
        return all(props.get(k) == v for k, v in self.match.items())


# Default ruleset: route Slack notifications to the combine sink.
#
# Discrimination of notif vs huddle/call streams was established
# empirically (see docs/ROUTING.md): Slack/Chromium creates
# WebRTC streams at ``node.latency = 512/48000`` and Web Audio
# streams (notifs, UI sounds) at ``node.latency = 1024/48000``.
# Matching on that property routes notifs to the combine while
# leaving call audio on the system default sink.
DEFAULT_RULES: list[Rule] = [
    Rule(
        target=COMBINE_NAME,
        match={
            "application.process.binary": "slack",
            "node.latency": "1024/48000",
            "media.class": "Stream/Output/Audio",
        },
    ),
]


def _stream_target_already_set(props: dict[str, Any]) -> bool:
    """Return True if the stream carries an explicit per-stream target.

    We preserve manual user selections: if either ``target.object`` or
    ``node.target`` is non-empty, this stream was steered explicitly
    (by the app via setSinkId, by pavucontrol, by another tool) and
    we leave it alone.
    """
    for key in ("target.object", "node.target"):
        value = props.get(key)
        if value not in (None, "", "-1"):
            return True
    return False


def apply_routing(
    dump: list[PwObject],
    rules: list[Rule],
    routed: set[int],
) -> None:
    """Apply routing rules to streams in ``dump``.

    Idempotent: a stream is only retargeted once per appearance — its
    id is recorded in ``routed`` and skipped on subsequent passes
    until the node disappears. The function also prunes ``routed`` of
    ids that are no longer in the graph, so re-created nodes (which
    may reuse old ids) get re-evaluated.
    """
    if not rules:
        return
    current_ids: set[int] = set()
    for obj in dump:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        node_id = obj.get("id")
        if not isinstance(node_id, int):
            continue
        current_ids.add(node_id)

        if node_id in routed:
            continue
        info = obj.get("info") or {}
        props = info.get("props") or {}
        if not str(props.get("media.class", "")).startswith("Stream/"):
            continue
        if _stream_target_already_set(props):
            continue

        rule = _first_match(props, rules)
        if rule is None:
            continue
        if retarget(node_id, rule.target):
            routed.add(node_id)
            logger.info(
                "routed stream %d (%s) → %s",
                node_id,
                props.get("application.process.binary") or props.get("application.name") or "?",
                rule.target,
            )

    # Drop ids that have disappeared so reused ids get re-evaluated.
    routed.intersection_update(current_ids)


def _first_match(props: dict[str, Any], rules: list[Rule]) -> Rule | None:
    for rule in rules:
        if rule.matches(props):
            return rule
    return None
