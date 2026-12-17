"""Wrappers over PipeWire CLI tools and read-only graph discovery.

Everything that reads from the running PipeWire graph (``pw-dump``,
``pw-metadata`` GET, parsing routes) lives here. No state, no
subprocess lifecycle — see :mod:`loopback` for that.
"""

from __future__ import annotations

import json
import re
import subprocess
from typing import Any, cast

from .constants import COMBINE_NAME

#: A single object from ``pw-dump``. Shape is dynamic (untyped JSON).
PwObject = dict[str, Any]

_METADATA_VALUE_RE = re.compile(r"value:'(?P<value>.*?)'\s+type:")
_WPCTL_VOLUME_RE = re.compile(r"Volume:\s*(?P<volume>[0-9.]+)")


def run(cmd: list[str], *, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, check=check)


def pw_dump() -> list[PwObject]:
    proc = run(["pw-dump"], check=True)
    return cast(list[PwObject], json.loads(proc.stdout))


def read_metadata_sink(key: str) -> str | None:
    """Parse the ``name`` field of a ``default.*.audio.sink`` metadata value."""
    proc = run(["pw-metadata", "0", key])
    if proc.returncode != 0:
        return None
    for line in proc.stdout.splitlines():
        if key not in line:
            continue
        match = _METADATA_VALUE_RE.search(line)
        if not match:
            continue
        try:
            return cast(str | None, json.loads(match.group("value")).get("name"))
        except json.JSONDecodeError:
            return None
    return None


def get_default_sink_name() -> str | None:
    """Read the currently resolved default sink."""
    return read_metadata_sink("default.audio.sink")


def node_id_by_name(dump: list[PwObject], node_name: str) -> int | None:
    for obj in dump:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        props = (obj.get("info") or {}).get("props") or {}
        if props.get("node.name") == node_name:
            node_id = obj.get("id")
            return node_id if isinstance(node_id, int) else None
    return None


def get_volume(node_id: int) -> tuple[float, bool] | None:
    """Read volume and mute status on the ``wpctl`` / GNOME scale (``1.0`` = 100 %)."""
    proc = run(["wpctl", "get-volume", str(node_id)])
    match = _WPCTL_VOLUME_RE.search(proc.stdout) if proc.returncode == 0 else None
    return (float(match.group("volume")), "[MUTED]" in proc.stdout) if match else None


def list_sink_names(dump: list[PwObject]) -> set[str]:
    names: set[str] = set()
    for obj in dump:
        info = obj.get("info") or {}
        props = info.get("props") or {}
        if props.get("media.class") == "Audio/Sink":
            name = props.get("node.name")
            if name:
                names.add(name)
    return names


def _route_info_pairs(info_field: object) -> dict[str, str]:
    """Decode the flat ``[count, k1, v1, k2, v2, ...]`` form used by route info."""
    if not isinstance(info_field, list) or len(info_field) < 3:
        return {}
    try:
        return dict(zip(info_field[1::2], info_field[2::2], strict=False))
    except TypeError:
        return {}


def find_speaker_sink(dump: list[PwObject]) -> str | None:
    """Auto-discover the sink whose device exposes a speaker output port.

    GNOME's speaker-shaped icon comes from a port whose ``port.type``
    is ``"speaker"``. We walk every ALSA device's ``EnumRoute`` array,
    mark the ones with at least one Output route of that type, and
    then map back to the Audio/Sink node attached to that device.

    Returns the first matching sink's ``node.name``, or ``None`` if no
    device on the system advertises a speaker port.
    """
    speaker_device_ids: set[int] = set()
    for obj in dump:
        if obj.get("type") != "PipeWire:Interface:Device":
            continue
        info = obj.get("info") or {}
        for route in (info.get("params") or {}).get("EnumRoute") or []:
            if route.get("direction") != "Output":
                continue
            pairs = _route_info_pairs(route.get("info"))
            if pairs.get("port.type") == "speaker":
                obj_id = obj.get("id")
                if isinstance(obj_id, int):
                    speaker_device_ids.add(obj_id)
                break

    for obj in dump:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        info = obj.get("info") or {}
        props = info.get("props") or {}
        if props.get("media.class") != "Audio/Sink":
            continue
        dev_id = props.get("device.id")
        try:
            dev_id_int = int(dev_id) if dev_id is not None else None
        except (TypeError, ValueError):
            dev_id_int = None
        if dev_id_int is not None and dev_id_int in speaker_device_ids:
            name = props.get("node.name")
            if isinstance(name, str) and name != COMBINE_NAME:
                return name
    return None


def loopback_output_node_id(dump: list[PwObject], pid: int) -> int | None:
    """Return the node id of the ``output.pw-loopback-<pid>`` stream."""
    return node_id_by_name(dump, f"output.pw-loopback-{pid}")
