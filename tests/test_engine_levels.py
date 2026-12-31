"""The Studio preview meter reads post-limiter writes without an audio device."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

from engine_sound import audition
from engine_sound.levels import PCMFeed


class Levels(unittest.TestCase):
    def test_partial_and_wrapped_blocks_retain_the_latest_second(self):
        feed = PCMFeed(1000)
        self.assertIsNone(feed.snapshot())
        original = feed._ring
        source = np.sin(np.arange(3113)/70.)
        end = 0
        for n in (33, 451, 511, 20, 40, 1000, 1058):
            part = source[end:end+n].copy()
            feed.push(part, rpm=1900.1)
            part[:] = 0
            end += n
            frame = feed.snapshot()
            self.assertEqual(frame.frames, end)
            self.assertEqual(frame.rpm, 1900)
            np.testing.assert_array_equal(frame.mono, source[max(0,end-1000):end].astype("f4"))
            self.assertFalse(frame.mono.flags.writeable)
            self.assertIsNone(feed.snapshot(after=end))
            self.assertIs(feed._ring, original)
        self.assertEqual(original.nbytes, 8000)

    def test_opposite_phases_and_one_channel_overload_are_not_lost(self):
        feed = PCMFeed(1000)
        feed.push(np.array([[.75, -.75]]))
        first = feed.snapshot()
        self.assertEqual(first.mono[0], 0.)
        self.assertEqual(first.peak, .75)
        self.assertEqual(first.rms, .75)
        feed.push(np.array([[1.25, 0.]]))
        self.assertEqual(feed.snapshot().highest, 1.25)
        feed.push(np.full((100, 1), .25))
        later = feed.snapshot()
        self.assertEqual(later.peak, .25)
        self.assertEqual(later.rms, .25)
        self.assertEqual(later.highest, 1.25)
        self.assertEqual(first.highest, .75)

    def test_ui_discards_a_snapshot_if_writer_advanced_mid_copy(self):
        feed = PCMFeed(1000)
        feed.push(np.full(950, .25))
        alloc = np.empty
        next_block = np.full(120, .5)
        def advance(*args, **kwargs):
            feed.push(next_block)
            return alloc(*args, **kwargs)
        with patch("engine_sound.levels.np.empty", side_effect=advance):
            self.assertIsNone(feed.snapshot())
        fresh = feed.snapshot()
        self.assertEqual(fresh.frames, 1070)
        np.testing.assert_array_equal(fresh.mono, [.25]*880+[.5]*120)

    def test_reject_invalid_telemetry_without_inventing_a_frame(self):
        for rate in (-1, 0, 1e99, 1.25):
            with self.assertRaises(ValueError):
                PCMFeed(rate)
        feed = PCMFeed(48000)
        for data in (np.nan, [], [float("inf")], [float("nan")], np.empty((48, 3)),
                     np.ones((8, 2, 1)), np.array([3], dtype=np.int16)):
            self.assertFalse(feed.push(data))
        self.assertEqual(feed.frames, 0)
        self.assertIsNone(feed.snapshot())
        self.assertEqual(feed.status, "starting")
        with self.assertRaises(ValueError):
            feed.set_status("unknown")

    def test_audition_transfers_exactly_submitted_blocks_and_actual_rpm(self):
        controls = audition.Controls(3200, .4, .45, interior=True, device="test")
        worker = audition.Audition("example", {}, controls)
        cfg = {"engine":{"idle_rpm":700, "redline_rpm":7200}}
        block = np.linspace(-3., 1., 960).reshape(480, 2)
        original = block.copy()
        accepted = []
        output = Mock()

        def submit(data):
            self.assertEqual(worker.levels.frames, len(accepted)*len(block))
            if len(accepted) == 2:
                raise OSError("Preview device unavailable")
            accepted.append(data.copy())
        output.write.side_effect = submit
        with (patch.object(audition, "draft", return_value=cfg), patch.object(audition, "check"),
              patch.object(audition, "Output", return_value=output) as open_device,
              patch.object(audition, "Engine") as engine):
            engine.return_value.step.return_value = block
            worker._play()
            open_device.assert_called_once_with(preview_device="test")
            output.close.assert_called_once()
            self.assertTrue(engine.return_value.step.call_args.kwargs["interior"])
            sent_rpm = engine.return_value.step.call_args_list[1].args[0]
        self.assertEqual(len(accepted), 2)
        np.testing.assert_array_equal(block, original)
        np.testing.assert_array_equal(accepted[0], .05*np.tanh(original))
        np.testing.assert_array_equal(accepted[1], .10*np.tanh(original))
        final = worker.levels.snapshot()
        self.assertEqual(final.frames, 960)
        np.testing.assert_array_equal(final.mono, np.vstack(accepted).astype("f4").mean(axis=1))
        self.assertEqual(final.rpm, round(sent_rpm))
        self.assertNotEqual(final.rpm, controls.rpm)
        self.assertEqual(worker.levels.status, "error")
        self.assertEqual(worker.error, "Preview device unavailable")

    def test_early_close_neither_claims_playback_nor_opens_output(self):
        worker = audition.Audition("example", {}, audition.Controls(700, 0, .2))
        worker.close()
        cfg = {"engine":{"idle_rpm":700, "redline_rpm":7200}}
        with (patch.object(audition, "draft", return_value=cfg), patch.object(audition, "check"),
              patch.object(audition, "Output") as output, patch.object(audition, "Engine")):
            worker._play()
            output.assert_not_called()
        self.assertEqual(worker.levels.status, "stopped")
        self.assertIsNone(worker.levels.snapshot())
