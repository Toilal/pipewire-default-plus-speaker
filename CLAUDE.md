# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this project is

A Python daemon that runs as a `systemd --user` service and maintains
a PipeWire virtual sink which duplicates audio to the current default
sink **and** an auto-discovered speaker output. No PulseAudio modules.

It also retargets selected client streams to the combine sink
according to declarative rules — by default, Slack notifications are
routed to the combine so they play simultaneously on the headset and
the speaker.

The user-facing description and troubleshooting live in `README.md`
— read it first for behavior questions.

## Project layout

```
pyproject.toml          # Poetry, PEP 621, dev deps + tool configs
.pre-commit-config.yaml
src/pipewire_default_plus_speaker/
  __init__.py
  __main__.py           # python -m entry point
  cli.py                # main() — signal handling + event loop driver
  config.py             # Config dataclass + config.toml loader
  constants.py          # COMBINE_NAME, COMBINE_DESCRIPTION, EVENT_DEBOUNCE_SECS
  pw.py                 # read-only PipeWire CLI wrappers + graph discovery
  loopback.py           # State dataclass + pw-loopback subprocess lifecycle
  reconcile.py          # desired_targets / ensure_loopbacks / event debounce
  routing.py            # rule-based stream retargeting (Slack notifs by default)
  speaker_volume.py     # optional speaker volume override while mirroring
examples/
  config.toml           # template config for ~/.config/.../config.toml
systemd/
  default-plus-speaker-sink.service
install.sh / uninstall.sh
```

The Poetry script entry point `default-plus-speaker-sink` (declared
in `pyproject.toml`) is what the systemd unit invokes — `uv tool
install` drops it in `uv tool dir --bin` (usually `~/.local/bin/`), and
`install.sh` rewrites the unit's `ExecStart` to that path.

## Commands

Runtime deps: stdlib only. Dev deps managed by Poetry (black, ruff,
mypy, pre-commit).

```bash
./install.sh        # uv tool install (reinstall), then enables + restarts the unit.
./uninstall.sh      # disables the unit, uv tool uninstall.

# Dev install (creates .venv with dev deps + installs hooks):
poetry install --with dev
poetry run pre-commit install

# Iterate without reinstalling the wheel:
systemctl --user stop default-plus-speaker-sink.service
poetry run python -m pipewire_default_plus_speaker  # foreground, Ctrl-C to stop
systemctl --user start default-plus-speaker-sink.service

# Or reinstall after edits (rebuilds and restarts the service):
./install.sh

# Quality (also runs in pre-commit hooks):
poetry run black src/
poetry run ruff check src/ --fix
poetry run mypy

# Live logs:
journalctl --user -u default-plus-speaker-sink.service -f
```

Required CLI tools (checked by `install.sh`): `pw-dump`,
`pw-metadata`, `pw-mon`, `pw-loopback`, `wpctl`, `uv`. Python ≥ 3.11
(for `tomllib` in stdlib) — uv fetches one if the system Python is
older. Poetry is only needed for the dev environment.

## Architecture (the parts that aren't obvious from one file)

Read the module docstrings — they are the primary spec. The points
below survive across refactors.

### The two loopbacks

- **primary** (`loopback.spawn_primary`) — `pw-loopback` whose
  `--capture-props` declares `media.class = Audio/Sink` with
  `node.name = default_plus_speaker`. The process *is* what creates
  the virtual sink. Its playback target is the current default sink.
- **mirror** (`loopback.spawn_mirror`) — second `pw-loopback` that
  captures the combine's monitor port
  (`stream.capture.sink = true`) and plays into the discovered
  speaker.

Both are tracked in the `State` dataclass (`loopback.State`).

### Reconcile loop, not event handlers

The daemon does not react per-event. `cli.main` subscribes to
`pw-mon` and hands the stream to `reconcile.process_event_stream`,
which debounces event bursts for `EVENT_DEBOUNCE_SECS` (250 ms),
then calls `reconcile.reconcile()`:

1. Dumps the full PipeWire graph with `pw.pw_dump`.
2. Reverts any user/UI attempt to set the combine as default
   (`reconcile.revert_combine_as_default`).
3. Brings each loopback in line via `reconcile.ensure_loopbacks` —
   see "Collapse rules".
4. Forces or restores the speaker volume via
   `speaker_volume.reconcile_speaker_volume` (only when
   `mirror_volume` is configured or a saved volume is pending).
5. Applies routing rules to client streams via
   `routing.apply_routing`.

A single user action (replug headphones, switch default in GNOME)
emits a burst of events; we want exactly one reconcile pass per burst.

### Retarget, don't respawn

`_reconcile_loopback` (and `routing.apply_routing` for client streams)
**retargets** an existing node by writing `target.object` into
`pw-metadata`, rather than killing/respawning. Killing the primary
loopback tears down the combine sink node — any UI bound to that
node id (notably the GNOME shell volume slider) loses its binding.
Respawn is only the fallback for loopbacks when the metadata write
fails.

**Critical detail in `loopback.retarget`**: the value is written
verbatim, without surrounding quotes. `pw-metadata 305 target.object
default_plus_speaker` from a shell strips the quotes via shell parsing;
via `subprocess.argv` there is no shell, so adding quotes literally
stores `"default_plus_speaker"` (with quotes) and WirePlumber's
linker then fails to match `node.name`. This burned a debug session
— do not re-add quotes.

### Speaker auto-discovery

`pw.find_speaker_sink` walks every `PipeWire:Interface:Device`,
inspects its `EnumRoute` array, and picks the first one with an
Output route whose `port.type == "speaker"`. That is the same
property GNOME uses to render the 🔊 icon — do not hardcode PCI IDs
or node names. The `EnumRoute` `info` field is a flat
`[count, k1, v1, k2, v2, ...]` list decoded by
`pw._route_info_pairs`.

### Anti-default safeguards (must coexist)

Two mechanisms prevent the combine from ever becoming the system default:

1. The primary loopback sets `priority.session = 0` so WirePlumber's
   auto-election skips it (real outputs sit at 600–1500+).
2. `reconcile.revert_combine_as_default` watches
   `default.configured.audio.sink` (where GNOME/pavucontrol writes
   the user's manual choice, persisted by WirePlumber) and clears it
   whenever someone sets the combine.

Both are required — `priority.session` blocks auto-election only;
the watcher catches manual UI overrides.

### Collapse rules in `desired_targets`

`reconcile.desired_targets` returns `(primary_target, mirror_target)`.
Mirror is dropped (no duplication) whenever it would loop or be
redundant:

- default missing / unusable → primary points to speaker, no mirror.
- default == speaker → primary points to speaker, no mirror.
- default == combine itself → primary points to speaker, no mirror.
- speaker missing → primary points to default, no mirror.

Treat this function as the single source of truth for routing
decisions. New edge cases should be added here, not in
`_reconcile_loopback`.

### Volume semantics (don't "fix" this)

Lowering the combine's volume affects the default sink only — the
mirror loopback reads from the **monitor port** which is pre-volume.
The speaker keeps its own independent volume. This is documented
behavior, not a bug.

### Mirror volume override (`speaker_volume.py`)

Optional `mirror_volume` (off by default) forces the **speaker sink**
volume while the mirror runs, and restores the user's volume when the
mirror stops or on shutdown. It is the sink volume, not a gain on the
mirror stream, because the speaker volume is applied by the hardware
mixer downstream: a stream gain would clip. The default sink volume is
never touched. The saved user volume is persisted in
`$XDG_STATE_HOME/pipewire-default-plus-speaker/speaker-volume.json` so a
crash doesn't make the forced value stick. Volumes use the `wpctl`
(cubic, GNOME) scale and are read through `wpctl get-volume`, which
prints two decimals — `mirror_volume` is rounded accordingly so the
comparison converges instead of rewriting on every pass.

### Stream routing (Slack notifs → combine)

The `routing` module retargets selected client streams to the combine
sink. The default ruleset matches Slack notifications and routes them
to `default_plus_speaker`; huddle/call streams are intentionally left
alone.

- **Discriminator** (`DEFAULT_RULES` in `routing.py`): Slack/Chromium
  creates WebRTC streams at `node.latency = 512/48000` and Web Audio
  streams (notifs, UI sounds) at `node.latency = 1024/48000`. The
  default rule matches the latter only. This was established
  empirically — see the historical investigation if the discriminator
  ever stops working (look for changes in Slack/Electron behaviour).
- **User override**: set `[[rules]]` in
  `~/.config/pipewire-default-plus-speaker/config.toml` (template in
  `examples/config.toml`, loaded by `config.load_config`). If the
  `rules` key is absent, `DEFAULT_RULES` is used.
- **Manual selections preserved**: streams with an existing
  `target.object` or `node.target` (set by the app via `setSinkId`,
  by pavucontrol, etc.) are never overwritten — see
  `routing._stream_target_already_set`.
- **Idempotency**: `State.routed_streams` records ids already
  retargeted so a stream is touched at most once per appearance; ids
  that disappear are pruned each pass so reused ids get re-evaluated.

## Dev tooling

Quality is enforced via pre-commit hooks (configured in
`.pre-commit-config.yaml`):

- **black** — formatter (line length 100)
- **ruff** — linter (E, W, F, I, UP, B, SIM, RUF)
- **mypy** — strict type checking
- standard hygiene hooks (trailing whitespace, EOF newline, YAML/TOML
  syntax, large files)

Tool configurations live in `[tool.black]`, `[tool.ruff]`,
`[tool.mypy]` sections of `pyproject.toml`. The mypy `files = ["src"]`
setting scopes type checking to the package — examples and scripts
are not covered.

Decisions taken on this repository's issues are in `.pacenotes/decisions/`, one file each: read those about what you change, and ask before going against one. <!-- pacenotes:decisions -->
