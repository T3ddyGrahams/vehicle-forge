"""Identify the pinned catalogue's external body drawables.

An add-on owns its own body. Native rims, tyres, brakes, paint swatches
and tuning data are separate and have their own selection rules.
"""
import struct
from typing import NamedTuple

from late_vehicle_package import address, directory, hash32, system
from wheel_parts import COMPLETE, WHEEL_GROUPS

ATTACHMENT_POLICY = 3
_BODY = hash32("chassis")
_PROTECTED = frozenset(WHEEL_GROUPS) | {COMPLETE, _BODY}
_EXTRA = (2, 3)


def replaced_body(row):
    """Both the compiler report and the installed manifest carry these fields."""
    return any(key in row for key in ("meshletJointRevision", "nativeArticulation", "deformationRevision"))


class Attachments(NamedTuple):
    visuals: frozenset
    parts: frozenset


def keys(stock, table, row, field):
    capacity, count, ptr = struct.unpack_from("<IIQ", row, field)
    if count > capacity:
        raise ValueError("Invalid native body part count")
    if not count:
        return ()
    tag, start = address(ptr, table, capacity * 4)
    if tag != 0x4a:
        raise ValueError("Invalid native body part list")
    return struct.unpack_from(f"<{count}I", stock, start)


def identify(visuals, items, protected=()):
    """Only proven external geometry is eligible. Keep unknown and mixed sets."""
    blocked = _PROTECTED.union(protected)
    protected_groups = blocked - {_BODY}
    attachments = set()
    seen = set()
    for key, group, kind, resource in visuals:
        if key in seen:
            raise ValueError("Ambiguous native drawable")
        seen.add(key)
        if resource and kind in _EXTRA and group not in protected_groups:
            attachments.add(key)
    parts = set()
    seen.clear()
    for key, group, refs in items:
        if key in seen:
            raise ValueError("Ambiguous native part")
        seen.add(key)
        if group not in blocked and refs and attachments.issuperset(refs):
            parts.add(key)
    return Attachments(frozenset(attachments), frozenset(parts))


def catalogue(stock, plate_group):
    # Called only after checking the original catalogue's SHA-256.
    # The index keeps no reference to the original archive bytes.
    table = directory(stock)
    def ranges(kind, size):
        for tag, length, pointer in table:
            if tag != kind:
                continue
            start = system(pointer)
            if length % size or start < 0 or start + length > len(stock):
                raise ValueError("Truncated native attachment records")
            for offset in range(start, start + length, size):
                yield memoryview(stock)[offset:offset+size]

    def visuals():
        for row in ranges(0x77f2b89e, 48):
            key, group = struct.unpack_from("<II", row, 8)
            yield key, group, row[43], struct.unpack_from("<Q", row, 32)[0]

    def parts():
        for row in ranges(0x0caef606, 72):
            key, group = struct.unpack_from("<II", row, 8)
            yield key, group, keys(stock, table, row, 32)

    return identify(visuals(), parts(), (plate_group,))


def retain(keys, removed, primary, *, repeated=False):
    # A parts inventory may repeat the same bumper for different variants.
    # An individual assembly and the primary body are still unique.
    kept = [k for k in keys if k not in removed]
    if (kept.count(primary) != 1 or not removed.issubset(keys)
            or (not repeated and len(keys) - len(kept) != len(removed))):
        raise ValueError("Unexpected donor attachments")
    return kept


def without_drawables(weights, count, excluded, null):
    """Keep the original probabilities of unrelated entries in mixed groups."""
    if count * 8 > len(weights) or count < 0:
        raise ValueError("Truncated native attachment choices")
    for offset in range(0, count * 8, 8):
        if struct.unpack_from("<I", weights, offset)[0] in excluded:
            struct.pack_into("<I", weights, offset, null)


def _alternatives(stock, table, row, field):
    capacity, count, ptr = struct.unpack_from("<IIQ", row, field)
    if count > capacity:
        raise ValueError("Invalid nested preset count")
    if not count:
        return b""
    kind, start = address(ptr, table, capacity * 16)
    if kind != 0x5c:
        raise ValueError("Invalid nested preset choices")
    return stock[start:start+16*count]


class PresetLinks:
    """Redirect local trim edges, including the choices behind each weight.

    In the pinned title, a body can select a second preset for its hood,
    spoiler and other fittings. Cloning the weighted parts alone leaves
    these edges pointing to the donor, even after filtering its inventory.
    Other keys in the same list can be shared options and must not change.
    """
    def __init__(self, stock, table, local, add):
        if table[53][0] != 0x4a or table[70][0] != 0x5c:
            raise ValueError("Incompatible private preset pools")
        self.stock, self.table, self.local = stock, table, local
        self.add = add
        self.memo = {}

    def _store(self, row, offset, pool, payload, stride):
        key = pool, bytes(payload)
        if key not in self.memo:
            self.memo[key] = self.add(*key)
        size = len(payload)//stride
        struct.pack_into("<IIQ", row, offset, size, size, self.memo[key])

    def direct(self, row, offset=32):
        values = keys(self.stock, self.table, row, offset)
        if self.local.keys().isdisjoint(values):
            return False
        mapped = [self.local.get(k, k) for k in values]
        self._store(row, offset, 54, struct.pack(f"<{len(mapped)}I", *mapped), 4)
        return True

    def nested(self, groups, count):
        if not 0 <= count*64 <= len(groups):
            raise ValueError("Truncated trim groups")
        changed = False
        for offset in range(40, 64*count, 64):
            rows = bytearray(_alternatives(self.stock, self.table, groups, offset))
            copied = False
            for field in range(0, len(rows), 16):
                copied |= self.direct(rows, field)
            if copied:
                self._store(groups, offset, 71, rows, 16)
                changed = True
        return changed

    def verify(self, body, table):
        """Check both levels after the merged resource has been repacked."""
        for (pool, expected), pointer in self.memo.items():
            kind, start = address(pointer, table, len(expected))
            if kind != table[pool-1][0] or body[start:start+len(expected)] != expected:
                raise ValueError("Private preset choices changed during packing")
