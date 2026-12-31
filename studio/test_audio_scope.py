"""Real PCM only, with no system or game audio output."""
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from audio_scope import AudioScope, decibels, spectrum, trace
from engine_sound.levels import PCMFeed


class SignalViews(unittest.TestCase):
    def test_trace_preserves_single_sample_peaks_and_partial_history(self):
        samples = np.zeros(48000, dtype="f4")
        samples[[4, 47999]] = [.875, -.75]
        low, high = trace(samples, 48000, 300)
        self.assertEqual(len(high), 300)
        self.assertEqual(high[0], .875)
        self.assertEqual(low[-1], -.75)
        low, high = trace(samples[:480], 48000, 300)
        self.assertEqual(len(low), 3)
        self.assertEqual(high[0], .875)
        self.assertEqual(decibels(0), "−∞")
        self.assertEqual(decibels(.5), "−6.0")
        self.assertEqual(decibels(1), "0.0")

    def test_frequency_bands_use_the_actual_sample_rate(self):
        for rate in (24000, 44100, 48000):
            n, k = 4096, 85
            mono = .55 * np.sin(2*np.pi*k*np.arange(n)/n)
            bands = spectrum(mono, rate, 95)
            bounds = np.geomspace(20, min(20000, rate/2), 96)
            self.assertEqual(bands.argmax(), np.searchsorted(bounds[1:], k*rate/n))
            self.assertAlmostEqual(bands.max(), .55, places=4)
        self.assertIsNone(spectrum(np.ones(20), 48000, 80))


class Monitor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.scope = AudioScope(source="Studio preview")
        self.scope.setAttribute(Qt.WA_DontShowOnScreen)
        self.scope.resize(300, 115)
        self.scope.show()
        self.app.processEvents()
        self.addCleanup(self.scope.deleteLater)
        self.addCleanup(self.scope.hide)
        self.feed = PCMFeed(48000)

    def test_idle_hidden_pause_and_finish_do_not_accumulate_ui_work(self):
        s, feed = self.scope, self.feed
        self.assertFalse(s.timer.isActive())
        self.assertIsNone(s.frame)
        s.attach(feed)
        self.assertTrue(s.timer.isActive())
        self.assertEqual(s.status.text(), "Starting")
        feed.push(np.zeros((480, 2)), rpm=731)
        s.refresh()
        self.assertEqual(s.status.text(), "Playing")
        self.assertEqual(s.rpm.text(), "731 RPM")
        self.assertEqual(s.clip.text(), "No clip")
        self.assertEqual(s.frame.rms, 0)
        first = s.frame
        feed.set_status("paused")
        s.refresh()
        self.assertIs(first, s.frame)
        self.assertEqual(s.status.text(), "Paused")
        self.assertGreater(s.timer.interval(), 100)
        s.hide()
        self.assertFalse(s.timer.isActive())
        feed.push(np.full((480, 2), .125), rpm=800)
        s.show()
        self.app.processEvents()
        self.assertEqual(s.status.text(), "Playing")
        self.assertEqual(s.frame.frames, 960)
        feed.set_status("ended")
        s.refresh()
        self.assertEqual(s.status.text(), "Ended")
        self.assertFalse(s.timer.isActive())
        s.stop()
        self.assertEqual(s.status.text(), "Ended")
        self.assertEqual(s.frame.frames, 960)
        s.clear()
        self.assertIsNone(s.plot.frame)
        self.assertFalse(s.timer.isActive())
        self.assertTrue(s.rpm.isHidden())
        self.assertFalse(s.clip.text())

    def test_time_and_gain_only_change_the_picture_and_spectrum_is_optional(self):
        s = self.scope
        samples = .1*np.cos(np.arange(4800)/10.)
        self.feed.push(samples, rpm=1800)
        s.attach(self.feed)
        before = s.frame.mono.copy()
        self.assertEqual(s.plot.zoom, 8)
        text = s.meters.text()
        with patch("audio_scope.spectrum", wraps=spectrum) as fft:
            next(x for x in s.times.actions() if x.data() == 100).trigger()
            next(x for x in s.gains.actions() if x.data() == 32).trigger()
            self.assertEqual(s.plot.window, 100)
            self.assertEqual(s.plot.zoom, 32)
            self.assertFalse(s.grab().isNull())
            fft.assert_not_called()
            self.assertEqual(s.clip.text(), "No clip")
            self.assertEqual(s.meters.text(), text)
            s.spectrum.trigger()
            self.assertFalse(s.grab().isNull())
            self.assertTrue(s.plot.frequency)
            fft.assert_called_once()
            s.refresh()
            s.grab()
            fft.assert_called_once()
        np.testing.assert_array_equal(s.frame.mono, before)
        self.assertEqual(s.frame.frames, len(samples))

    def test_full_scale_distinct_from_overload_and_each_new_play_resets_hold(self):
        s = self.scope
        self.feed.push(np.array([[1., -1.]]))
        s.attach(self.feed)
        self.assertEqual(s.clip.text(), "Full scale")
        self.feed.push(np.array([[1.1, 0.]]))
        self.feed.push(np.zeros((48000, 2)))
        s.refresh()
        self.assertEqual(s.clip.text(), "Clip")
        self.assertEqual(s.frame.peak, 0)
        self.assertAlmostEqual(s.frame.highest, 1.1)
        s.hold.trigger()
        self.assertIn("Hold", s.meters.text())
        replacement = PCMFeed(44100)
        replacement.push(np.ones(600)*.5)
        s.attach(replacement, source="Native sample")
        self.assertEqual(s.frame.highest, .5)
        self.assertEqual(s.source.text(), "Native sample")
        self.assertTrue(s.rpm.isHidden())
        self.assertEqual(s.clip.text(), "No clip")
        replacement.set_status("error")
        s.stop()
        self.assertEqual(s.status.text(), "Error")
        self.assertFalse(s.timer.isActive())

    def test_controls_fit_small_audio_workspace_and_survive_repeated_switches(self):
        s = self.scope
        count = len(s.options.menu().actions())
        for rate in (24000, 48000, 44100):
            feed = PCMFeed(rate)
            feed.push(np.full((480, 2), .07), rpm=10325)
            s.attach(feed, source="Long source name "*10)
            s.refresh()
            self.app.processEvents()
            self.assertLessEqual(s.width(), 300)
            self.assertLessEqual(s.height(), 115)
            for w in (s.options, s.status, s.meters, s.clip, s.rpm, s.plot):
                self.assertTrue(s.rect().contains(w.geometry()))
            self.assertEqual(len(s.options.menu().actions()), count)
            s.stop()
            self.assertEqual(s.status.text(), "Stopped")
