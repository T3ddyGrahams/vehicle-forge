"""Produce a facts-only local candidate. Never export private paths or binary fragments."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/p) for p in ("compiler", "research", "studio", ".")]
import donor_sources


def checked_reason(reason):
    if (not isinstance(reason,str) or not reason.strip() or len(reason)>256
            or any(ch in reason for ch in ("/","\\","\n",":","\r"))):
        raise ValueError("Review private diagnostic before exporting donor evidence")
    return reason


def compiler_step(work, name, mode, revision, code):
    """Require the exact source pin, all files and an unchanged stock catalogue."""
    import re
    from late_vehicle_package import hash32
    path = work/"compiler"/(name+"-"+mode+".json")
    proof = json.loads(path.read_text(encoding="utf-8"))
    if (proof.get("code")!=code or proof.get("stamp")!=revision["sources"]
            or proof.get("donor")!=name or proof.get("mode")!=mode):
        raise ValueError("Stale compiler evidence for "+name+" "+mode)
    if proof.get("passed") is False:
        if proof.get("error")!="ValueError":
            raise ValueError("An unexpected compiler failure requires investigation for "+name)
        return None,checked_reason(proof["reason"])
    model="vfcert_"+format(hash32(name),"08x")
    owner={"native":[],"imported":["rims","tyres"],"mixed":["rims"]}[mode]
    extensions=(".zft","_mid.zft","_hi.zft","_handlinginfo.zmt","_vehicleinfostr.zmt")
    pins=donor_sources.lookup(name).pins
    fingerprint=hashlib.sha256("".join(pins).encode("ascii")).hexdigest()
    if (proof.get("passed") is not True or proof["originals"]!=len(donor_sources.identities())
            or proof["model"]!=model or proof["owners"]!=owner or proof["source"]!=fingerprint
            or set(proof["files"])!={model+s for s in extensions}):
        raise ValueError("Incomplete compiler evidence for "+name+" "+mode)
    values=[proof["source"],proof["fixture"],proof["startup"],*(proof["files"][model+s] for s in extensions)]
    if not all(re.fullmatch(r"[a-f0-9]{64}",v) for v in values):
        raise ValueError("Malformed compiler evidence for "+name)
    return hashlib.sha256("".join(values).encode("ascii")).hexdigest(),None


def report(work, *, compiled=False):
    from tools.qualify_donors import stamp
    if compiled:
        from tools.qualify_compiler import modes,code_fingerprint
        code=code_fingerprint()
    expected=stamp()
    rows = {}
    revision = None
    for name in sorted(donor_sources.identities()):
        proof = json.loads((work/"structure"/(name+".json")).read_text(encoding="utf-8"))
        if revision is None:
            revision = proof["stamp"]
        if proof["model"]!=name or proof["stamp"]!=revision or revision["code"]!=expected:
            raise ValueError("Inconsistent donor evidence for "+name)
        result = proof["result"]
        row = rows[name] = dict(stage=result["stage"])
        if result["status"]=="structural":
            if (result["tiers"]!=["base","_mid","_hi"] or len(result.get("startup",""))!=64
                    or result["stage"]!="structure"):
                raise ValueError("Missing qualification readback for "+name)
            row["mounts"] = len(result["sockets"])
            templates = result.get("missingTemplates",{})
            if templates:
                if (set(templates)-{"glass","led"} or
                        any(sorted(v) not in [["_hi"],["_mid"],["_hi","_mid"]] for v in templates.values())):
                    raise ValueError("Invalid template coverage for "+name)
                row["missingTemplates"] = templates
            if compiled:
                checks={}
                limitations={}
                for mode in modes(name):
                    digest,reason=compiler_step(work,name,mode,revision,code)
                    if reason is None:
                        checks[mode]=digest
                    else:
                        limitations[mode]=reason
                if "native" not in checks:
                    row.update(stage="compile",reason=limitations["native"])
                else:
                    row.update(stage="compiler",wheels=sorted(checks),proof=checks)
                if limitations:
                    row["limitations"]=limitations
        else:
            row["reason"] = checked_reason(result["reason"])
    output=dict(version=1,build=donor_sources.VERSION,sources=donor_sources.INDEX_SHA,models=rows)
    if compiled:
        output["compiler"]=code
    return output


def serialize(data):
    lines = [json.dumps({k:v for k,v in data.items() if k!="models"})[:-1]+', "models": {']
    lines.append(",\n".join("  "+json.dumps(k)+": "+json.dumps(r,sort_keys=True)
                              for k,r in sorted(data["models"].items())))
    lines.append("}}")
    return ("\n".join(lines)+"\n").encode("ascii")


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--compiled", action="store_true")
    args = p.parse_args()
    content = serialize(report(args.work,compiled=args.compiled))
    with args.output.open("xb") as dest:
        dest.write(content)
    print(hashlib.sha256(content).hexdigest())
