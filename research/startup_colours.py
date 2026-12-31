"""Intern only complete, immutable preset colour vectors in the verified startup schema.

The two preset pools are the only consumers of these four-byte vectors. Imported
presets already share the original arrays. Never coalesce model records, handling,
lamp data, live material state or editable source layers.
"""
import struct

from late_vehicle_package import address, directory, system


_PRESET = 0xfc1c7000
_COLOUR = 0x15
_STRIDE = 240
_FIELD = 128
_VECTOR = struct.Struct("<IIQ")


def _vectors(rows, sizes):
    if len(rows) % _STRIDE:
        raise ValueError("Incomplete preset for startup colour table")
    for pos in range(_FIELD, len(rows), _STRIDE):
        cap, n, ref = _VECTOR.unpack_from(rows, pos)
        if not (cap or n or ref):
            continue
        slot, offset = ref & 0xfffff, ref >> 20
        if not n or cap != n or slot not in sizes or offset % 4 or offset + 4*n > sizes[slot]:
            raise ValueError("Invalid startup preset colour vector")
        yield pos, slot, offset, n * 4


def compact(table, data, additions):
    """Return original-pool replacements and relocate inherited preset references."""
    slots = [i for i, (k, _, _) in enumerate(table, 1) if k == _COLOUR]
    owners = [i for i, (k, _, _) in enumerate(table, 1) if k == _PRESET]
    if slots != [15, 16] or owners != [56, 57] or any(additions.get(i) for i in slots):
        raise ValueError("Unsupported startup preset schema")
    source = {i: data(i) for i in slots}
    sizes = {i: len(buf) for i, buf in source.items()}
    revised = {i: bytearray(data(i)) for i in owners}
    revised.update((i, bytearray()) for i in slots)
    # Complete, disjoint coverage in the authenticated original is required.
    extents = {i: [] for i in slots}
    for owner in owners:
        for _, slot, offset, size in _vectors(revised[owner], sizes):
            extents[slot].append((offset, size))
    links = {}
    for slot in slots:
        total = 0
        by_value = {}
        for offset, size in sorted(extents[slot]):
            if total != offset:
                raise ValueError("Overlapping or missing stock colour vectors")
            total += size
            value = bytes(source[slot][offset:total])
            if value not in by_value:
                by_value[value] = len(revised[slot])
                revised[slot].extend(value)
            links[slot, offset, size] = by_value[value]
        if total != sizes[slot]:
            raise ValueError("Unreferenced stock colour data")
    edits = []
    for owner in owners:
        for rows in (revised[owner], additions.get(owner, b"")):
            for pos, slot, offset, size in _vectors(rows, sizes):
                target = links.get((slot, offset, size))
                if target is None:
                    raise ValueError("Inherited preset references a partial colour vector")
                edits.append((rows, pos + 8, (target << 20) | slot))
    for rows, pos, ref in edits:
        struct.pack_into("<Q", rows, pos, ref)
    return revised


def verify(body, table, data, incoming):
    """Follow every relocated vector from its actual output record."""
    linked = directory(body)
    sizes = {i: table[i-1][1] for i in (15, 16)}
    source = {i: data(i) for i in sizes}
    for owner in (56, 57):
        tag, length, ptr = linked[owner-1]
        rows = data(owner) + incoming.get(owner, b"")
        if tag != _PRESET or length != len(rows):
            raise ValueError("Startup preset record count changed")
        for pos, slot, offset, size in _vectors(rows, sizes):
            cap, n, ref = _VECTOR.unpack_from(body, system(ptr) + pos)
            kind, start = address(ref, linked, size)
            if (kind != _COLOUR or n != cap or 4*n != size or
                    body[start:start+size] != source[slot][offset:offset+size]):
                raise ValueError("Startup preset colour readback failed")
