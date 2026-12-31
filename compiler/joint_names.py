"""Compact primary joint-name index for native skeletons.

Children and siblings use forward byte offsets in breadth-first order. Signed
references index a depth-first sequence of joints. The sign distinguishes a
complete joint name from a common prefix. Preserve original insertion order.
"""
import struct
from collections import deque


def require(test, why):
    if not test:
        raise ValueError(why)


def skeleton_names(names):
    """Emit the byte string referenced by skeleton +72 from the primary descriptor names."""
    require(0 < len(names) <= 65535, "Invalid joint count")
    root = {}
    for i, word in enumerate(names):
        require(bool(word) and word.isascii() and len(word) < 128 and "\0" not in word, "Invalid joint name")
        node = root
        for char in word:
            node = node.setdefault(char.lower(), (char, {}))[1]
        require("" not in node, "Ambiguous joint name")
        node[""] = i

    def compact(mapping):
        nodes = []
        for letter, item in mapping.items():
            if not letter:
                continue
            chunk, children = item
            while len(children) == 1 and "" not in children:
                char, children = next(iter(children.values()))
                chunk += char
            nodes.append(dict(label=chunk.encode("ascii"), index=children.get(""), children=compact(children)))
        return nodes

    roots = compact(root)
    order = []

    def visit(nodes):
        for rec in nodes:
            rec["first"] = len(order)
            if rec["index"] is not None:
                order.append(rec["index"])
            visit(rec["children"])

    visit(roots)
    todo, groups, size = deque([roots]), [], 4
    while todo:
        siblings = todo.popleft()
        groups.append(siblings)
        for rec in siblings:
            rec["start"] = size
            size += 7 + len(rec["label"])
            if rec["children"]:
                todo.append(rec["children"])
    require(len(order) == len(names) and size + 2 * len(order) <= 32767, "Name tree extent")
    out = bytearray(struct.pack("<HH", len(order), size))
    for siblings in groups:
        for i, rec in enumerate(siblings):
            p = rec["start"]
            require(len(out) == p, "Invalid prefix offset")
            sib = siblings[i+1]["start"] - p if i+1 < len(siblings) else 0
            child = rec["children"][0]["start"] - p if rec["children"] else 0
            value = (size + 2 * rec["first"] - p) * (1 if rec["index"] is not None else -1)
            out += struct.pack("<HHh", sib, child, value) + rec["label"] + b"\0"
    out += struct.pack(f"<{len(order)}H", *order)
    return bytes(out)
