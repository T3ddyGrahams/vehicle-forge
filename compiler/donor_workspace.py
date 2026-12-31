"""One private, immutable set of title-specific reference assets per selected donor."""
import hashlib
from pathlib import Path
import tempfile

import donor_sources
import game_resources
from local_game_resources import LocalGameResources
from vehicle_runtime.package_storage import ordinary_path, require_space
import workspace_paths


def files(donor):
    src = donor_sources.lookup(donor)
    return {**{donor+t+".zft": entry for t, entry in zip(donor_sources.TIERS, src.fragments)},
            donor+"-info.bin": src.info}


def folder(donor):
    src = donor_sources.lookup(donor)
    token = hashlib.sha256("".join(src.pins).encode("ascii")).hexdigest()[:16]
    base = workspace_paths.root(game_resources.home())/"References"/("Donors-"+donor_sources.VERSION)
    return base/(donor+"-"+token)


def checked(path, member):
    ordinary_path(path)
    if (not path.is_file() or path.stat().st_nlink>1
            or path.stat().st_size>sum(n for _,n,_ in member.members)+16):
        raise ValueError(f"Invalid managed reference {path.name}")
    with path.open("rb") as file:
        if hashlib.file_digest(file,"sha256").hexdigest()!=member.digest:
            raise ValueError(f"Modified reference {path.name}. Restore the matching local reference set.")
    return path


def ensure(donor):
    from donor_profiles import require
    from reference_data import donor_records, environment
    require(donor)
    env = environment(game_resources.home(),compile_only=True)
    reader = LocalGameResources(env["title"])
    before = reader.snapshot()
    dest = folder(donor)
    game_resources.check_output(dest)
    items = files(donor)
    if not dest.exists():
        dest.parent.mkdir(parents=True,exist_ok=True)
        ordinary_path(dest.parent)
        required = sum(size for item in items.values() for _,size,_ in item.members)
        require_space(dest.parent,required+1024**2,"donor references")
        with tempfile.TemporaryDirectory(prefix=".prepare-",dir=dest.parent) as temp:
            stage = Path(temp)/"bundle"
            stage.mkdir()
            for filename, member in items.items():
                fragment = filename.endswith(".zft")
                archive = reader.archive("levels.rpf" if fragment else "packs.rpf")
                data = member.decode(archive,fragment=fragment)
                with (stage/filename).open("xb") as handle:
                    handle.write(data)
            donor_records(stage, donor)
            if before!=reader.snapshot() or dest!=folder(donor):
                raise ValueError("Selected vehicle source or workspace changed during preparation")
            try:
                stage.rename(dest)
            except OSError:
                # A concurrent reader may have prepared exactly the same bundle.
                if not dest.is_dir():
                    raise
    for filename, member in items.items():
        checked(dest/filename,member)
    return dest


def reference(name):
    """Read only fixed filenames. Never load a skeleton from a user-writable JSON cache."""
    from donor_profiles import require, PINS
    from reference_data import extract
    if isinstance(name,str) and name.endswith(".zft"):
        for suffix in donor_sources.TIERS:
            tail=suffix+".zft"
            if not name.endswith(tail):
                continue
            donor=name[:-len(tail)]
            if donor in PINS or donor not in donor_sources.identities():
                continue
            require(donor)
            path=checked(folder(donor)/name,files(donor)[name])
            ref=extract(path)
            if ref["source_sha256"]!=files(donor)[name].digest:
                raise ValueError("Native reference changed during read")
            return path, ref
    raise ValueError(f"Missing local reference {name}. Select its donor in Studio or scan and prepare again.")
