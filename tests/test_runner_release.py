"""Synthetic release API responses, harmless PE headers and in-memory archives."""
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.request
import zipfile

from test_layered_player import payload
from vehicle_runtime import (compatibility, library, managed_player, player, runner_adapters as adapters,
                             runner_release as release, runners, stock_player as stock)


class ReleaseCheck(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = self.root / "Local" / "VehicleForge"
        home.mkdir(parents=True)
        self.enterContext(patch.object(runners, "HOME", home))
        self.enterContext(patch.object(library, "HOME", home))
        self.enterContext(patch("vehicle_runtime.platform_support.local_app_data", return_value=home.parent))
        self.network = self.enterContext(patch.object(release, "_open", side_effect=AssertionError))
        self.path = self.executable("darner")
        self.sha = player.digest(self.path)

    def executable(self, family, extra=b""):
        spec = adapters.ADAPTERS[family]
        path = self.root / (family + " Übung") / spec.executable
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(payload("future") + b"\0".join(spec.markers) + extra)
        return path

    def darner(self, **overrides):
        return release.verify(self.path, "darner", self.sha, **({"consent": True} | overrides))

    def feed(self, family, contents, **override):
        tag = "v2027.01.05.01" if family == "darner" else "v1.2.3"
        name = "darner.exe" if family == "darner" else "LarpMoreBetter-1.2.3.zip"
        root = release._DARNER if family == "darner" else release._LMB
        asset = dict(id=45, name=name, size=len(contents),
                     browser_download_url=f"{root}/releases/download/{tag}/{name}")
        if family == "lmb":
            asset["digest"] = "sha256:" + sha256(contents).hexdigest()
        rows = [dict(tag_name=tag, assets=[asset | override])]
        self.network.side_effect = [io.BytesIO(json.dumps(rows).encode()), io.BytesIO(contents)]

    def with_local_archive(self):
        # The second fixture is a local copy. Networking only supplies the small feed.
        feed, body = self.network.side_effect
        row, = json.loads(feed.getvalue())
        (self.root / row["assets"][0]["name"]).write_bytes(body.getvalue())
        self.network.side_effect = [feed]

    def test_digest_of_an_archive_is_never_an_executable_pin_or_download_request(self):
        for family in ("lmb", "continued", "tequila", "darner"):
            with self.subTest(family=family):
                if family == "darner":
                    self.feed(family, self.path.read_bytes())
                    path, sha = self.path, self.sha
                elif family == "lmb":
                    path, files = self.lmb()
                    sha = player.digest(path)
                    self.feed(family, self.archive(files))
                else:
                    path, sha = self.classic(family)
                feed, _ = self.network.side_effect
                self.network.side_effect = [feed]
                self.network.reset_mock()
                target = release.verify(path, family, sha, consent=True)
                self.assertEqual(self.network.call_count, 1)
                self.assertEqual(adapters.release(target)["source"], adapters.UNVERIFIED)
                self.assertFalse(stock.approved(path, target, layered=True))
                self.assertFalse(list(self.root.rglob("*.zip")))

    def test_publisher_file_inventory_without_any_archive(self):
        for family, manifest in (("continued", False), ("tequila", True)):
            path, sha = self.classic(family)
            files = {"Portable/" + path.name: sha,
                     "Portable/shader-replace/test.bin": player.digest(path.parent / "shader-replace/test.bin")}
            if manifest:
                raw = json.dumps(dict(files=files)).encode()
                self.sidecar(raw, "release-manifest.json", digest="sha256:" + sha256(raw).hexdigest())
            else:
                self.sidecar("".join(f"{h}  {n}\n" for n,h in files.items()).encode())
            self.network.reset_mock()
            target = release.verify(path, family, sha, consent=True, version="1.2.3")
            self.assertEqual(self.network.call_count, 2)
            self.assertEqual(adapters.release(target)["source"], "official release")
            self.assertTrue(stock.available(path, target, sha))
            self.assertFalse(stock.approved(path, target, layered=True))
            self.assertFalse(list(self.root.rglob("*.zip")))

    def test_explicit_version_and_companions_fail_closed_without_an_archive(self):
        for fault in ("program", "shader", "partial"):
            path, sha = self.classic("continued")
            files = {path.name: sha}
            if fault == "program":
                files[path.name] = "e" * 64
            if fault == "shader":
                files["shader-replace/test.bin"] = "f" * 64
            self.sidecar(json.dumps(dict(files=files)).encode(), "runner-manifest.json")
            if fault == "partial":
                target = release.verify(path, "continued", sha, consent=True, version="1.2.3")
                self.assertEqual(adapters.release(target)["source"], adapters.UNVERIFIED)
            else:
                with self.assertRaisesRegex(ValueError, "differs"):
                    release.verify(path, "continued", sha, consent=True, version="1.2.3")
                self.assertFalse(adapters._receipt(sha).exists())

    def test_offline_missing_publisher_service_leaves_a_local_inventory_only(self):
        self.network.side_effect = release._NoChecksum("offline")
        target = self.darner()
        self.assertEqual(adapters.release(target)["source"], adapters.UNVERIFIED)
        self.assertFalse(stock.approved(self.path, target, layered=True))

    def test_darner_origin_by_size_and_published_hash_without_activation(self):
        self.feed("darner", self.path.read_bytes(), digest="sha256:" + self.sha)
        target = self.darner(version="9.9.9")
        self.assertEqual(target, "darner-stock-" + self.sha)
        self.assertEqual(adapters.version(target), "2027.01.05.01")
        self.assertEqual(adapters.release(target)["source"], "official release")
        self.assertEqual(self.network.call_count, 1)
        self.assertEqual(managed_player.identify(self.path, self.sha), target)
        self.assertTrue(stock.available(self.path, target, self.sha))
        self.assertFalse(stock.approved(self.path, target, layered=True))
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_consent_capability_and_fingerprint_are_separate(self):
        with self.assertRaises(PermissionError):
            self.darner(consent=False, independent=self.sha)
        with self.assertRaises(ValueError):
            self.darner(independent="0" * 64)
        with self.assertRaises(InterruptedError):
            self.darner(cancelled=lambda: True)
        with patch.dict(compatibility.HOSTS, {self.sha: ("legacy", 1)}), self.assertRaises(ValueError):
            self.darner(independent=self.sha)
        self.path.write_bytes(payload("no contract"))
        bad = player.digest(self.path)
        with self.assertRaisesRegex(ValueError, "game build"):
            release.verify(self.path, "darner", bad, consent=True, independent=bad)
        self.assertFalse(adapters._receipt(bad).exists())
        self.assertFalse(adapters._receipt(self.sha).exists())
        self.network.assert_not_called()

    def test_reject_injected_or_patched_runner(self):
        for name in ("vise.ini", "xinput1_4.dll", "unreviewed.asi", "runner-runtime.json"):
            sidecar = self.path.parent / name
            sidecar.write_bytes(b"foreign")
            with self.assertRaises(ValueError):
                self.darner(independent=self.sha)
            sidecar.unlink()
        adapted = self.executable("darner", b"VEHICLE_FORGE_STARTUP_ARCHIVE")
        sha = player.digest(adapted)
        with self.assertRaises(ValueError):
            release.verify(adapted, "darner", sha, consent=True, independent=sha)
        self.network.assert_not_called()

    def test_untrusted_url_wrong_size_and_bad_digest(self):
        for override in (dict(browser_download_url="https://example.invalid/darner.exe"), dict(size=1)):
            self.network.reset_mock()
            self.feed("darner", self.path.read_bytes(), **override)
            with self.assertRaises(ValueError):
                self.darner(version="2027.01.05.01")
            self.assertEqual(self.network.call_count, 1)
        self.feed("darner", bytes(self.path.stat().st_size), sha256="0" * 64)
        with self.assertRaises(ValueError):
            self.darner(version="2027.01.05.01")
        self.assertFalse(adapters._receipt(self.sha).exists())

    def test_redirect_must_stay_on_official_https_asset(self):
        handler = release._Redirect(r"lucia\.st/git/TrustNo1/Darner/v1\.2\.3/45/darner\.exe")
        url = "https://lucia.st/git/TrustNo1/Darner/v1.2.3/45/darner.exe"
        req = urllib.request.Request(release._DARNER + "/releases/download/v1.2.3/darner.exe")
        self.assertEqual(handler.redirect_request(req, None, 302, "", {}, url).full_url, url)
        for changed in (url.replace("https:", "http:"), url.replace("45", "46"),
                        url.replace("lucia.st", "lucia.st.example.invalid")):
            with self.assertRaises(ValueError):
                handler.redirect_request(req, None, 302, "", {}, changed)

    def test_independent_sha_does_not_authorize_untested_companion_files(self):
        path = self.executable("vodka")
        shader = path.parent / "shader-replace/a.dxil"
        shader.parent.mkdir()
        shader.write_bytes(b"original")
        sha = player.digest(path)
        key = adapters.ADAPTERS["vodka"].graphics
        expected = stock._inventory_hash({path.name: "1" * 64, "shader-replace/a.dxil": player.digest(shader)})
        self.enterContext(patch.dict(stock.PINS, {key: ("1" * 64, expected)}))
        with self.assertRaises(PermissionError):
            release.verify(path, "vodka", sha, consent=False)
        shader.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "companion"):
            release.verify(path, "vodka", sha, consent=True, independent=sha)
        self.assertFalse(adapters._receipt(sha).exists())
        shader.write_bytes(b"original")
        target = release.verify(path, "vodka", sha, consent=True, independent=sha.upper(), version="x")
        self.assertEqual(adapters.release(target)["source"], "independent SHA-256")
        self.assertEqual(adapters.version(target), "unknown")
        self.assertTrue(stock.available(path, target, sha))
        shader.write_bytes(b"tampered")
        self.assertFalse(stock.available(path, target, sha))
        self.network.assert_not_called()

    def lmb(self):
        path = self.executable("lmb")
        for filename in stock._LMB_FILES:
            (path.parent / filename).write_bytes(payload(filename))
        for name in ("shader-replace", *stock._LMB_DIRS):
            (path.parent / name).mkdir()
            (path.parent / name / "runtime.dat").write_bytes(b"companion")
        files = stock._runtime(path, "lmb-stock")
        return path, {name: file.read_bytes() for name, file in files.items()}

    def archive(self, files):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            for name, contents in files.items():
                archive.writestr("Portable/bin/" + name, contents)
        return stream.getvalue()

    def test_official_zip_digest_and_full_runtime_set(self):
        path, files = self.lmb()
        sha = player.digest(path)
        for changed in ({"SDL3.dll": b"altered"}, {"shader-replace/extra": b"x"},
                        {"larp_runtime.dll": b"x"}, {"../extra": b"x"}, {"LARP.EXE": b"x"}):
            self.feed("lmb", self.archive(files | changed))
            self.with_local_archive()
            with self.assertRaises(ValueError):
                release.verify(path, "lmb", sha, consent=True)
            self.assertFalse(adapters._receipt(sha).exists())
        self.feed("lmb", self.archive(files), digest="sha256:" + "0" * 64)
        self.with_local_archive()
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            release.verify(path, "lmb", sha, consent=True)
        self.feed("lmb", self.archive(files))
        self.with_local_archive()
        target = release.verify(path, "lmb", sha, consent=True)
        self.assertEqual(adapters.version(target), "1.2.3")
        self.assertTrue(stock.available(path, target, sha))

    def classic(self, family, changed=None, **extra):
        path = self.executable(family)
        shaders = path.parent / "shader-replace"
        shaders.mkdir(exist_ok=True)
        (shaders / "test.bin").write_bytes(b"fixture")
        files = {path.name: path.read_bytes(), "shader-replace/test.bin": b"fixture"}
        contents = self.archive(files | (changed or {}))
        root, name = release._CLASSIC[family]
        tag = ("v" if family == "tequila" else "vodka-continued-") + "1.2.3"
        asset = dict(id=45, name=name, size=len(contents), digest="sha256:" + sha256(contents).hexdigest(),
                     browser_download_url=f"{root}/releases/download/{tag}/{name}")
        rows = [dict(tag_name=tag, assets=[asset | extra])]
        self.network.side_effect = [io.BytesIO(json.dumps(rows).encode()), io.BytesIO(contents)]
        return path, player.digest(path)

    def test_classic_forks_require_the_correct_publisher_and_shader_set(self):
        for family in ("continued", "tequila"):
            with self.subTest(family=family):
                for invalid in [dict(digest="sha256:" + "0" * 64), dict(id=0, digest=None),
                                dict(browser_download_url="https://example.invalid/runner.zip"),
                                dict(changed={"shader-replace/test.bin": b"different"}),
                                dict(changed={"shader-replace/extra": b"x"})]:
                    path, sha = self.classic(family, **invalid)
                    self.with_local_archive()
                    with self.assertRaises(ValueError):
                        release.verify(path, family, sha, consent=True)
                    self.assertFalse(adapters._receipt(sha).exists())
                path, sha = self.classic(family)
                self.with_local_archive()
                target = release.verify(path, family, sha, consent=True)
                self.assertEqual(adapters.version(target), "1.2.3")
                self.assertTrue(stock.available(path, target, sha))
                self.assertEqual(managed_player.identify(path, sha), target)
                self.assertNotIn(target, adapters.GAMEPLAY)
                (path.parent / "shader-replace/test.bin").write_bytes(b"changed")
                self.assertFalse(stock.available(path, target, sha))

    def test_classic_layout_excludes_generated_children_and_leftovers(self):
        from vehicle_runtime.runner_selection import folder_candidates
        for family in ("tequila", "continued"):
            with self.subTest(family=family):
                path, sha = self.classic(family)
                (path.parent / "vodka.exe").write_bytes(payload("leftover"))
                sub = path.parent / "native"
                sub.mkdir()
                (sub / path.name).write_bytes(path.read_bytes())
                (sub / "tequila-native.exe").write_bytes(path.read_bytes())
                found, hints, notes = folder_candidates(path.parent, diagnostics=True)
                self.assertEqual(found, [])
                self.assertEqual(hints, [path])
                self.assertTrue(any("vodka.exe" in n for n in notes))
                self.assertEqual(folder_candidates(sub), ([], []))
                key = runners.add(path.parent)
                evidence = runners.inspect(key, display=True)
                self.assertEqual(evidence["identity"].family, family)
                self.assertTrue(evidence["reviewable"])
                self.assertFalse(runners.supports_startup(evidence))
                self.assertFalse(adapters._receipt(sha).exists())

    def test_existing_official_archive_reused_by_digest_without_redownload(self):
        for family in ("continued", "tequila"):
            with self.subTest(family=family):
                path, sha = self.classic(family)
                # Recreate the official asset bytes from the mocked feed.
                feed, payload = self.network.side_effect
                self.network.side_effect = [feed]
                current = self.network.call_count
                known = self.root / release._CLASSIC[family][1]
                known.write_bytes(payload.read())
                target = release.verify(path, family, sha, consent=True)
                self.assertEqual(self.network.call_count, current + 1)
                self.assertEqual(adapters.release(target)["source"], "official release")
                self.assertTrue(stock.available(path, target, sha))

    def test_offline_archive_needs_independent_checksum_and_full_inventory(self):
        path, sha = self.classic("tequila")
        _, payload = self.network.side_effect
        archive = self.root / "Paket für Offline.zip"
        archive.write_bytes(payload.read())
        pin = player.digest(archive)
        for bad in ("", "b" * 64, sha):
            with self.assertRaises(ValueError):
                release.verify(path, "tequila", sha, consent=True, independent=bad, archive=archive)
        shader = path.parent / "shader-replace/test.bin"
        shader.write_bytes(b"mismatch")
        with self.assertRaises(ValueError):
            release.verify(path, "tequila", sha, consent=True, independent=pin, archive=archive)
        self.assertFalse(adapters._receipt(sha).exists())
        shader.write_bytes(b"fixture")
        target = release.verify(path, "tequila", sha, consent=True, independent=pin.upper(), archive=archive)
        self.assertEqual(adapters.release(target)["archiveSha256"], pin)
        self.assertTrue(stock.available(path, target, sha))
        self.network.assert_not_called()

    def test_verified_rename_is_still_bound_to_an_intact_original_release(self):
        from vehicle_runtime.runner_selection import folder_candidates
        path, sha = self.classic("continued")
        self.with_local_archive()
        target = release.verify(path, "continued", sha, consent=True)
        other = path.with_name("Fahrzeug Test.exe")
        other.write_bytes(path.read_bytes())
        self.assertIsNone(managed_player.identify(other, sha))
        path.unlink()
        self.assertEqual(managed_player.identify(other, sha), target)
        self.assertTrue(stock.available(other, target, sha))
        self.assertEqual(folder_candidates(other.parent)[0], [other])
        (other.parent / "shader-replace/test.bin").write_bytes(b"different")
        self.assertIsNone(managed_player.identify(other, sha))

    def test_choosing_tools_or_bin_of_moonshot_is_diagnostic(self):
        from vehicle_runtime.runner_selection import folder_candidates
        root = self.root / "Moonshot"
        for name in ("tools", "bin"):
            (root / name).mkdir(parents=True)
        for name in ("larp-launcher.exe", "tools/larp_runtime.dll", "tools/larp-convert.exe"):
            (root / name).write_bytes(payload(name))
        for sub in (root, root / "tools", root / "bin"):
            found, hints, issues = folder_candidates(sub, diagnostics=True)
            self.assertFalse(found or hints)
            self.assertIn("Moonshot", issues[0])

    def test_late_change_and_cancellation_leave_no_receipt(self):
        def changed(*args):
            self.path.write_bytes(payload("different"))
            return "1.2.3"

        with patch.object(release, "_official", side_effect=changed), self.assertRaises(ValueError):
            self.darner()
        self.executable("darner")
        self.feed("darner", self.path.read_bytes())
        with self.assertRaises(InterruptedError):
            self.darner(cancelled=lambda: self.network.call_count >= 1)
        self.assertFalse(adapters._receipt(self.sha).exists())

    def sidecar(self, data, name="SHA256SUMS.txt", **override):
        feed, body = self.network.side_effect
        row, = json.loads(feed.read())
        asset, = row["assets"]
        asset.pop("digest", None)
        checksum = dict(id=511, name=name, size=len(data),
                        browser_download_url=asset["browser_download_url"].rsplit("/", 1)[0] + "/" + name)
        row["assets"].append(checksum | override)
        self.network.side_effect = [io.BytesIO(json.dumps([row]).encode()), io.BytesIO(data), body]

    def test_release_list_file_reuses_local_zip_for_both_classic_families(self):
        for family in ("continued", "tequila"):
            with self.subTest(family=family):
                path, sha = self.classic(family)
                feed, body = self.network.side_effect
                self.network.side_effect = [feed, body]
                name = release._CLASSIC[family][1]
                raw = body.getvalue()
                (self.root / name).write_bytes(raw)
                pin = sha256(raw).hexdigest()
                manifest = (f"\ufeff{'0'*64}  linux.tar.gz\r\n{pin.upper()}  {name}\r\n").encode()
                self.sidecar(manifest)
                self.network.reset_mock()
                target = release.verify(path, family, sha, consent=True, version="1.2.3")
                self.assertEqual(self.network.call_count, 2)
                self.assertTrue(self.network.call_args.args[0].endswith("/SHA256SUMS.txt"))
                self.assertEqual(adapters.release(target)["source"], "official release")
                self.assertTrue(stock.available(path, target, sha))

    def test_lmb_individual_checksum_and_darner_direct_pin(self):
        path, files = self.lmb()
        raw = self.archive(files)
        self.feed("lmb", raw)
        (self.root / "LarpMoreBetter-1.2.3.zip").write_bytes(raw)
        self.sidecar(sha256(raw).hexdigest().encode(), "LarpMoreBetter-1.2.3.zip.sha256")
        target = release.verify(path, "lmb", player.digest(path), consent=True)
        self.assertTrue(stock.available(path, target, player.digest(path)))
        self.assertEqual(adapters.release(target)["source"], "official release")
        self.network.reset_mock()
        self.feed("darner", self.path.read_bytes(), sha256=self.sha.upper())
        self.assertEqual(adapters.release(self.darner())["source"], "official release")
        self.assertEqual(self.network.call_count, 1)

    def test_no_downgrade_on_bad_checksum_malformed_response_or_wrong_source(self):
        name = release._CLASSIC["continued"][1]
        bad = "a" * 64
        for line, changes in (
                (f"{bad}  {name}", {}),
                (f"oops  {name}", {}),
                (f"{bad}  {name}\n{'b'*64} *{name}", {}),
                (f"{bad}  {name}", {"browser_download_url": "https://example.invalid/SHA256SUMS.txt"}),
                (f"{bad}  {name}", {"size": 2**30}),
                (f"{bad}  {name}", {"digest": "sha256:" + bad})):
            with self.subTest(line=line, changes=changes):
                path, sha = self.classic("continued")
                feed, raw = self.network.side_effect
                (self.root / name).write_bytes(raw.getvalue())
                self.network.side_effect = [feed, raw]
                self.sidecar(line.encode(), **changes)
                with self.assertRaises(ValueError) as exc:
                    release.verify(path, "continued", sha, consent=True)
                self.assertNotIsInstance(exc.exception, release._NoChecksum)
                self.assertFalse(adapters._receipt(sha).exists())
        for broken in ([{}], [{"tag_name":"v1.2.3", "assets":[{"size":4}]}]):
            self.network.side_effect = [io.BytesIO(json.dumps(broken).encode())]
            with self.assertRaises(ValueError) as exc:
                release.verify(path, "continued", sha, consent=True)
            self.assertNotIsInstance(exc.exception, release._NoChecksum)
        self.network.side_effect = OSError("offline")
        with self.assertRaises(OSError):
            release.verify(path, "continued", sha, consent=True)
        self.assertFalse(adapters._receipt(sha).exists())

    def test_unpublished_digest_uses_only_local_inventory_with_no_trust_claim(self):
        path, sha = self.classic("continued", digest=None)
        target = release.verify(path, "continued", sha, consent=True, version="1.2.3")
        self.assertEqual(self.network.call_count, 1)
        self.assertEqual(adapters.release(target)["source"], adapters.UNVERIFIED)
        self.assertTrue(stock.available(path, target, sha))
        self.assertFalse(stock.approved(path, target, layered=True))
        self.assertEqual(managed_player.identify(path, sha), target)
        key = runners.add(path)
        row = runners.inspect(key, display=True)
        self.assertTrue(row["origin_unverified"])
        self.assertEqual(row["compatibility"], adapters.Status.EXPERIMENTAL)
        self.assertIn("unconfirmed", row["compatibility_state"])
        (path.parent / "shader-replace/test.bin").write_bytes(b"changed")
        self.assertFalse(stock.available(path, target, sha))
        with self.assertRaises(ValueError):
            release.inspect_selected(path, cancelled=lambda:False)

    def test_absent_feed_and_unlisted_releases_use_the_same_capability_check(self):
        for family in adapters.ADAPTERS:
            with self.subTest(family=family):
                if family == "lmb":
                    path, _ = self.lmb()
                else:
                    path = self.executable(family)
                    if adapters.ADAPTERS[family].graphics:
                        shader = path.parent / "shader-replace/new.dxil"
                        shader.parent.mkdir(exist_ok=True)
                        shader.write_bytes(b"future")
                self.network.side_effect = [io.BytesIO(b"[]")]
                self.network.reset_mock()
                target, sha = release.inspect_selected(path, cancelled=lambda:False)
                self.assertEqual(self.network.call_count, int(family in release._FEEDS))
                self.assertEqual(adapters.release(target)["source"], adapters.UNVERIFIED)
                self.assertTrue(stock.available(path, target, sha))
                self.assertFalse(stock.approved(path, target, layered=True))

    def test_newer_version_cannot_be_compared_to_an_unrelated_archive(self):
        path, sha = self.classic("tequila")
        self.network.reset_mock()
        # A newer local version should not download or be certified against another ZIP.
        target = release.verify(path, "tequila", sha, consent=True, version="7.5.4")
        self.assertEqual(self.network.call_count, 1)
        self.assertEqual(adapters.release(target)["source"], adapters.UNVERIFIED)

    def test_incomplete_or_incompatible_runner_cannot_gain_an_automatic_inventory(self):
        path = self.executable("tequila")
        (path.parent / "shader-replace").mkdir()
        sha = player.digest(path)
        with self.assertRaisesRegex(ValueError, "shader"):
            release.inspect_selected(path, cancelled=lambda:False)
        self.assertFalse(adapters._receipt(sha).exists())
        with patch.object(player, "executable_architecture", return_value="ARM64"):
            with self.assertRaisesRegex(ValueError, "x64"):
                release.inspect_selected(path, cancelled=lambda:False)
        self.assertFalse(adapters._receipt(sha).exists())
        self.network.assert_not_called()

    def test_sha256_is_tied_to_the_exact_name_and_format(self):
        from vehicle_runtime import runner_checksums as checksums
        digest = "f" * 64
        def read(text):
            return checksums.resolve({"name":"host.zip"}, [{"name":"checksums.txt", "size":len(text)}],
                                     lambda entry: text.encode())
        self.assertEqual(read(f"SHA256 (host.zip) = {digest}"), digest)
        self.assertEqual(read(f"{digest} *./host.zip"), digest)
        self.assertIsNone(read(f"{digest}  backup/host.zip"))
        with self.assertRaises(ValueError):
            read(digest)
        with self.assertRaises(ValueError):
            checksums.metadata({"sha256":digest, "digest":"sha256:"+"0"*64})
