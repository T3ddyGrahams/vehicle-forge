"""Group complete hash arrays for startup streams with little compression room.

The full data pools are immutable inputs to the combined catalogue. Their
internal vector order is independent of the order of the vectors' elements.
Read the schema rather than searching for hash values in untyped data.
"""
import struct

from late_vehicle_package import directory, system, u
from metadata_control import MODEL

_HASH = 0x4a
_ARRAY = 0x52
_VECTOR = 0x5c
_STRUCT = 5
_FIELD = struct.Struct("<IIII")
_MAX_POOL = 1 << 20


def _schema(body):
    layouts = {}
    start = system(u("Q", body, 40))
    for pos in range(start, start + 32 * u("H", body, 72), 32):
        tag = u("I", body, pos)
        stride = u("I", body, pos+24)
        first = system(u("Q", body, pos+16))
        fields = [_FIELD.unpack_from(body, first+16*i) for i in range(u("H", body, pos+30))]
        layouts[tag] = stride, fields
    return layouts


def _columns(layouts, tag, branch=()):
    if tag in branch:
        raise ValueError("Recursive inline startup structure")
    if tag == _VECTOR:
        yield 8, _VECTOR
        return
    if tag not in layouts:
        return
    stride, fields = layouts[tag]
    for name, pos, descriptor, linked in fields:
        if name == 256:  # Element description of a container, never a physical field.
            continue
        kind = descriptor & 255
        if kind == _STRUCT and linked in layouts:
            for loc, inner in _columns(layouts, linked, branch+(tag,)):
                yield pos+loc, inner
        elif kind in (_ARRAY, _VECTOR):
            idx = descriptor >> 16
            if idx >= len(fields):
                continue
            elem, _, code, _ = fields[idx]
            if elem == 256 and code & 255 == _HASH:
                yield pos + (8 if kind == _VECTOR else 0), kind


def _rows(body, table, layouts, active):
    for owner, (tag, size, ptr) in enumerate(table, 1):
        columns = tuple(_columns(layouts, tag))
        if not columns:
            continue
        stride = 16 if tag == _VECTOR else layouts[tag][0]
        if stride <= 0 or size % stride:
            raise ValueError("Incomplete startup owner")
        origin = system(ptr)
        if origin < 0 or origin + size > len(body):
            raise ValueError("Invalid startup owner range")
        for field, mode in columns:
            if not (0 <= field - (8 if mode == _VECTOR else 0) <= stride-16):
                raise ValueError("Invalid startup field position")
            for pos in range(origin+field, origin+size, stride):
                ref = u("Q", body, pos)
                slot = ref & 0xfffff
                if slot not in active:
                    continue
                if mode == _VECTOR:
                    cap, count = struct.unpack_from("<II", body, pos-8)
                else:
                    count, cap = struct.unpack_from("<HH", body, pos+8)
                at = ref >> 20
                if not count or count != cap or at % 4 or at + 4*count > active[slot]:
                    raise ValueError("Invalid hash vector for startup compression")
                yield slot, at, 4*count, owner, field, pos


def _place_between_models(rows, table, extent):
    """Keep structures with a direct vehicle reference at their original offsets."""
    fixed = sorted((at, size) for owner, _, at, size in rows if table[owner-1][0] == MODEL)
    if not fixed:
        return None
    moves = {(at, size): at for at, size in fixed}
    gaps = []
    end = 0
    for at, size in fixed:
        if at > end:
            gaps.append([end, at])
        end = at + size
    if end < extent:
        gaps.append([end, extent])
    # Single-element arrays come last, filling any four-byte remnants. Never
    # split a vector, move an entry between pools or write through an alias.
    pending = sorted((size == 4, owner, field, at, size) for owner, field, at, size in rows
                     if table[owner-1][0] != MODEL)
    for _, _, _, at, size in pending:
        for gap in gaps:
            if gap[1] - gap[0] >= size:
                moves[at, size] = gap[0]
                gap[0] += size
                break
        else:
            return None
    if any(start != stop for start, stop in gaps):
        raise ValueError("Incomplete startup placement")
    return moves


def _relocations(stock, table, layouts, active, *, preserve_models=True):
    # Reject even byte-identical aliases in stock. Only the added owners can
    # legally refer back to the exact same original storage.
    entries = {k: [] for k in active}
    for key, offset, size, owner, field, _ in _rows(stock, table, layouts, active):
        entries[key].append((owner, field, offset, size))
    moves = {}
    for key, ranges in entries.items():
        limit = 0
        for offset, size in sorted((offset, size) for _, _, offset, size in ranges):
            if limit != offset:
                raise ValueError("Missing or overlapping startup hash vectors")
            limit += size
        if limit != active[key]:
            raise ValueError("Incomplete startup hash pool")
        if preserve_models:
            anchors = _place_between_models(ranges, table, limit)
            if anchors is not None:
                moves.update(((key, at, size), dst) for (at, size), dst in anchors.items())
                continue
        new = 0
        for _, _, offset, size in sorted(ranges):
            moves[key, offset, size] = new
            new += size
    return moves


def grouped(stock, body, *, preserve_models=True):
    """Permute complete arrays within full inherited pools, preserving every alias."""
    old, table = directory(stock), directory(body)
    active = {i: n for i, (k, n, _) in enumerate(old, 1)
              if k == _HASH and n == _MAX_POOL}
    if not active:
        return body
    schema = _schema(stock)
    linked = _schema(body)
    if any(linked.get(key) != value for key, value in schema.items()):
        raise ValueError("Startup schema changed")
    result = bytearray(body)
    sources = {}
    for key, size in active.items():
        at = system(old[key-1][2])
        tag, length, loc = table[key-1]
        start = system(loc)
        if (tag != _HASH or size != length or at < 0 or start < 0 or
                at+size > len(stock) or start+size > len(body) or
                stock[at:at+size] != body[start:start+size]):
            raise ValueError("Startup hash source changed")
        sources[key] = start
    moves = _relocations(stock, old, schema, active, preserve_models=preserve_models)
    for (key, at, size), target in moves.items():
        src = sources[key]+at
        dest = sources[key]+target
        result[dest:dest+size] = body[src:src+size]
    used = set()
    for key, at, size, _, _, pos in _rows(body, table, linked, active):
        original = (key, at, size)
        if original not in moves:
            raise ValueError("Partial inherited startup hash vector")
        used.add(original)
        struct.pack_into("<Q", result, pos, key | (moves[original] << 20))
    if len(used) != len(moves):
        raise ValueError("Missing startup hash owner")
    # Validate through every output pointer, including each new package owner.
    for key, at, size, _, _, pos in _rows(body, table, linked, active):
        ref = u("Q", result, pos)
        before = sources[key]+at
        after = sources[key]+(ref >> 20)
        if (ref & 0xfffff != key or ref >> 20 != moves[key, at, size] or
                result[after:after+size] != body[before:before+size]):
            raise ValueError("Startup hash vector readback failed")
    return bytes(result)
