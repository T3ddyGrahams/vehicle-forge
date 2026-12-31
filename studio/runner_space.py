# SPDX-License-Identifier: GPL-3.0-only
"""Read-only setup descriptions. The installer rechecks the exact target at commit."""
from pathlib import Path
import shutil

from storage_review import _measured as size
from vehicle_runtime import archive_stage, game_environment, mod_bundle, player


def is_mod(row):
    return bool(row and (row.get("native_mod") or row.get("native_bound") or row.get("native_offer")))


def method(row):
    if is_mod(row):
        return "Mods folder"
    if row.get("startup_archive_overlay"):
        return "Private archive in workspace"
    if row.get("original_vfs") or row.get("prepare_original") or row.get("private_player"):
        return "Separate player"
    return "Existing integration"


def available(folder):
    folder = Path(folder)
    if not folder.is_absolute():
        return None
    for p in (folder, *folder.parents):
        if p.is_dir():
            return shutil.disk_usage(p).free
    return None


def runtime_source(layered):
    if layered and not player.LAYERED_URL:
        return "Bundled · " + player.LAYERED_ASSET, "Studio verifies the bundled runtime."
    url, amount = (player.LAYERED_URL, player.LAYERED_SIZE) if layered else (player.URL, player.SIZE)
    return url, f"Studio verifies local files first. Missing runtime download · {size(amount)}."


def mod_space(row, *, details=False):
    if row.get("native_mod") and not row.get("native_repair") and not row.get("graphics_action"):
        return "Installed mod reused. No additional packs.rpf."
    budget = mod_bundle.space_budget([], None, links=False)
    amount = f"About {budget['runtime']/1024**2:,.1f} MiB + settings" if budget["runtime"] else "Verified mod files"
    required = budget["required"]
    if row.get("graphics_action"):
        from vehicle_runtime import graphics_runtime as sdk
        required += 2*sdk.RUNTIME_BYTES
        amount += " + Microsoft Direct3D"
    floor = size(required)
    text = f"{amount} · {floor} free for setup. No copy of packs.rpf."
    if row.get("graphics_download"):
        from vehicle_runtime.graphics_runtime import ARCHIVE_BYTES
        text += f" Microsoft download · {size(ARCHIVE_BYTES)}."
    if details:
        try:
            free = available(row["native_offer"]["mods"])
        except (OSError, KeyError, ValueError):
            free = None
        if free is not None:
            text += f" Available · {size(free)}."
        text += " Vehicle resources are calculated separately when staged."
    return text


def archive_plan(home, key, folder, row, *, bound=False):
    """Return additional bytes, target and audit message. Never create or verify the copy here."""
    if bound and not row.get("error"):
        return 0, None, "Existing private game archive reused."
    if not folder or not key or not Path(folder).is_absolute():
        return None, None, "Studio checks the private archive size when you select the original game folder."
    try:
        folder = Path(folder)
        source = folder / "packs.rpf"
        player.regular(source)
        if not source.is_file():
            raise ValueError("Missing game archive.")
        dest = game_environment.destination_for(home, key, folder, overlay=row.get("startup_archive_overlay", False))
        if (dest / source.name).exists():
            return None, dest, "Studio will check the existing private archive for reuse."
        amount = archive_stage.remaining(source, dest)
        if amount == 0:
            return 0, dest, "The complete staged archive will be verified for reuse."
        action = "Remaining archive copy" if amount < source.stat().st_size else "Private packs.rpf"
        return amount, dest, f"{action} · {size(amount)} on {dest.drive or dest.anchor}."
    except (OSError, ValueError, KeyError, TypeError):
        return None, None, "Studio checks the private archive and available space before copying."


def archive_space(home, key, folder, row, *, bound=False):
    return archive_plan(home, key, folder, row, bound=bound)[2]


def compact(amount):
    if amount is None:
        return "Checked during setup"
    return size(amount).replace(".00 ", " ")


def requirements(home, key, folder, row, *, mod):
    """Rows for the active method only. Keep the two separate-volume checks distinct."""
    if mod:
        needed = mod_bundle.space_budget([], None, links=False)["required"]
        if row.get("graphics_action"):
            from vehicle_runtime import graphics_runtime as sdk
            result = [("Mod and graphics", needed + 2*sdk.RUNTIME_BYTES, row["native_offer"]["mods"])]
            if row.get("graphics_download"):
                from vehicle_runtime.source_player import inputs
                result.append(("Microsoft download", sdk.ARCHIVE_BYTES, inputs()))
            return result
        return [("Required space", needed, row["native_offer"]["mods"])]
    result = []
    if not row.get("private_player"):
        result.append(("Workspace", row.get("runner_space"), home))
    extra, dest, _ = archive_plan(home, key, folder, row)
    result.append(("Game files", extra, dest))
    return result


def managed_space(home, key, folder, row, *, bound=False):
    parts = []
    if row.get("runner_space") and not row.get("private_player"):
        parts.append(f"Player files · {size(row['runner_payload'])}. "
                     f"Workspace required during setup · {size(row['runner_space'])}.")
    parts.append(archive_space(home, key, folder, row, bound=bound))
    return " ".join(parts)


def archive_prompt(title, destination, required, free, row):
    archive = title.parent / "packs.rpf"
    if required:
        try:
            resume = required < archive.stat().st_size
        except OSError:
            resume = False
        action = ("Resume the private packs.rpf copy." if resume else "Create a private copy of packs.rpf.")
    else:
        action = "Verify and reuse the private packs.rpf. No further archive data needs copying."
    details = ("Other game files are read from their original location." if row.get("startup_archive_overlay") else
               "Other game files use protected links during play." if row.get("original_vfs") else
               "Other game files are linked on the game volume.")
    return (f"{action}\n\nOriginal game · {title.parent}\nDestination · {destination}\n"
            f"Additional archive space · {size(required)}\nAvailable · {size(free)}\n\n"
            f"{details} Your original files and caches stay in place.")
