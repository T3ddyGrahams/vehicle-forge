"""Two-name publication for an approved private Vehicle Forge mod.

Only the entry point is visible to the native mod loader. Publish that file
last. A per-user journal records which two names belong to this transaction;
an installation's own manifest never grants ownership of another mod.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import uuid

from . import mod_bundle, mod_target, player
from .core import HOME, digest, load, save
from .package_storage import ordinary_path, scan


ENTRY = player.MOD_ENTRY
FOLDER = mod_bundle.OWNER
MARK = FOLDER + "/" + mod_bundle.RECEIPT
SLOTS = (ENTRY, FOLDER)


def _paths(root):
    key = hashlib.sha256(str(root).casefold().encode("utf-8")).hexdigest()
    folder = HOME / "RunnerModBindings"
    player.regular(folder)
    return folder / (key + ".json"), folder / (key + ".pending")


def _read(path):
    player.regular(path)
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > 2**21:
        raise ValueError("Invalid native mod registration")
    data = load(path)
    if not isinstance(data, dict):
        raise ValueError("Invalid mod registration")
    return data


def _check_state(state, root):
    if (state.get("schema") != 1 or state.get("mods") != str(root)
            or not re.fullmatch("[0-9a-f]{64}", str(state.get("digest")))
            or not re.fullmatch("[0-9a-f]{64}", str(state.get("entry")))):
        raise ValueError("The saved native mod ownership differs. Reopen runner setup.")


def _binding(root, ready):
    return dict(schema=1, mods=str(root), digest=digest(ready / MARK), entry=digest(ready / ENTRY))



_LANG = Path(FOLDER) / "runtime/plugins/locales"


def _locales(folder, *, only=False):
    """Translations can be supplied by the user. Never count them as ours."""
    data = {}
    root = folder / FOLDER if only else folder / _LANG
    try:
        ordinary_path(root)
    except FileNotFoundError:
        return data
    if not root.is_dir():
        raise ValueError(f"Expected a custom language directory at {root}")
    for path, rel, info in scan(root, root.relative_to(folder)):
        if not info:
            if rel != _LANG and rel not in _LANG.parents:
                raise ValueError(f"Unknown folder among custom languages: {rel.name}")
            continue
        if (rel.parent != _LANG or not re.fullmatch(r"[\w-]+\.json|README\.txt", rel.name)):
            raise ValueError(f"Unknown file among custom languages: {rel.name}")
        player.regular(path)
        data[rel.name] = digest(path)
    return data


def _keep_locales(root, pending):
    from .package_storage import copy_verified
    languages = _locales(root)
    if languages:
        (pending / _LANG).mkdir(parents=True, exist_ok=True)
        for name, checksum in languages.items():
            dest = pending / _LANG / name
            if dest.exists():
                raise ValueError("A custom language conflicts with this runtime release.")
            copy_verified(root / _LANG / name, dest)
            if digest(dest) != checksum:
                raise ValueError("A custom language changed during installation.")
    return languages


def _slots(binding):
    return (FOLDER,) if binding and binding.get("localesOnly") else SLOTS


def _owned(folder, binding):
    ordinary_path(folder, missing=True)
    if not folder.exists():
        return None
    for slot in SLOTS:
        ordinary_path(folder / slot, missing=True)
    file = folder / MARK
    if binding is None:
        if any((folder / slot).exists() for slot in SLOTS):
            raise ValueError("Unknown Vehicle Forge files already exist. Keep them or choose a separate profile.")
        return None
    if binding.get("localesOnly"):
        if (folder / ENTRY).exists():
            raise ValueError("A different mod uses the entry point.")
        _locales(folder, only=True)
        return None
    if (folder / ENTRY).exists():
        player.regular(folder / ENTRY)
        if not (folder / ENTRY).is_file():
            raise ValueError("An unexpected directory occupies the mod entry point.")
    if not (folder / FOLDER).exists():
        if (folder / ENTRY).exists() and digest(folder / ENTRY) != binding["entry"]:
            raise ValueError("Unknown native mod entry point. Leave it untouched.")
        return None
    player.regular(file)
    if not file.is_file() or digest(file) != binding["digest"]:
        raise ValueError("The local ownership manifest is missing or different. Keep this folder for recovery.")
    manifest = _read(file)
    if (not manifest or manifest.get("owner") != FOLDER or manifest.get("schema") != 1
            or manifest["files"].get(ENTRY) != binding["entry"]):
        raise ValueError("Unrecognized mod ownership")
    return manifest


def _generated(name, folder):
    if name in ("runtime/vise.log", "runtime/vise-vfs-paths.txt"):
        return True
    if name.startswith("runtime/mods/.vise_cache/"):
        from . import layered_startup, stock_vfs
        patch = folder / "runtime/mods" / layered_startup.PATCH
        ordinary_path(patch, missing=True)
        if patch.is_file() and patch.stat().st_size < 2**20:
            leaf = stock_vfs._cache_leaf(patch.read_bytes())
            file = folder / name
            player.regular(file)
            if name == "runtime/mods/.vise_cache/" + leaf and file.stat().st_size <= 2**20:
                from xml.etree import ElementTree
                raw = file.read_bytes()
                if b"<!" in raw.replace(b"<!--", b""):
                    return False
                try:
                    node = ElementTree.fromstring(raw)
                except ElementTree.ParseError:
                    return False
                return (node.tag == "CDataFileMgr__ContentChangeSetDef" and
                        node.findtext("id") == "core_vehicle_nonrpf")
    return False


def assess(root, *, full=True, observed=None):
    """Report integrity, missing files and exact ownership without changing anything."""
    current, journal = _paths(root)
    if _read(journal) is not None:
        raise ValueError("An interrupted update needs recovery. Select this runner again.")
    binding = _read(current)
    if binding is not None:
        _check_state(binding, root)
    return _assess(root, binding, full=full, observed=observed)


def _assess(root, binding, *, full, observed=None):
    manifest = _owned(root, binding)
    if not manifest:
        if observed is not None:
            observed.update(_proof(root))
        return None, [FOLDER], []
    missing, damaged = [], []
    expected = manifest["files"]
    stage = root / FOLDER
    allowed = {Path(key) for key in (*expected, MARK)}
    directories = {d for key in allowed for d in key.parents}
    directories.update(stage.relative_to(root) / name for name in (
        "runtime/mods", "runtime/mods/.vise_cache", "runtime/plugins", "runtime/plugins/locales"))
    found = set()
    locales = _locales(root)
    for path, rel, info in scan(stage, Path(FOLDER)):
        if not info:
            if rel not in directories:
                raise ValueError(f"Unmanaged folder inside Vehicle Forge: {rel.name}")
            continue
        if rel not in allowed:
            if rel.parent == _LANG and rel.name in locales:
                continue
            if not _generated(rel.relative_to(FOLDER).as_posix(), stage):
                raise ValueError(f"Unmanaged file inside Vehicle Forge: {rel.name}")
            player.regular(path)
            continue
        found.add(rel.as_posix())
    if (root / ENTRY).exists():
        found.add(ENTRY)
    hashes = mod_bundle.inventory(root, allow_missing_entry=True) if full else {}
    if observed is not None:
        observed.update(_proof(root, hashes if full else None))
    for name in expected:
        if name not in found:
            missing.append(name)
        elif "sizes" in manifest and (root / name).stat().st_size != manifest["sizes"].get(name):
            damaged.append(name)
        elif full:
            if hashes.get(name) != expected[name]:
                damaged.append(name)
        elif name in manifest["pairing"]["components"] and digest(root / name) != expected[name]:
            damaged.append(name)
    return manifest, missing, damaged


def _slot_check(folder, slot, binding):
    path = folder / slot
    ordinary_path(path)
    if binding and binding.get("localesOnly") and slot == FOLDER:
        _locales(folder, only=True)
        return
    file = path if slot == ENTRY else folder / MARK
    player.regular(file)
    if not binding or digest(file) != binding["entry" if slot == ENTRY else "digest"]:
        raise ValueError("A mod file changed during the transaction. Preserve it for recovery.")


def _move(src, dst, slot):
    old, new = src / slot, dst / slot
    ordinary_path(old)
    ordinary_path(new, missing=True)
    if new.exists():
        raise ValueError("Unexpected mod file at destination. Nothing was replaced.")
    old.rename(new)


def _fingerprint(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _proof(folder, inventory=None):
    """Bind both slots to their actual contents, even for an approved repair.

    A valid manifest alone cannot establish that the rest of the folder is
    unchanged. Translations are compared separately, after being carried over.
    """
    for slot in SLOTS:
        ordinary_path(folder / slot, missing=True)
    found = {}
    if (folder / FOLDER).exists():
        if not (folder / FOLDER).is_dir():
            raise ValueError("A different file occupies the mod data directory.")
        if inventory is None:
            inventory = mod_bundle.inventory(folder, allow_missing_entry=True)
        found[FOLDER] = _fingerprint({name: sha for name, sha in inventory.items()
                                      if name != ENTRY and Path(name).parent != _LANG})
    if (folder / ENTRY).exists():
        player.regular(folder / ENTRY)
        found[ENTRY] = inventory[ENTRY] if inventory is not None else digest(folder / ENTRY)
    return found


def _check_contents(folder, tx, phase, *, slots=None):
    """Never move a changed live folder into a disposable staging directory."""
    expected = tx.get(phase + "Proof")
    actual = _proof(folder)
    if not actual and slots is None:
        return
    selected = set(actual if slots is None else slots)
    if (not expected or any(k not in actual or expected.get(k) != actual[k] for k in selected)
            or (slots is None and actual != expected)
            or (FOLDER in selected and _fingerprint(_locales(folder)) != tx.get("languages"))):
        raise ValueError(f"Mod files changed during the operation. Preserve the files at {folder} before retrying.")


def _check_candidate(folder, tx):
    if ({path.name for path in folder.iterdir()} != set(tx["afterProof"])
            or _proof(folder) != tx["afterProof"]
            or _fingerprint(_locales(folder)) != tx["languages"]):
        raise ValueError("The prepared native mod files changed before activation.")


def _retire(work, tx):
    """Remove only checked files in a private, journalled transaction."""
    if (work.parent != Path(tx["mods"]) or work.name != ".vf-install-" + tx["id"]
            or not re.fullmatch(r"\.vf-install-[0-9a-f]{32}", work.name)):
        raise ValueError("Invalid installation transaction directory.")
    ordinary_path(work, missing=True)
    if not work.exists():
        return
    items = list(scan(work, Path(".")))
    for _, rel, info in items:
        if rel.parts and (rel.parts[0] not in ("next", "previous")
                          or (len(rel.parts) == 1 and info)):
            raise ValueError("Unexpected content in the private mod transaction.")
    uncertain = "afterProof" not in tx
    if tx["phase"] == "build" and not uncertain:
        # Nothing was published. A late edit can be retained as a separate
        # recovery copy without blocking the next attempt on the live pair.
        try:
            _check_candidate(work / "next", tx)
        except (OSError, ValueError):
            uncertain = True
    if tx["phase"] == "build" and uncertain and any(i for _, _, i in items):
        # A crash can happen before the builder returns an inventory. There
        # is no safe way to distinguish a partial output from later additions.
        import warnings
        kept = work.with_name(".vf-recovery-" + tx["id"])
        ordinary_path(kept, missing=True)
        if kept.exists():
            raise FileExistsError(kept)
        work.rename(kept)
        warnings.warn(f"Unverified interrupted staging files preserved in {kept}", RuntimeWarning)
        return
    for _, rel, _ in items:
        if len(rel.parts)>1 and rel.parts[1] not in SLOTS:
            raise ValueError("Unrecognized file in the mod transaction.")
    for name, phase in (("previous", "before"), ("next", "after")):
        folder = work / name
        if not folder.exists():
            continue
        if not (name == "next" and tx["phase"] == "build"):
            _check_contents(folder, tx, phase)
        if (folder / FOLDER).exists():
            state = tx.get(phase)
            if not state:
                raise ValueError("Unexpected content in an empty installation.")
            _assess(folder, state, full=False)
            if not _locales(folder).items() <= _locales(work.parent).items():
                raise ValueError("Preserve the previous custom languages before retrying.")
    # Do not recurse into paths which appeared after the initial inspection.
    # An unexpected new entry keeps the directory alive for manual recovery.
    for path, _, info in reversed(items):
        ordinary_path(path)
        if info:
            current = path.stat()
            if (current.st_size, current.st_mtime_ns) != info:
                raise ValueError(f"Staged file changed. Preserve {path} before retrying.")
            path.unlink()
        else:
            path.rmdir()


def relocated_manifest(previous, pair, *, full):
    """Match only the authenticated files of a single, no-longer-present host."""
    old, root = Path(previous["mods"]), Path(pair["mods"])
    # The host, package, runner generation and title must still be identical.
    if (dict(previous, path=pair["path"], mods=pair["mods"]) != pair
            or not mod_target.approved(previous) or not player.MOD_PIN
            or Path(previous["path"]).exists() or Path(previous["path"]).is_symlink()
            or (old != root and any((old / slot).exists() for slot in SLOTS))):
        raise ValueError("The previous installation still exists or its components differ.")
    current, pending = _paths(old)
    new, journal = _paths(root)
    if _read(pending) is not None or _read(journal) is not None:
        raise ValueError("Finish the interrupted mod operation before moving the runner.")
    binding = _read(current)
    if not binding or binding.get("localesOnly"):
        raise ValueError("No matching native installation record.")
    _check_state(binding, old)
    expected = dict(binding, mods=str(root))
    if new != current and _read(new) not in (None, expected):
        raise ValueError("Another profile owns the destination mod directory.")
    manifest, missing, damaged = _assess(root, expected, full=full)
    if (not manifest or manifest["pairing"] != previous or missing or damaged
            or manifest["version"] != player.FORGE_VERSION):
        raise ValueError("The moved mod is incomplete or differs from its original installation.")
    mod_bundle.validate_paths(root, manifest["files"])
    return manifest


def _finish_relocation(root, tx):
    """Reconcile the tiny manifest/receipt pair after either atomic write."""
    current, journal = _paths(root)
    state = _read(current)
    if state not in (tx["before"], tx["after"]):
        raise ValueError("The destination binding changed during relocation.")
    marker = root / MARK
    player.regular(marker)
    observed = digest(marker)
    if observed == tx["after"]["digest"]:
        _owned(root, tx["after"])
        if state != tx["after"]:
            save(current, tx["after"])
        # A move back to the original location should require a fresh
        # pairing, but not be mistaken for a second installation. Retire
        # only this exact orphaned receipt, never the consent or user files.
        if tx.get("origin"):
            origin = Path(tx["origin"])
            former, pending = _paths(origin)
            expected = dict(tx["after"], mods=str(origin), digest=tx["previousDigest"])
            if (former != current and _read(former) == expected and _read(pending) is None
                    and not any((origin / slot).exists() for slot in SLOTS)):
                former.unlink()
    elif state != tx["before"] or observed != tx["previousDigest"]:
        raise ValueError("Cannot verify the moved mod manifest.")
    journal.unlink()


def reconnect(previous, pair, *, cancelled):
    """Rebind an intact, separately approved move without rebuilding its streams."""
    if not mod_target.approved(pair):
        raise PermissionError("Confirm the new runner location first.")
    root = Path(pair["mods"])
    _idle(pair)
    old = relocated_manifest(previous, pair, full=True)
    updated = dict(old, pairing=pair)
    current, journal = _paths(root)
    marker = root / MARK
    # Match the exact representation written by core.save on every platform.
    after = _binding(root, root)
    prior = after["digest"]
    after["digest"] = hashlib.sha256(json.dumps(updated, indent=2).replace("\n", os.linesep).encode("utf-8")).hexdigest()
    tx = dict(mods=str(root), phase="relocate", id=uuid.uuid4().hex,
              before=_read(current), after=after, previousDigest=prior, origin=previous["mods"])
    if (cancelled() or mod_target.pairing(Path(pair["path"]), pair["runner"]) != pair
            or relocated_manifest(previous, pair, full=False) != old):
        raise InterruptedError("Cancelled or changed while reconnecting the native mod.")
    _idle(pair)
    save(journal, tx)
    try:
        save(marker, updated)
    finally:
        _finish_relocation(root, tx)
    return updated


def recover(root):
    """Restore the old pair or finish a committed update after interruption."""
    current, journal = _paths(root)
    tx = _read(journal)
    if tx is None:
        return False
    if tx.get("mods") != str(root) or not re.fullmatch(r"[a-f0-9]{32}", str(tx.get("id"))):
        raise ValueError("Invalid native mod journal")
    if tx.get("phase") not in {"build","swap","installed","done","relocate"}:
        raise ValueError("Unrecognized native mod transaction. Preserve it for recovery.")
    work = root / (".vf-install-" + tx["id"])
    ordinary_path(work, missing=True)
    previous, pending = work / "previous", work / "next"
    before, after = tx["before"], tx["after"]
    binding = _read(current)
    if binding not in (before, after):
        raise ValueError("Another native mod installation is in progress.")
    for state in (before, after):
        if state is not None:
            _check_state(state, root)
    if tx["phase"] == "relocate":
        _finish_relocation(root, tx)
        return True
    if tx["phase"] == "swap" and (binding != after or before == after):
        # Unpublish any new entry first. For each slot its presence in next
        # means we never published it, even if the old entry was missing.
        if after is not None:
            undo = [slot for slot in _slots(after)
                    if not (pending / slot).exists() and (root / slot).exists()]
            if undo:
                _check_contents(root, tx, "after", slots=undo)
            for slot in undo:
                _slot_check(root, slot, after)
                _move(root, pending, slot)
        for slot in reversed(SLOTS):
            if (previous / slot).exists():
                _move(previous, root, slot)
        _owned(root, before)
    elif tx["phase"] != "build":
        _owned(root, binding)
    _retire(work, tx)
    journal.unlink()
    return True


def _idle(pair):
    from .reference_host import idle
    idle({"process": Path(pair["path"]).name})


def _record_commit(path, value, on_commit):
    """Report the durable swap before journal cleanup can fail or remove the evidence."""
    recorded = False
    try:
        if value is None:
            path.unlink()
        else:
            save(path, value)
        recorded = True
    finally:
        # Atomic replacement can succeed before a later cleanup in save() raises.
        # The commit marker is distinct from its pre-swap value even for repairs.
        if on_commit is not None and (recorded or _read(path) == value):
            on_commit()


def publish(executable, target, pair, build, *, cancelled=lambda: False, confirmed_repair=False,
            on_commit=None):
    """Call under the normal library lock. A null build is explicit removal."""
    if pair != mod_target.pairing(executable, target) or not mod_target.approved(pair):
        raise PermissionError("Confirm this exact native mod pairing first.")
    root = Path(pair["mods"])
    _idle(pair)
    root.mkdir(exist_ok=True)
    ordinary_path(root)
    recover(root)
    before_proof = {}
    manifest, missing, damaged = assess(root, observed=before_proof)
    current, journal = _paths(root)
    before = _read(current)
    if damaged and (not confirmed_repair or not build):
        raise ValueError("Changed native mod files. Review the differences before repairing.")
    if build is None and (not before or before.get("localesOnly")):
        return None
    current.parent.mkdir(parents=True, exist_ok=True)
    ordinary_path(current.parent)
    ident = uuid.uuid4().hex
    tx = dict(mods=str(root), id=ident, phase="build", before=before, after=None, beforeProof=before_proof)
    work = root / (".vf-install-" + ident)
    previous, pending = work / "previous", work / "next"
    ordinary_path(work, missing=True)
    if work.exists():
        raise FileExistsError(work)
    work.mkdir()
    try:
        save(journal, tx)
    except BaseException:
        work.rmdir()  # empty only
        raise
    try:
        pending.mkdir()
        previous.mkdir()
        result, fresh = None, {}
        if build is not None:
            result = build(pending)
            if result != load(pending / MARK) or result["pairing"] != pair:
                raise ValueError("The candidate installation changed.")
            # Record the builder's exact claim now. Read back the candidate
            # after cancellation callbacks and runner checks, just before swap.
            fresh = dict(result["files"])
            fresh[MARK] = digest(pending / MARK)
            tx["after"] = _binding(root, pending)
        languages = _keep_locales(root, pending)
        if languages and result is None:
            # Keep their original relative paths and no active entry point.
            tx["after"] = dict(before, localesOnly=True)
        tx["languages"] = _fingerprint(languages)
        tx["afterProof"] = _proof(pending, fresh)
        save(journal, tx)
        if cancelled():
            raise InterruptedError("Cancelled before replacing native mod files.")
        if mod_target.pairing(executable, target) != pair or not mod_target.approved(pair):
            raise ValueError("The selected runner changed while preparing the mod.")
        _idle(pair)
        current_proof = {}
        if (_assess(root, before, full=True, observed=current_proof) != (manifest, missing, damaged)
                or current_proof != before_proof or _locales(root) != languages):
            raise ValueError("Existing native mod files changed during setup.")
        _check_candidate(pending, tx)
        tx["phase"] = "swap"
        save(journal, tx)
        for name in SLOTS:
            if (root / name).exists():
                _move(root, previous, name)
        if tx["after"] is not None:
            for name in reversed(_slots(tx["after"])):
                _move(pending, root, name)
            if _owned(root, tx["after"]) != result:
                raise ValueError("Mod installation manifest changed.")
        if tx["before"] == tx["after"]:
            # An identical binding cannot record the commit boundary.
            tx["phase"] = "installed"
            _record_commit(journal, tx, on_commit)
        else:
            _record_commit(current, tx["after"], on_commit)
        tx["phase"] = "done"
        save(journal, tx)
    finally:
        recover(root)
    return result
