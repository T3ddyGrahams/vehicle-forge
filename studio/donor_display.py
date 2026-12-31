"""Present measured evidence without converting a geometry score to a gameplay claim."""
from drive_selection import CATEGORIES
from donor_matching import description

FIELDS={"wheelbase":"Wheelbase","length":"Length","width":"Width","height":"Height",
        "front_track":"Front track","rear_track":"Rear track","front_overhang":"Front overhang",
        "rear_overhang":"Rear overhang","clearance":"Static clearance"}
CAPABILITIES={
    "rear":"Rear doors","hood":"Hood","trunk":"Rear lid","glass":"Movable glass",
    "imported":"Imported wheels","mixed":"Mixed wheels","seats":"Rear seats",
    "collision":"Collision","damage":"Deformation","lights":"Light origins",
    "exhausts":"Exhausts","drive":"Handling","audio":"Engine sound","roofJoints":"Roof joints"}
from project_sections import Page
PAGES={"shell":Page.IMPORT,"doors":Page.ANIMATIONS,"lids":Page.ANIMATIONS,
       "glass":Page.GLASS,"collision":Page.DAMAGE,"damage":Page.DAMAGE,
       "outside":Page.DAMAGE,"steer":Page.WHEELS,"wheels":Page.WHEELS,
       "suspension":Page.WHEELS,"seats":Page.INTERIOR,"lights":Page.LIGHTING,"trim":Page.DONOR}


def capabilities(row):
    keys={k for k in CAPABILITIES if row.get(k)}
    keys.update(row.get("modes",()))
    keys.update(row.get("panels",{}))
    if any(n.endswith("_rear") for n in row.get("doors",())):
        keys.add("rear")
    if any(v["mover"] for v in row.get("windows",{}).values()):
        keys.add("glass")
    if not any("side_r" in n for n in row.get("seats",())):
        keys.discard("seats")
    return keys


def category(row):
    return CATEGORIES.get(row.get("category"),f'Class {row.get("category","unknown")}')


def include(row,match,*,query="",fit=True,vehicle=None,doors=None,seats=None,
            required=(),status=None,ranges=None):
    if fit and match.blocked:
        return False
    if status is not None and row["status"]!=status:
        return False
    if vehicle is not None and row["category"]!=vehicle:
        return False
    if doors is not None and ("doors" not in row or len(row["doors"])!=doors):
        return False
    if seats is not None and ("seats" not in row or len(row["seats"])!=seats):
        return False
    if required and not set(required).issubset(capabilities(row)):
        return False
    for name,(lo,hi) in (ranges or {}).items():
        value=row.get("dimensions",{}).get(name)
        if value is None or value<lo or (hi and value>hi):
            return False
    if query:
        text=" ".join((description(row),row["id"],category(row),str(row.get("year") or ""),
                       str(row.get("nativeName") or ""))).casefold()
        if not all(word in text for word in query.casefold().split()):
            return False
    return True


def heading(row):
    year=row.get("year")
    return (str(year)+"   " if year else "")+description(row)


def top_line(row,match):
    if match.blocked:
        return "Unavailable for this setup"
    return (f"{match.score:.1f}% measured fit" if match.measured
            else f"{match.score:.1f}% estimated fit")


def dimensions(row, *, imperial=False):
    """Use only the donor values present, even when some details are unknown."""
    size=row.get("dimensions",{})
    unit,scale=("ft",1/.3048) if imperial else ("m",1)
    values={"Class": category(row)}
    for key in ("doors","seats"):
        if key in row:
            values[key.title()]=str(len(row[key]))
    if size.get("wheelbase") is not None:
        values["Wheelbase"]=f"{size['wheelbase']*scale:.2f} {unit}"
    ordered=("length","width","height")
    if all(size.get(k) is not None for k in ordered):
        values["L × W × H"]=" × ".join(f"{size[k]*scale:.2f}" for k in ordered)+" "+unit
    return values


def proportions(row, *, imperial=False):
    return "\n".join(f"{title}    {value}" for title,value in dimensions(row,imperial=imperial).items())


def fit_evidence(row,match,source,*,imperial=False):
    """Component guide, title, observed fact. No separate compatibility calculation."""
    if match.blocked or source is None:
        return []
    a=source.facts
    if not match.measured:
        # A count in the native skeleton is never proof of a source binding.
        return [
            ("wheels","Wheels",f"{len(row['wheels'])} wheel positions"),
            ("doors","Doors",f"{len(row['doors'])} hinges for {len(a['doors'])} imported doors"),
            ("lids","Hood and trunk",", ".join(label_for(k) for k in ("hood","trunk")
                                             if k in row.get("panels",{})) or "No joint identified"),
            ("glass","Glass",f"{len(row['windows'])} window positions"),
            ("lights","Lighting",f"{len(row['lights'])} light positions"),
            ("seats","Interior",f"{len(row['seats'])} seats"),
            ("collision","Collision","Shape available" if row.get("collision") else "Unknown"),
            ("damage","Damage","Deformation data available" if row.get("damage") else "Unknown"),
        ]

    def distance(n):
        return f"{n/.0254:.2f} in" if imperial else f"{n*1000:.1f} mm"

    def count(required,assigned,relation="linked"):
        if not required:
            return "No separate parts found"
        if assigned is None:
            return "Not measured"
        return f"{len(set(required).intersection(assigned))} of {len(required)} {relation}"

    d=match.details
    bindings=d.get("animated")
    panels={"hood","trunk"}.intersection(a["panels"])
    panes=d.get("panes")
    glass=count(a["windows"],panes)
    if panes is None and d.get("glass") is not None:
        glass=percentage(d["glass"])+" of detected panes linked"
    if a["windows"] and panes is not None:
        guides=sum(1 for name in set(panes).intersection(a["windows"]) if
                   row.get("windows",{}).get(name,{}).get("mover"))
        glass+=f", {guides} with movement guides"
    lamps=d.get("lights",{})
    requested=lamps.get("requested")
    if requested is None and "switches" in lamps:
        requested=len(lamps["switches"])
    light="Not measured"
    if requested and "bound" in lamps:
        light=f"{lamps['bound']} of {requested} light areas linked"
    elif requested==0:
        light="No switch requests found"
    elif d.get("switched") is not None:
        light=percentage(d["switched"])+" switch match"
    wheel={"native":"Donor wheels","imported":"Imported wheels","mixed":"Mixed wheel parts"}.get(
        a["wheelMode"],"Wheel positions")
    offsets=match.differences.get("hubs")
    if offsets:
        wheel+=", largest offset "+distance(max(offsets.values()))
    seat=count(a["seats"],d.get("seats"),"seats matched")
    if d.get("seatErrors"):
        if "seats" not in d:
            seat=f"{len(d['seatErrors'])} seat measurements"
        seat+=", largest offset "+distance(max(d["seatErrors"].values()))
    if a.get("steering") is not None:
        seat+={True:", steering linked",False:", steering unconfirmed"}.get(d.get("steeringBound"),"")
    return [
        ("wheels","Wheels",wheel),
        ("doors","Doors",count(a["doors"],bindings)),
        ("lids","Hood and trunk",count(panels,bindings)),
        ("glass","Glass",glass),
        ("lights","Lighting",light),
        ("seats","Interior",seat),
        ("collision","Collision",percentage(d["contact"])+" body overlap" if d.get("contact") is not None else "Not measured"),
        ("damage","Damage",percentage(d["coverage"])+" deformation coverage"
         if d.get("coverage") is not None else "Not measured"),
    ]


def concise(info, alternatives=True):
    if not alternatives:
        # Keep the full summary, qualification and alternate IDs in the log.
        stage="measured" if info.get("measured") is True else "estimated"
        lines=[info["name"],f"{info['score']:.1f}% {stage} fit"]
        if info.get("concerns"):
            lines.append("Check fit in Compare donors.")
        return "\n".join(lines)
    stage="Native test recorded" if info.get("stage")=="gameplay" else "Compiler validated"
    points=[f"{info['name']}   {info['score']:.0f}%   {info['confidence']}",
            info["summary"],stage]
    if info.get("concerns"):
        points.append(str(len(info["concerns"]))+" findings in Compare donors")
    if alternatives and info.get("alternatives"):
        points.append("Also measured   "+", ".join(x["id"] for x in info["alternatives"][:3]))
    return "\n".join(filter(None,points))


def label_for(key):
    return key.replace("_"," ").capitalize()


def percentage(value):
    return f"{value:.1%}" if value is not None else "Unknown"


def fitted_parts(row, detail):
    """Report source bindings separately from the native donor's abilities."""
    if "animated" not in detail or "panes" not in detail:
        return []
    roles=set(detail["animated"])
    panes=set(detail["panes"])
    fitted_doors=sorted(name for name in roles if name.startswith("door_"))
    lids=sorted(roles & {"hood","trunk"})
    movers=sorted(name for name in panes if name in ("window_lf","window_rf","window_lr","window_rr")
                  and row.get("windows",{}).get(name,{}).get("mover"))

    def labels(names):
        return ", ".join(label_for(name) for name in names) or "None detected"

    glass=labels(sorted(panes))
    if not panes and detail.get("glass")==0:
        glass="Static on the body or enclosing panel"
    lines=["Doors    "+labels(fitted_doors),"Lids    "+labels(lids),
           "Glass    "+glass,"Side glass with a regulator    "+labels(movers)]
    native=set(row.get("doors",())) | (set(row.get("panels",{})) & {"hood","trunk"})
    unused=sorted(native-set(fitted_doors)-set(lids))
    if unused:
        lines.append("Donor joints without separate source panels    "+labels(unused))
    lines.append("Check opening and breakage in the game. A donor joint alone cannot move a joined body.")
    return lines


def details(row,match,s):
    parts=[heading(row),category(row),"Model ID    "+row["id"],"Donor    "+row["status"],
           top_line(row,match),"Confidence    "+match.confidence]
    def section(heading,values):
        content=list(values)
        if content:
            parts.extend(["",heading.upper(),*content])
    def entries(title,values):
        section(title,("  -  "+msg for msg in dict.fromkeys(values)))

    entries("Unavailable",match.blocked)
    entries("Why it fits",match.strengths)
    entries("Review",match.concerns)
    if s is not None:
        a=s.facts
        section("Source evidence",[
            a["classification"]["label"]+"   /   "+a["classification"]["confidence"]+" confidence",
            f"{len(a['doors'])} doors, {len(a['seats'])} seat markers, {len(a['wheels'])} wheel positions",
            f"{a['mirrored']} mirrored transforms   /   {a['wheelMode']} wheel mode",
            ("Dimensions in metres at "+str(a["metres"])+" m per source unit." if a.get("metres")
             else "Ambiguous units. Fit uses proportions and wheel spacing.")])
    if row.get("dimensions"):
        parts.extend(["","DIMENSIONS IN METRES","Native measurement and source difference"])
        deltas=match.differences.get("metres",{})
        for name,title in FIELDS.items():
            value=row["dimensions"].get(name)
            if value is not None:
                delta=f"    ({deltas[name]:+.3f})" if name in deltas else ""
                parts.append(f"{title}    {value:.3f}{delta}")
    if match.differences:
        delta=match.differences
        section("Fit",[
            "Scale across, along, up    "+" / ".join(f"{n:.4g}" for n in delta["scale"]),
            "Non-uniformity    "+percentage(delta["distortion"]),
            "Wheel centre errors in mm    "+"   ".join(f"{k} {v*1000:.1f}" for k,v in delta["hubs"].items())])
    if match.measured:
        d=match.details
        section("Source parts fitted to native joints",fitted_parts(row,d))
        lights=d.get("lights",{})
        values=[]
        if "samples" in d and "rigidSamples" in d:
            values.append(f"{d['samples']:,} flexible and {d['rigidSamples']:,} rigid samples")
        values.extend(["Flexible samples within 1 mm    "+percentage(d.get("coverage")),
                       "Within 30 mm    "+percentage(d.get("nearCoverage")),
                       "Body and contact box overlap    "+percentage(d.get("contact")),
                       "Recognized panes with separate native joints    "+percentage(d.get("glass"))])
        if "maxGap" in d:
            values.append(f"Maximum sampled gap    {1000*d['maxGap']:.1f} mm")
        if "bound" in lights:
            requested=lights.get("requested",len(lights.get("switches",())))
            values.append(f"Switched light regions    {lights['bound']} of {requested}")
        if "beams" in lights:
            values.append(f"Native beam records on the selected trim    {len(lights['beams'])}")
        if d.get("sharedGlass"):
            tiers={"_hi":"High","_mid":"Medium","base":"Base"}
            values.append("Shared static glass material resolved for    "+", ".join(tiers[k] for k in d["sharedGlass"]))
        elif "sharedGlass" in d and s is not None and s.facts.get("glassMaterial"):
            values.append("Glass material    Native on all three levels")
        if lights.get("alternates"):
            values.append(f"Regions using equivalent native controllers    {len(lights['alternates'])}")
        if lights.get("bound") and row.get("missingTemplates",{}).get("led"):
            values.append("Switched lamps require a shared LED material. Check the compiled package.")
        values.extend(side+" contact difference in mm    "+" / ".join(f"{v*1000:+.0f}" for v in offsets)
                      for side,offsets in zip(("Left, rear, bottom","Right, front, top"),d.get("overhang",())))
        section("Fitted geometry",values)
        if d.get("hingeRelocation"):
            section("Hinge movement from native location in mm",(
                f"{label_for(k)}    {delta*1000:.2f}" for k,delta in sorted(d["hingeRelocation"].items())))
        section("Anchor errors in mm",(
            f"{label_for(k)}    {delta*1000:.2f}" for group in ("hingeErrors","seatErrors")
            for k,delta in sorted(d.get(group,{}).items())))
    if row.get("joints"):
        parts.extend(["","NATIVE CAPABILITIES",
                      f"{len(row['joints'])} joints, {len(row['doors'])} doors, {len(row['seats'])} seats",
                      f"{row.get('axles') or 0} axles, {len(row['wheels'])} wheel positions"])
        available=capabilities(row)
        parts.append(", ".join(title for name,title in CAPABILITIES.items() if name in available))
        absent=", ".join(title for name,title in CAPABILITIES.items() if name not in available)
        if absent:
            parts.extend(["","MISSING OR UNVERIFIED",absent])
    if match.components:
        total=sum(w for w,_ in match.components.values())
        section("Score and relative weight",
                (f"{name}    {q:.0%}    ({w/total:.1%} weight)" for name,(w,q) in match.components.items()))
    if row.get("build"):
        parts.extend(["","EVIDENCE",f"Title {row['build']}   /   {row['status']}"])
    if match.measured or row.get("proof"):
        parts.append("Package readback checks compatibility. Test movement and rendering in the game.")
    return "\n".join(parts)


def guide(message,source):
    """Connect readable diagnostics to the same part pickers used by the editor."""
    msg=message.lower()
    parts=source.facts["selection"] if source else {}
    names=sorted(parts,key=len,reverse=True)
    part=next((k for k in names if k in msg),None)
    group=next((name for name,tokens in (
        ("glass",("glass","pane","window","windscreen")),
        ("lights",("lamp","light","emit","bulb","controller","indicator")),
        ("doors",("door","hinge")),("lids",("hood","lid","trunk","tailgate","opening")),
        ("outside",("deformation","damage grid","sampled")),
        ("collision",("bumper","contact","hull","pivot")),
        ("seats",("seat","reach","driver","steering","rear_left","rear_right","pedal","cabin")),
        ("wheels",("wheel","axle","tyre","rim","brake","hub")),
        ("trim",("exhaust","plate","mirror"))) if any(word in msg for word in tokens)),"shell")
    return group,part


def selection(source,layer,role=None):
    if not source:
        return frozenset()
    a=source.facts
    parts=a["selection"]
    if role and role in parts:
        wanted=[role]
    elif layer=="doors":
        wanted=a["doors"]
    elif layer=="lids":
        wanted=["hood","trunk"]
    elif layer=="glass":
        wanted=a["windows"]
    elif layer=="wheels":
        return frozenset(("anchor",k) for k in a["wheels"])
    elif layer=="lights":
        return frozenset(("material",i) for i,m in enumerate(source.materials) if m.get("role")=="light")
    else:
        return frozenset()
    return frozenset(("primitive",tuple(parts[k])) for k in wanted if k in parts)
