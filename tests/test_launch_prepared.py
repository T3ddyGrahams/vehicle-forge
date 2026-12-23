import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from project import save
from vehicle_runtime import reference_host as host
from vehicle_runtime.package_status import revision

class LaunchPrepared(unittest.TestCase):
    @patch("vehicle_runtime.platform_support.IS_WINDOWS", True)
    def test_stage_only_when_pending_and_reject_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            provider=base/"data/vise_addons"
            provider.mkdir(parents=True)
            save(base/"multi-host.json",dict(root=tmp,provider="data/vise_addons",lastBody="abc"))
            row={"modelId":"example"}
            with patch.object(host.runners,"require",return_value=base), patch.object(host,"idle") as idle, patch("vehicle_runtime.library.discover",return_value=[row]), patch.object(host,"verified_snapshot",return_value=True), patch.object(host,"stage") as stage, patch.object(host,"launch",return_value=42) as launch:
                self.assertEqual(host.launch_prepared("profile"),42)
                stage.assert_called_once_with("profile")
                stage.reset_mock()
                save(provider/"index.json",dict(body="abc",models=["example"],revisions={"example":revision(row)}))
                self.assertEqual(host.launch_prepared("profile"),42)
                stage.assert_not_called()
                with patch.object(host,"storage_id",return_value="new-store"):
                    self.assertEqual(host.launch_prepared("profile"),42)
                    stage.assert_called_once_with("profile")
                launch.reset_mock()
                idle.side_effect=ValueError("Close the test host first")
                with self.assertRaises(ValueError):
                    host.launch_prepared("profile")
                launch.assert_not_called()
    def test_missing_or_changed_staged_file(self):
        from project import digest
        with tempfile.TemporaryDirectory() as tmp:
            provider=Path(tmp)
            paths=["startup.deflate","resources.tsv","vehicles.lang","changesets/ccs_core_vehicle_nonrpf.meta"]
            for name in paths:
                file=provider/name
                file.parent.mkdir(exist_ok=True)
                file.write_bytes(b"fixture")
            from startup_family import PLATE_POLICY
            index={"stagedFiles":{name:digest(provider/name) for name in paths}}
            self.assertFalse(host.verified_snapshot(provider,index,{}))
            index["platePolicy"]=PLATE_POLICY
            (provider/"resources.tsv").write_bytes(b"changed")
            self.assertFalse(host.verified_snapshot(provider,index,{}))
            (provider/"resources.tsv").unlink()
            self.assertFalse(host.verified_snapshot(provider,index,{}))

    @patch("vehicle_runtime.platform_support.IS_WINDOWS", True)
    def test_incomplete_configuration(self):
        with patch.object(host.runners,"require",side_effect=ValueError("Missing component")):
            with self.assertRaisesRegex(ValueError,"Missing component"):
                host.launch_prepared("profile")

    def test_external_play_does_not_treat_missing_package_as_uninstall(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            save(base/"catalog.json", [{"model":"first"}, {"model":"second"}])
            rows = [{"modelId":"first"}]
            with patch("vehicle_runtime.package_storage.runtime_data", return_value=base):
                with self.assertRaisesRegex(ValueError, "second"):
                    host.check_installed_catalog(base, rows)
                host.check_installed_catalog(base, rows + [{"modelId":"second"}])
                save(base/"catalog.json", [{"model":"first"}])
                host.check_installed_catalog(base, rows)
