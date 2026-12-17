import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from pipewire_default_plus_speaker import speaker_volume as speaker
from pipewire_default_plus_speaker.loopback import State


class SpeakerVolumeTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "volume.json"
        self.enterContext(patch.object(speaker, "SAVED_VOLUME_PATH", self.path))
        self.state = State(mirror=Mock(), mirror_target="speaker", mirror_volume=1.0)
        self.dump = [
            {
                "type": "PipeWire:Interface:Node",
                "id": 72,
                "info": {"props": {"node.name": "speaker"}},
            }
        ]
        self.run = self.enterContext(patch.object(subprocess, "run"))
        self.run.return_value = subprocess.CompletedProcess([], 0, "Volume: 1.00 [MUTED]\n")

    def test_volume_alone_respects_mute(self) -> None:
        speaker.reconcile_speaker_volume(self.state, self.dump)
        self.assertEqual(self.run.call_count, 1)
        self.assertEqual(self.run.call_args.args[0], ["wpctl", "get-volume", "72"])

    def test_unmute_at_target_volume_and_restore_after_restart(self) -> None:
        self.state.mirror_unmute = True
        speaker.reconcile_speaker_volume(self.state, self.dump)
        self.assertEqual(self.run.call_args.args[0], ["wpctl", "set-mute", "72", "0"])
        restarted = State(saved_speaker_volume=speaker.load_saved_volume())
        speaker.reconcile_speaker_volume(restarted, self.dump)
        self.assertEqual(self.run.call_args_list[-2].args[0], ["wpctl", "set-mute", "72", "1"])
        self.assertEqual(self.run.call_args.args[0], ["wpctl", "set-volume", "72", "1.00"])
        self.assertFalse(self.path.exists())

    def test_old_state_preserves_saved_level(self) -> None:
        self.path.write_text('{"sink": "speaker", "volume": 0.43}')
        self.state.saved_speaker_volume = speaker.load_saved_volume()
        self.state.mirror_unmute = True
        speaker.reconcile_speaker_volume(self.state, self.dump)
        self.assertEqual(speaker.load_saved_volume(), speaker.SavedVolume("speaker", 0.43, True))
        self.run.reset_mock()
        speaker.restore_speaker_volume(self.state, self.dump)
        self.assertEqual(self.run.call_count, 2)
        self.assertEqual(self.run.call_args.args[0], ["wpctl", "set-volume", "72", "0.43"])
