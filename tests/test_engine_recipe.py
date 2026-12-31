"""Engine recipes persist independently of handling, native voices and plugin approval."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import numpy as np
import project
import engine_audio
from engine_sound.__main__ import project_engine
from engine_sound.audition import Audition, Controls
from engine_sound.design import LAYOUTS, check, draft, read_engine
from engine_sound.settings import automatic, installed_recipe, request, source_values
from engine_sound.synth import library_path
from test_package_status import fixture
from vehicle_runtime import library, package_status

REQUEST = dict(engine_sound_mode="synthesized", engine=dict(cylinders=6, layout="flat",
               displacement_l=3.0, redline_rpm=7200, exhaust="sport"))


class RecipeTests(unittest.TestCase):
    def test_explicit_measurements_take_precedence_over_estimates(self):
        for edition in ("Legacy", "Enhanced"):
            p = dict(gta5=dict(edition=edition, vehicle={"audioNameHash": "v8"},
                               sourceHandling={"nInitialDriveGears": 8, "fDriveInertia": .9}))
            self.assertEqual(source_values(p, {}), {})
            doc = dict(extras=dict(engine={"cylinderCount": 6, "idleRPM": 770, "displacementL": 3.2,
                                           "layout": "flat", "aspiration": "turbocharged", "boostBar": .8}))
            measured = source_values(p, doc)
            self.assertEqual(measured, dict(cylinders=6, idle_rpm=770, displacement_l=3.2, layout="flat",
                                            aspiration="turbocharged", boost_bar=.8))
            guessed = automatic(measured)
            self.assertEqual(guessed, dict(measured, redline_rpm=6500))
            self.assertEqual(read_engine(guessed)[0]["idle_rpm"], 770)
            p["gta5"]["engine"] = {"cylinders": 3, "redline_rpm": float("nan")}
            self.assertNotIn("cylinders", source_values(p, doc))

    def test_all_supported_configurations_available_without_live_device(self):
        for count, layout in LAYOUTS:
            raw = automatic(dict(cylinders=count, layout=layout))
            check(draft("demo", raw))
            self.assertEqual(raw["cylinders"], count)

    def test_donor_default_preserves_legacy_cli_and_inactive_edits(self):
        for cfg in ({}, {"engine": REQUEST["engine"]}, dict(REQUEST, engine_sound_mode="donor")):
            self.assertIsNone(request("demo", cfg))
        with self.assertRaises(ValueError):
            request("demo", dict(REQUEST, engine_sound_mode="other"))
        self.assertIsNone(installed_recipe({}))

    def test_bad_recipe_cannot_request_commands_or_use_another_vehicle(self):
        record = request("demo", REQUEST)
        for changes in (dict(playback="external"), dict(plugin="example.asi"), dict(schema=True),
                        dict(engine=dict(REQUEST["engine"], redline_rpm=0)), dict(modelHash=project.model_hash("other"))):
            with self.assertRaises(ValueError):
                engine_audio.choice(dict(modelId="demo", modelHash=project.model_hash("demo"),
                                         engineSound=dict(record, **changes)), manifest=True)

    def test_install_update_and_restore_native_without_affecting_other_models(self):
        with tempfile.TemporaryDirectory() as work, patch("native_preflight.check_package"):
            base = Path(work)
            (base/"Installed").mkdir()
            first, second = base/"incoming", base/"another"
            row = fixture(first)
            other = fixture(second, "other")
            library.publish("other", second, base)
            row["nativeAudio"] = "motor"
            native = package_status.revision(row)
            row["engineSound"] = request("example", REQUEST)
            project.save(first/"package.json", row)
            library.publish("example", first, base)
            installed = base/"Installed/example"
            check_row = library.check_build(installed)
            self.assertEqual(project_engine(installed/"package.json"), ("example", REQUEST["engine"]))
            self.assertEqual(engine_audio.choice(check_row, manifest=True), "motor")
            self.assertNotEqual(native, package_status.revision(check_row))
            row.pop("engineSound")
            project.save(first/"package.json", row)
            library.publish("example", first, base)
            self.assertEqual(package_status.revision(library.check_build(installed)), native)
            self.assertEqual(library.check_build(base/"Installed/other"), other)

    def test_driver_error_stops_worker(self):
        with patch("engine_sound.audition.Engine", side_effect=OSError("device failed")):
            live = Audition("demo", REQUEST["engine"], Controls(800, 0, .2))
            live.start()
            live.close()
            self.assertEqual(live.error, "device failed")
            self.assertFalse(live.thread.is_alive())

    def test_optional_native_draft_generates_bounded_audio_and_stops(self):
        try:
            library_path()
        except FileNotFoundError:
            self.skipTest("Optional synthesis DLL unavailable")
        completed = threading.Event()
        frames = []
        class MemoryOutput:
            def write(self, block):
                frames.append(block)
                if len(frames) == 40:
                    completed.set()
            def ready(self):
                return not completed.is_set()
            def close(self):
                self.closed = True
        out = MemoryOutput()
        with patch("engine_sound.audition.Output", return_value=out):
            live = Audition("demo", REQUEST["engine"], Controls(4600, .8, .25, True))
            live.start()
            try:
                self.assertTrue(completed.wait(5), live.error)
            finally:
                live.close()
            self.assertTrue(out.closed)
            self.assertFalse(live.thread.is_alive())
            self.assertGreater(live.rpm, 1100)
            audio = np.vstack(frames)
            self.assertEqual(audio.shape, (40 * 480, 2))
            self.assertGreater(float(abs(audio).max()), 1e-6)
            self.assertLessEqual(float(abs(audio).max()), .25)
