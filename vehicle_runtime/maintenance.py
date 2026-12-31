"""Conservative local maintenance. Every destructive action uses a reviewed plan."""
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
import secrets
import zlib

from . import app_release as release, app_update
from .app_release import safe, checksum, require, atomic, ROOT, VERSION, INDEX


@dataclass
class Plan:
    root: Path
    key: str
    home: Path
    selected: frozenset
    application: dict = field(default_factory=dict)
    integration: str = ""
    binding: dict = field(default_factory=dict)
    archive: tuple = ()
    components: dict = field(default_factory=dict)
    packages: dict = field(default_factory=dict)
    extra: dict = field(default_factory=dict)
    caches: dict = field(default_factory=dict)
    cache_root: Path = None
    notes: list = field(default_factory=list)

    def summary(self):
        lines = list(self.notes)
        if self.application:
            lines.append(f"{len(self.application)} unchanged application files in {self.root}")
        if self.integration:
            lines.append(f"{self.integration} integration on the selected runner only")
        if self.archive:
            lines.append(f"Private packs.rpf · {self.archive[1]/1024**3:.2f} GiB")
        if self.packages:
            lines.append(f"{len(self.packages)} installed packages on this runner. Recovery history stays.")
        if self.extra:
            lines.extend(str(p) for p in self.extra)
        if self.caches:
            lines.append(f"{len(self.caches)} generated compression cache entries")
        if "settings" in self.selected:
            lines.append("Studio preferences, including recent items and layout")
        return lines


def record_link(home, path):
    path = safe(path)
    require(path.suffix.lower() == ".lnk")
    value = checksum(path)
    atomic(safe(home/"Shortcuts"/(value+".json")), {"link": str(path)})


def verify_archive(path, original, body, entry, stored):
    """Prove byte equality outside the single Forge-managed deflate slot."""
    require(path.stat().st_size == original.stat().st_size and not path.samefile(original)
            and release.regular(safe(path)), "Private archive identity changed.")
    with path.open("rb") as a, original.open("rb") as b:
        for length in (entry, path.stat().st_size - entry - stored):
            require(length >= 0)
            while length:
                chunk = a.read(min(4*1024**2, length))
                require(chunk and chunk == b.read(len(chunk)), "Private archive has other changes.")
                length -= len(chunk)
            if a.tell() == entry:
                payload = a.read(stored)
                b.seek(stored, 1)
                require(len(payload) == stored and hashlib.sha256(zlib.decompress(payload)).hexdigest() == body,
                        "Startup data was modified.")
    info = path.stat()
    return path, info.st_size, info.st_mtime_ns, info.st_ino


def check_integration(plan):
    from . import runners, game_environment, managed_player, stock_player, runner_adapters, startup
    base = runners.directory(plan.key)
    profile = safe(base/"runner.json")
    config = safe(base/"multi-host.json")
    if not profile.exists() or plan.key == runners.REFERENCE:
        plan.notes.append("No managed integration selected. Reference profiles stay protected.")
        return
    record = json.loads(profile.read_bytes())
    plan.binding = {p: checksum(p) for p in (profile, config) if p.exists()}
    if record.get("nativeMod"):
        plan.integration = "Native mods"
        return
    if not (record.get("managedSourceSha256") and record.get("originalVfs")):
        plan.notes.append("Independent or legacy player retained. Use Runner setup to restore an approved backup.")
        return
    target = managed_player.check_binding(base, record)
    folder = safe(managed_player.folder_for(plan.key))
    require(Path(record["executable"]).parent == folder and
            not Path(record["originalRunner"]).is_relative_to(folder))
    runtime = safe(runner_adapters.component_root(folder, target))
    require(runtime.is_relative_to(folder))
    for name, value in stock_player._components(bool(record.get("layeredVfs"))).items():
        item = safe(runtime/name)
        if item.exists() and checksum(item) == value:
            plan.components[item] = value
    plan.integration = "Private player"
    if not config.exists():
        return
    cfg = json.loads(config.read_bytes())
    if not cfg.get("sharedGameSource") or not cfg.get("privateArchive"):
        plan.notes.append("Unconfirmed archive retained.")
        return
    source = safe(Path(cfg["sharedGameSource"]))
    overlay = cfg.get("archiveOverlay") == "startup-v1"
    path = safe(Path(cfg["privateArchive"]))
    require(path == game_environment.destination_for(plan.home, plan.key, source, overlay=overlay)/"packs.rpf")
    require(not runners.archive_in_use(path, plan.key), "Another runner uses the archive.")
    if path.exists():
        runners.isolated_archive(path, source/"packs.rpf")
        plan.archive = verify_archive(path, source/"packs.rpf", cfg["lastBody"], startup.ENTRY, startup.STORED)


def application_files(root):
    require(not (root/".git").exists(), "Development checkouts are protected.")
    owned = app_update.owned(root, VERSION, ("release", "candidate"))
    result = {}
    for name, value in owned.items():
        try:
            if checksum(root/name) == value:
                result[name] = value
        except (OSError, ValueError):
            continue
    return result, len(owned)-len(result)


def extras(plan):
    if "shortcuts" in plan.selected:
        for receipt in safe(plan.home/"Shortcuts").glob("*.json"):
            try:
                require(re.fullmatch("[0-9a-f]{64}", receipt.stem))
                path = Path(json.loads(safe(receipt).read_bytes())["link"])
                require(path.suffix.lower() == ".lnk" and checksum(path) == receipt.stem)
                plan.extra[path] = receipt.stem
                plan.extra[receipt] = checksum(receipt)
            except (OSError, ValueError, TypeError, KeyError):
                continue
    if "dependencies" in plan.selected:
        from . import player
        from compiler import workspace_paths
        # Only known downloads. No interpreter, live environment, or manually supplied archive.
        for layered in (True, False):
            _, name, _, pin, _, _ = player._bundle(layered)
            path = safe(player.cache_base(layered=layered)/name)
            local = player.OFFLINE/name
            if path.exists() and local.is_file() and checksum(local) == pin == checksum(path):
                plan.extra[path] = pin
        wheels = safe(workspace_paths.cache_root(plan.home)/"Studio/wheels")
        for path in wheels.glob("*.whl"):
            local = plan.root/"Offline"/path.name
            if local.is_file() and checksum(local) == checksum(path):
                plan.extra[path] = checksum(path)
        # Obsolete signed versions superseded by this application.
        for receipt in safe(plan.home/"Downloads").glob("*.json"):
            try:
                data = safe(receipt).read_bytes()
                signature = safe(receipt.with_suffix(".sig")).read_bytes()
                release.authenticate(data, signature)
                doc = json.loads(data)
                name = doc["runtime"]
                require(release.version("v"+name) < release.version("v"+player.FORGE_VERSION))
                pin = doc["runtimeSha256"]
                require(re.fullmatch("[0-9a-f]{64}", pin))
                path = player.cache_base(layered=True).parent/pin/("Vise-Forge-"+name+"-windows-x64.zip")
                if checksum(path) == pin:
                    plan.extra[path] = pin
            except (KeyError, OSError, ValueError, TypeError):
                continue


def preview(home, key, selected, root=ROOT, *, cache_reader=None):
    plan = Plan(root, key, home, frozenset(selected))
    if "application" in selected:
        try:
            plan.application, kept = application_files(root)
            if kept:
                plan.notes.append(f"{kept} missing, linked or altered files excluded.")
        except (OSError, ValueError, KeyError, TypeError):
            plan.notes.append("No trusted application inventory. Source and legacy installations stay intact.")
    if "integration" in selected:
        check_integration(plan)
    if "packages" in selected:
        from . import runners, library, package_status
        base = runners.directory(key)
        plan.packages = {r["modelId"]: package_status.revision(r) for r in library.discover(base)}
    if "caches" in selected:
        require(cache_reader is not None, "Use Storage to inspect the workspace.")
        plan.cache_root, _, plan.caches = cache_reader(home)
    extras(plan)
    return plan


def remove_integration(plan):
    from . import runners, library, game_environment, mod_service
    base = runners.directory(plan.key)
    require(all(checksum(p) == h for p, h in plan.binding.items()), "Review this profile again.")
    if plan.integration == "Native mods":
        mod_service.remove(plan.key)  # Existing locked journal and verified ownership checks.
        return
    with library.locked():
        game_environment.ensure_idle(plan.key)
        fresh = Plan(plan.root, plan.key, plan.home, plan.selected)
        check_integration(fresh)
        require(fresh.binding == plan.binding and fresh.components == plan.components
                and fresh.archive == plan.archive, "The runner changed. Review it again.")
        profile = base/"runner.json"
        config = base/"multi-host.json"
        record = json.loads(profile.read_bytes())
        backup = safe(base/("removed-"+secrets.token_hex(8)))
        backup.mkdir()
        # Save metadata before unbinding. No irreversible removal before the new profile is durable.
        release.write(backup/profile.name, profile.read_bytes())
        if config.exists():
            config.rename(backup/config.name)
        try:
            new = dict(version=1, executable=record["originalRunner"])
            if "label" in record:
                new["label"] = record["label"]
            atomic(profile, new)
        except BaseException:
            if (backup/config.name).is_file() and not config.exists():
                (backup/config.name).rename(config)
            raise
        for path, digest in plan.components.items():
            if checksum(path) == digest:
                path.unlink()
        if plan.archive:
            path = plan.archive[0]
            info = safe(path).stat()
            if (path, info.st_size, info.st_mtime_ns, info.st_ino) == plan.archive and info.st_nlink == 1:
                path.unlink()


def execute(plan, notify, *, clear_cache=None):
    with app_update.exclusive():
        require(not plan.caches or clear_cache is not None, "Reopen the workspace preview.")
        if plan.integration:
            notify("Removing the selected integration", 15)
            remove_integration(plan)
        if plan.packages:
            from . import runners, library, package_status
            base = runners.directory(plan.key)
            notify("Removing reviewed packages", 35)
            for name, revision in plan.packages.items():
                rows = {r["modelId"]: package_status.revision(r) for r in library.discover(base)}
                require(rows.get(name) == revision, "The library changed. Review it again.")
                library.publish(name, base=base, reviewed={name: revision})
            if not plan.integration and (base/"multi-host.json").is_file():
                from . import reference_host
                reference_host.prepare_startup(plan.key, verify=True)
        if plan.caches:
            clear_cache(plan.home, plan.cache_root, plan.caches)
        for path, value in plan.extra.items():
            if checksum(path) == value:
                path.unlink()
        if plan.application:
            notify("Removing signed application files", 85)
            current, _ = application_files(plan.root)
            require(current == plan.application, "Application files changed. Review again.")
            app_update.discard(plan.root, current)
        notify("Maintenance complete", 100)
