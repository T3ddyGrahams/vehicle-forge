"""Progressive, local-only donor inventory. The cache is never a trust store."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import tempfile
import zlib

import component_catalog
import donor_capabilities as facts
import donor_sources
import donor_support
import drive_profiles
import engine_audio
import game_resources
from local_game_resources import LocalGameResources, file_stamp
import reference_data
import title_data
from vehicle_runtime.package_storage import ordinary_path, require_space
import workspace_paths


SCHEMA = 4
LIMIT = 2*1024*1024
STAGES = {"compiler":"Compiler validated", "gameplay":"Native gameplay validated",
          "structure":"Structurally compatible", "experimental":"Experimental",
          "discovered":"Discovered", "metadata":"Metadata analyzed"}


class Cancelled(Exception):
    """Keep already measured models on disk, but never recommend from a partial set."""


def root():
    return (workspace_paths.root(game_resources.home())/"References"/
            ("DonorIndex-"+donor_sources.VERSION))


def token(item):
    raw = json.dumps(item,sort_keys=True,allow_nan=False,separators=(",",":")).encode()
    return hashlib.sha256(raw).hexdigest()


def encode(stamp, data):
    raw = json.dumps(dict(stamp=stamp, data=data),allow_nan=False,
                     separators=(",",":")).encode("utf-8")
    if len(raw) > LIMIT:
        raise ValueError("Donor measurement exceeds the local index record limit")
    return hashlib.sha256(raw).digest()+zlib.compress(raw, 3)


def decode(payload):
    decoder = zlib.decompressobj()
    raw = decoder.decompress(payload[32:],LIMIT+1)
    if (len(raw)>LIMIT or not decoder.eof or decoder.unused_data or
            hashlib.sha256(raw).digest()!=payload[:32]):
        raise ValueError("Invalid cached measurement")
    record = json.loads(raw)
    if (not isinstance(record,dict) or not isinstance(record.get("data"),dict)
            or not isinstance(record.get("stamp"),dict)):
        raise ValueError("Unrecognised cached measurement")
    return record


def check_file(path):
    if path.is_symlink() or path.is_junction():
        raise ValueError("Linked donor index entry. Choose an ordinary workspace folder.")
    if path.exists() and (not path.is_file() or path.stat().st_nlink!=1):
        raise ValueError("Expected a private donor index record.")


class Measurements:
    """Atomic per-model records. Archive changes invalidate only dependent sections."""

    def __init__(self, base):
        game_resources.check_output(base)
        base.mkdir(parents=True,exist_ok=True)
        ordinary_path(base)
        self.base = base
        self.counts = Counter()

    def resolve(self, key, revisions, jobs):
        donor_sources.lookup(key)
        path = self.base/(key+".vfi")
        check_file(path)
        existing = {}
        if path.is_file() and path.stat().st_size<=LIMIT:
            try:
                existing = decode(path.read_bytes())
            except (ValueError,zlib.error,RecursionError):
                self.counts["corrupt"] += 1
        data = {}
        dirty = False
        for scope,revision in revisions.items():
            value = existing.get("data",{}).get(scope)
            if revision != existing.get("stamp",{}).get(scope) or not isinstance(value,dict):
                value = jobs[scope]()
                dirty = True
                self.counts[scope] += 1
            data[scope] = value
        if not dirty:
            self.counts["reused"] += 1
            return data
        packed = encode(revisions,data)
        require_space(self.base,len(packed),"donor index")
        ordinary_path(self.base)
        with tempfile.NamedTemporaryFile(dir=self.base,prefix=".measure-",delete=False) as temp:
            scratch = Path(temp.name)
        try:
            scratch.write_bytes(packed)
            check_file(path)
            scratch.replace(path)
        finally:
            scratch.unlink(missing_ok=True)
        return data


def qualification(key):
    """Ignore UI state and cached claims. A fresh compile still verifies every dependency."""
    item = donor_support.evidence(key)
    return dict(status=STAGES.get(item["stage"],"Unsupported"), stage=item["stage"],
                reason=item.get("reason",""), proof=item.get("proof",{}), missingTemplates=item.get("missingTemplates",{}),
                modes=sorted(donor_support.wheel_modes(key)),
                restrictions=item.get("limitations",{}))


def discovery(key, model, labels):
    row = facts.identify(key,model,labels)
    row.update(status="Discovered",stage="discovered",reason="",modes=[])
    return row


def available(row):
    return (row.get("stage") in ("compiler","gameplay") and not row.get("reason")
            and donor_support.automatic(row["id"]))


def optional_audio(archive):
    try:
        return engine_audio.catalogue(archive),None
    except (ValueError,OSError) as exc:
        return {},str(exc)


class Inventory:
    """Open one authorized configuration inside the background worker, per scan."""

    def __init__(self):
        env = reference_data.environment(game_resources.home(),compile_only=True)
        self.reader = LocalGameResources(env["title"])
        self.originals = self.reader.snapshot()
        self.archive = self.reader.archive("packs.rpf")
        self.levels = self.reader.archive("levels.rpf")
        self.fallback = Path(env["catalog"])
        self.base = root()
        self.fallback_stamp = file_stamp(self.fallback)
        self.stock = title_data.read_catalogue(self.archive)
        self.definitions = title_data.definitions(self.stock)
        donor_sources.verify_inventory(self.definitions)
        self.warnings = {}
        self.labels = None
        try:
            self.labels = facts.literal_labels(self.reader.archive("data.rpf"))
        except (OSError,*facts.DATA_ERRORS):
            self.warnings["labels"] = "English display labels unavailable. Showing native IDs."
        self.names = {k:discovery(k,v,self.labels) for k,v in sorted(self.definitions.items())}
        self.cache = None
        self.catalogs = {}
        self.binding = token((self.originals, self.fallback_stamp, str(self.base)))

    def check(self):
        if (self.originals != self.reader.snapshot() or self.base != root()
                or self.fallback_stamp != file_stamp(self.fallback)):
            raise ValueError("Original files or workspace changed during discovery. Refresh the donor list.")
        active = reference_data.environment(game_resources.home(),compile_only=True)
        if Path(active["archive"]) != self.archive or Path(active["catalog"]) != self.fallback:
            raise ValueError("Local resources changed. Refresh the donor list.")

    def prepare(self):
        if self.cache is not None:
            return
        self.families = facts.lamp_groups(self.stock)
        self.drives,self.drive_errors = drive_profiles.catalogue(self.archive)
        self.voices,warning = optional_audio(self.archive)
        if warning:
            self.warnings["audio"] = warning
        self.cache = Measurements(self.base)

    def stamps(self,key):
        record = donor_sources.lookup(key)
        level = self.originals["levels.rpf"]
        return {"geometry": token((SCHEMA,level,record.fragments[-1].digest)),
                "components": token((SCHEMA,level,self.originals["packs.rpf"],record.info.digest,
                                     record.catalogue,self.fallback_stamp if
                                     component_catalog.PROFILES.get(key) and
                                     component_catalog.PROFILES[key].source is None else None))}

    def one(self,key):
        self.prepare()
        row = dict(self.names[key])
        source = donor_sources.lookup(key)
        def geometry():
            data = source.fragments[-1].decode(self.levels,fragment=True)
            return facts.geometry(data)
        def components():
            return facts.component_data(key,self.archive,self.fallback,self.catalogs)
        try:
            data = self.cache.resolve(key,self.stamps(key),dict(geometry=geometry,components=components))
            facts.assemble(row,data["geometry"],data["components"],
                           self.families.get(component_catalog.identity(key),[]),
                           self.drives.get(key),self.voices.get(key))
        except facts.DATA_ERRORS as exc:
            row.update(qualification(key))
            row.update(status="Missing required resources",stage="missing",
                       reason=str(exc) or "Invalid original resource",modes=[])
            return row
        row.update(qualification(key))
        if key in self.drive_errors:
            row["driveError"] = self.drive_errors[key]
        if available(row):
            required = {"damage","collision","joints","wheels","drive","panels","windows"}
            absent = sorted(required-row.keys())
            if not row["components"].get("layout"):
                absent.append("catalogue")
            if absent:
                row.update(status="Missing required resources",stage="missing",modes=[],
                           reason="Could not confirm "+", ".join(absent)+". Check original resources.")
        return row

    def scan(self, progress=lambda count,total,row:None, cancelled=lambda:False, priority=()):
        """Resolve prepared or previously selected candidates first, then every other ID."""
        keys = list(dict.fromkeys([k for k in priority if k in self.names]+list(self.names)))
        results = {}
        for n,key in enumerate(keys,1):
            if cancelled():
                raise Cancelled("Donor indexing cancelled. Measured entries remain available.")
            row = results[key] = self.one(key)
            progress(n,len(keys),row)
        self.check()
        return dict(sorted(results.items()))
