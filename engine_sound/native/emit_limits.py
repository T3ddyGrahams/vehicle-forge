"""Emit compile-time DSP validation from the same bounds as Studio, using only stdlib."""
from pathlib import Path
import runpy
import sys


def limits(source):
    fields = [("cylinders", 3, 12)]
    for name in ("BEFORE_FIRING", "AFTER_FIRING", "AFTER_MODES"):
        fields.extend((field, lo, hi) for field, (_, lo, hi) in source[name].items())
        if name == "BEFORE_FIRING":
            count = source["MAX_CYLINDERS"]
            fields.extend((f"fire_deg[{i}]", 0, 720) for i in range(count))
            fields.extend((f"bank[{i}]", 0, 1) for i in range(count))
        if name == "AFTER_FIRING":
            for j, field in enumerate(("mode_hz", "mode_q", "mode_gain")):
                for i, shape in enumerate(source["BLOCK_MODES"]):
                    fields.append((f"{field}[{i}]", shape[j], shape[j]))
    return fields + [("red", 4000, 10500)]


if __name__ == "__main__":
    # Named field checks also fail the C++ build if this schema gets out of sync.
    source = runpy.run_path(str(Path(__file__).resolve().parents[1] / "parameters.py"))
    rows = limits(source)
    lines = [f"static_assert(sizeof(Params) == {len(rows)} * sizeof(double));"]
    lines.extend(f"if (!in_range(p.{field}, {low}, {high})) return false;" for field, low, high in rows)
    Path(sys.argv[1]).write_text("\n".join(lines)+"\n", encoding="ascii")

    if len(sys.argv) > 2:
        # A plain test engine from the same Studio schema. No game files or
        # Vehicle Forge Python dependencies are required for an offline build.
        values = {k: v[0] for k, v in source["DEFAULTS"].items()}
        values.update(cylinders=4, red=7200)
        for i in range(source["MAX_CYLINDERS"]):
            values[f"fire_deg[{i}]"] = 180 * i if i < 4 else 0
            values[f"bank[{i}]"] = 0
        defaults = [str(values.get(field, lo)) for field, lo, _ in rows]
        Path(sys.argv[2]).write_text(", ".join(defaults)+"\n", encoding="ascii")
