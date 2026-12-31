"""Model-bound binary parameters shared by the Windows player and Qurt23's Studio preview.

The format is little-endian. The launcher checks complete file contents against the
current installed packages before passing a SHA-256 digest to the trusted player.
There are no file paths, executable names, shell commands or external sound banks.
"""
import ctypes
import struct
import sys
import zlib

from .design import check, draft
from .settings import installed_recipe
from .synth import Params, native_params

MAGIC = b"VFES01\r\n"
HEADER = struct.Struct("<8sII")
IDENTITY = struct.Struct("<Q48s")
CONTROLS = struct.Struct("<15d")
CRC = struct.Struct("<I")
PARAMETERS = 151 * 8
RECORD = IDENTITY.size + CONTROLS.size + PARAMETERS + CRC.size


def encode(rows):
    if sys.byteorder != "little" or ctypes.sizeof(Params) != PARAMETERS:
        raise ValueError("This version of the engine synthesizer uses a different parameter format.")
    records = {}
    for row in rows:
        requested = installed_recipe(row)
        if requested is None:
            continue
        model, key = row["modelId"], int(row["modelHash"], 16)
        if key in records or not key or len(records) >= 256:
            raise ValueError("Duplicate or invalid synthesized engine owner.")
        sound = draft(model, requested)
        check(sound)
        engine, start = sound["engine"], sound["start"]
        transmission, limiter = sound["transmission"], sound["limiter"]
        data = IDENTITY.pack(key, model.encode("ascii"))
        data += CONTROLS.pack(
            engine["idle_rpm"], sound["rpm_map"][1][0], sound["rpm_map"][2][0],
            start["crank_rpm"], start["flare_rpm"], start["flare_s"], start["catch_s"],
            transmission["shift_ms"], transmission["cut"], transmission["downshift_blip"],
            transmission["blip_ms"], limiter["hz"], limiter["depth"], limiter["drop_rpm"],
            engine["torque_nm"],
        )
        data += bytes(native_params(engine, sound["physics"]))
        records[key] = data + CRC.pack(zlib.crc32(data))
    if not records:
        return None
    return HEADER.pack(MAGIC, len(records), RECORD) + b"".join(records[k] for k in sorted(records))
