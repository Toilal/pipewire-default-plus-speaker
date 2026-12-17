# pipewire-default-plus-speaker

A PipeWire virtual sink that duplicates audio to **both** the current default
sink and a fixed Speaker output. Pure PipeWire — no PulseAudio modules
required.

## Use case

Desktop with USB headphones (e.g. Logitech H340) as the default and built-in
speakers as a secondary output. Most apps play on the headphones; a few — chat
clients with mention sounds, alarms, calendar notifications — should also play
out loud on the speakers so you hear them even with the headphones off.

`pavucontrol` already lets you pick a sink per stream, but only one at a time.
This service exposes a `Default + Speaker` virtual sink: anything routed to it
plays on the **current default sink** *and* on the **speaker** at the same
time.

## How it works

* A long-running `pw-loopback` creates the virtual sink `default_plus_speaker`
  and pipes its input into whatever sink is the current system default.
* A second `pw-loopback` captures the virtual sink's monitor and pipes it
  into the speaker.
* When the default sink changes (headset plugged / unplugged, switched in
  GNOME), the primary loopback is **retargeted** via
  `pw-metadata target.object` — the combine sink itself is not destroyed and
  keeps the same node id, so UI bindings (notably the GNOME shell volume
  slider) stay coherent.
* The speaker is **auto-discovered** by walking the system's audio devices
  and finding the one whose `EnumRoute` exposes a port of type `speaker` —
  the same property GNOME uses to render the 🔊 icon. No PCI ID is
  hardcoded.
* `pw-mon` events are debounced (250 ms) so a user action (e.g. switching
  the default sink) triggers a single reconcile pass instead of a burst.

## Anti-loop / anti-confusion safeguards

* `priority.session = 0` on the combine — WirePlumber never elects it as
  the system default automatically.
* A watcher monitors `default.configured.audio.sink`. If anything (user via
  GNOME, another tool) sets the combine as default, the override is
  removed within a second and the previous auto-elected sink takes over.
* When the default sink happens to be the speaker itself, the combine, or
  no usable default exists, the second loopback is skipped — no
  self-feedback, no duplicate output.

## Requirements

* PipeWire 1.x
* WirePlumber 0.5+
* [uv](https://docs.astral.sh/uv/) (provides Python 3.11+ if the system
  one is older)
* CLI tools `pw-dump`, `pw-metadata`, `pw-mon`, `pw-loopback`, `wpctl`
  (shipped with the `pipewire` / `wireplumber` packages).

Tested on Ubuntu 26.04. Should work on any distro shipping recent
PipeWire / WirePlumber.

## Install

```bash
git clone https://github.com/Toilal/pipewire-default-plus-speaker.git
cd pipewire-default-plus-speaker
./install.sh
```

This installs the package as a uv tool (`uv tool install`, script in
`~/.local/bin/`), drops the systemd user unit in `~/.config/systemd/user/`,
then enables and (re)starts the service. Re-run it after pulling to
upgrade.

## Usage

Open `pavucontrol` (or any tool that lets you pick a sink per stream), go
to the **Playback** tab, find the stream you want to duplicate, and select
**Default + Speaker** as its output. The audio plays on your default sink
and on the speaker simultaneously.

The virtual sink also remembers its choice per stream across reboots
through WirePlumber's `state-stream` mechanism, identified by the
application's properties (most reliable: `application.process.binary`).

### Volume semantics

* Lowering the volume of the `Default + Speaker` sink lowers the volume of
  the **default sink only** — the speaker keeps its own volume.
  *Why:* the sink monitor port carries pre-volume audio, so the mirror
  loopback always feeds the speaker at the original level.
* The speaker's own volume is controlled independently through GNOME /
  `pavucontrol` / `wpctl` on the real speaker sink, just like before —
  unless `mirror_volume` is set (see below).

## Configuration

Optional, in `~/.config/pipewire-default-plus-speaker/config.toml` — copy
[`examples/config.toml`](examples/config.toml) as a starting point and
restart the service after editing.

* `mirror_volume` (disabled by default) — volume forced on the speaker
  while it only plays the mirrored audio, i.e. while another output such
  as a headset is the default sink. Same scale as GNOME / `wpctl`
  (`1.0` = 100 %). The default sink keeps its own volume and still plays
  the mirrored streams. Your speaker volume is saved beforehand and
  restored as soon as the speaker becomes the default again or the
  service stops (it survives a crash: the saved value lives in
  `~/.local/state/pipewire-default-plus-speaker/speaker-volume.json`).
  *Why the speaker sink itself:* its volume is applied by the hardware
  mixer at the end of the chain, so a gain on the mirror stream could
  only boost the signal by clipping it.
* `mirror_unmute = true` (disabled by default) — with `mirror_volume`,
  keep the speaker unmuted for the entire time the mirror runs, including
  between notifications. This overrides manual muting of the speaker and
  affects any other audio sent directly to it. If the speaker was muted
  before mirroring, the service mutes it again when the mirror stops.
* `[[rules]]` — which client streams are retargeted to the combine sink.
  The built-in default routes Slack notifications; see the example file.

## Uninstall

```bash
./uninstall.sh
```

## Troubleshooting

### "No sound on the speaker"

Check that your audio device isn't stuck in the **pro-audio** profile. In
that mode the speaker route is replaced by generic `pro-output-*` ports
that aren't mapped to physical outputs. Restore the HiFi profile via
*Settings → Sound → Output → Configuration* in GNOME, or with
`wpctl set-profile <device-id> <hifi-index>`.

### Logs

```bash
journalctl --user -u default-plus-speaker-sink.service -f
```

## License

MIT — see [LICENSE](./LICENSE).
