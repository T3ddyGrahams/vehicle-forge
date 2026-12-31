"""Title 1.0.2.1 only. Reference order is high, medium, base, info and handling."""
import hashlib
from pathlib import Path

TIERS=("_hi","_mid","")
RETAINED_PROFILES=frozenset(("deviant",))
FIXED_PROFILES=frozenset(("schafter3","italirsx"))
# Source, stock class and occupant layout from the pinned 1.0.2.1 definitions.
LAYOUTS={"super_low":("tempesta",7,0x8b20ea40), "schafter3":("schafter3",6,0x5633cf1b)}
LAYOUT_OPTIONS={"phoenix":("super_low","schafter3"), "deviant":(),
                "schafter3":("schafter3",), "italirsx":("super_low",)}
PINS={
    "schafter3": ("246e61ec93deadbb26c9bde1129be16c92d2083f85ad3f3999a74aee67141a5a",
                 "e7f90cb17cf9e6f5412463f32886cd0775e84a9545d85d822f6260b443c1eb42",
                 "c6641c7bb5eab2fe4862b582320b32125b51ce5534915fa5d5ca51a7f98196c4",
                 "ac939c67b5a5b5db5ca5e053ee05a41a276dbc8da2ce15c4904edfedf5d1d4c9",
                 "66befbc8db9b81ebe26ab6fddbca1b4d02c5fa8a83aa33cd3c4c6df086b1970e"),
    "italirsx": ("3e5f05fe2a3e32a1c15709eab6ee5d3a316274e9c0faf12c7698b888efc055a3",
                 "e7bab5f808e5d11de69bc9c6d1a9dc38bea12a6098edf2aa5685729189f008f2",
                 "fd3b7022cd95cf826f87ae56000eb61b624062909d7726f995ac0acc7a5743d4",
                 "1e23ad5763ff9b2d2b82b05b49bf428117eba7c194905b6e7f55542bf499b89a",
                 "4eae3f94d281bf9b751f73891b6f5bc3ea8d41160650c6801b7d257a76b49eaf"),
    "phoenix": ("0fd9d27f85b227e739068ddb46714ad31b8b5e4b3121bbef2d0fd8c78bfe43ee",
                "926df76ca010d550c5a263c6b50d7a5a1517687b6a4bf3b8c005ef4be59ceef2",
                "3916a4c9ad1d2895df6ddf2d15dc09703413092404a65a82739e13886763a2ee",
                "1970d79241e6d528776d5c84b0a95a4d0c08be5c46143f958a2a3a46fd783718",
                "b557fd1a32d332aa91acda45444fd41a4e16cbb54eba9a70c1bfd16eebdd0daa"),
    "deviant": ("c9635f86d4c7bbb1d6fba7d49b575c79858e444ed17cc53fa1a80197059bd6ba",
                "b2e4844b54d2c3984600e0d5cf881cc6bdf22804527b6a672c178f740fa20356",
                "bd4868427c80f8a15b7384991a2e9b5bf32aba5b650d5fc48f091a79f4050340",
                "61ea4a3e03ca168e5db2667a662de6eb4322f0066f8abcbff9a9b7ed6cc8562b",
                "dd722e27452b19f4a89fde2f213c242e44a44099bedae9d89134e0fac95ad5e3"),
}

def source_id(donor):
    """Allow structural probes only for identities with a pinned component catalogue."""
    if isinstance(donor,str) and donor in PINS:
        return donor
    from donor_sources import lookup
    if not lookup(donor).catalogue:
        raise ValueError(f"No native component catalogue for {donor!r}")
    return donor


def supported(donor):
    from donor_support import eligible
    return isinstance(donor,str) and (donor in PINS or donor in eligible())


def require(donor):
    if not supported(donor):
        raise ValueError(f"Unsupported native donor {donor!r}")
    return donor


def source_pins(donor):
    if require(donor) in PINS:
        return PINS[donor][:4]
    from donor_sources import lookup
    return lookup(donor).pins


def requested_wheels(cfg):
    if cfg.get("wheel_source","imported") == "native":
        return "native"
    return "mixed" if cfg.get("retain_native_tyres") else "imported"


def fingerprint(donor):
    return hashlib.sha256("".join(source_pins(donor)).encode("ascii")).hexdigest()


def occupant_profile(donor, layout):
    if layout is None:
        return None
    if layout not in LAYOUT_OPTIONS.get(require(donor),()):
        raise ValueError(f"Unsupported occupant layout for {donor}. Select Template layout.")
    return LAYOUTS[layout]

def package_profile(row):
    donor=require(row.get("donor"))
    cat=row.get("componentCatalog")
    if (row.get("build")!="1.0.2.1" or type(row.get("version")) is not int or row["version"]!=1
            or not isinstance(cat,dict) or cat.get("binding")!="startup"
            or cat.get("profile")!=donor or type(cat.get("variants")) is not int or cat["variants"]!=1):
        raise ValueError("Wrong native build, version or component profile for "+donor)
    retain=row.get("retainDonorWindows",False)
    if type(retain) is not bool:
        raise ValueError("Invalid window mode")
    occupant_profile(donor,row.get("occupantLayout"))
    if donor not in PINS:
        if (row.get("donorFingerprint")!=fingerprint(donor)
                or row.get("privateHandlingInfo") is not True or row.get("handlingRevision")!=2
                or row.get("deformationRevision")!=1 or row.get("meshletJointRevision")!=1
                or retain or (row.get("panelSections") and "nativeArticulation" not in row)):
            raise ValueError("This donor requires verified references, private handling and current geometry")
        from donor_support import evidence
        if "importedWheelAssembly" in row and evidence(donor)["mounts"]!=4:
            raise ValueError("Additional axles and paired tyres require all native wheels")
    if donor in FIXED_PROFILES:
        if (row.get("omitVisuals") or "importedWheelAssembly" in row or "paintRGB" in row
                or any(r.get("nativePart") is not None for r in row.get("materials",[]))):
            raise ValueError("Fixed-body profiles require native wheels and donor-compatible materials")
        if (retain or (row.get("panelSections") and "nativeArticulation" not in row)
                or row.get("privateHandlingInfo") is not True or row.get("handlingRevision")!=2):
            raise ValueError("Additional startup profiles require current private handling without retained glass")
    if donor in RETAINED_PROFILES:
        if not retain or row.get("privateHandlingInfo") is not True or row.get("handlingRevision")!=2:
            raise ValueError("Deviant requires retained windows and current private handling")
        if any(row.get(k) for k in ("handlingOverrides","omitVisuals","occupantLayout","paintRGB")):
            raise ValueError("Unqualified Deviant fit overrides")
    if retain:
        groups=row.get("panelSections",{})
        if not isinstance(groups,dict) or len(groups)!=3 or any(
                not isinstance(g,dict) or set(g)!={"hood","trunk","door_left","door_right"} for g in groups.values()):
            raise ValueError("Retained windows require all four moving panels at every tier")
    return donor

def pinned_reference(donor,suffix,ref):
    if ref["source_sha256"]!=source_pins(donor)[TIERS.index(suffix)]:
        raise ValueError("Unexpected donor fragment "+donor+suffix)

def info_path(folder,donor):
    return folder/("vehicle-info.bin" if require(donor)=="phoenix" else donor+"-info.bin")

def check_inputs(donor,archive):
    from reference_data import reference
    from handling_info import clone
    from handling_catalog import original
    for suffix in TIERS:
        path,ref=reference(require(donor)+suffix+".zft")
        pinned_reference(donor,suffix,ref)
    info=info_path(path.parent,donor)
    if (not info.is_file() or info.is_symlink() or info.stat().st_size>1024**2
            or hashlib.sha256(info.read_bytes()).hexdigest()!=source_pins(donor)[3]):
        raise ValueError("Missing or incompatible "+info.name)
    clone(Path(archive),"vf_dependency_check",donor)
    data=Path(archive).with_name("data.rpf")
    if not data.is_file():
        raise ValueError("Missing data.rpf for private handling")
    original(data)
