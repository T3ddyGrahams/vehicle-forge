"""User-facing import messages. Keep the report and its build rules intact."""
from collections import Counter
import re

from design import COLORS

# Highest priority first. The original issue (including its rule, target, severity
# and action) is always retained for navigation, details and support reports.
LEVELS = {
    "blocked": ("Blocking error", "error", "warning"),
    "warning": ("Warning", "issue", "warning"),
    "optional": ("Optional improvement", "muted", "settings"),
    "info": ("Information", "info", "info"),
    "ready": ("Ready", "success", "check"),
}


def level(issue):
    """Match the build gate. A source limitation by itself never barred compiling."""
    severity = issue.get("severity")
    if severity == "Blocking":
        return "blocked"
    if severity == "Info":
        return "info"
    if severity == "Warning":
        # Only relax specific advisory findings from the corresponding rule.
        # A material's arbitrary name must not hide a missing map or bad binding.
        rule = issue.get("rule")
        component = issue.get("component")
        if (rule, component) in {
            ("fit.axes", "Manual refinement recommended"),  # estimated guides, native seats kept
            ("scene.parts", "Donor"),                        # optional parts retained
        }:
            return "optional"
        if rule == "material.pbr":
            if component == "Number plates" and not issue.get("target"):
                return "optional"
            if issue.get("cause") == "mirror-like finish":
                return "optional"
    # Error reports loss of skinning, invalid normals or missing texture
    # coordinates. Surface them first among warnings and retain the original
    # severity. Project validation and the compiler are still authoritative.
    return "warning"


def summary(issues):
    """Return display state, short caption and colour for the same checked snapshot."""
    counts = Counter(level(issue) for issue in issues)
    state = next((key for key in LEVELS if counts[key]), "ready")
    count = counts[state]
    caption = {
        "blocked": f"Action required ({count})",
        "warning": f"Can compile with {count} warning" + ("" if count == 1 else "s"),
        "optional": "Ready to compile",
        "info": "Ready to compile",
        "ready": "Ready to compile",
    }[state]
    return state, caption, COLORS[LEVELS[state][1]]


def subject(issue):
    """Describe the part in ordinary terms while keeping imported names untouched."""
    component = issue.get("component", "")
    if issue.get("target"):
        kind, key = issue["target"]
        if kind == "anchor":
            return {"lf": "Front left wheel", "rf": "Front right wheel",
                    "lr": "Rear left wheel", "rr": "Rear right wheel",
                    "left": "Left seat", "right": "Right seat"}.get(key, component)
        return component
    return {"Manual refinement recommended": "Seat position",
            "Compatibility fallback applied": "Wheel position",
            "Automatically configured": "Wheel position",
            "Inherited collision · estimated": "Estimated collision shape",
            "Skin": "Model deformation",
            "Automatic recovery": "Automatic repair"}.get(component, component)


def light_areas(issue):
    """Recognize only this existing diagnostic's node, primitive and area count."""
    if (issue.get("rule")=="material.pbr" and issue.get("severity")=="Warning"
            and issue.get("component")=="Lighting" and issue.get("page")==11):
        match=re.fullmatch(r"([0-9]{1,10}):([0-9]{1,10}) · ([0-9]{1,10}) unresolved region\(s\) on .*",
                           issue.get("cause",""),re.S)
        if match:
            return tuple(map(int,match.groups()))


def part_name(issue,doc):
    """Only show a mesh name when the reported surface and material agree."""
    identity=light_areas(issue)
    if identity and doc:
        i,j,_=identity
        try:
            node=doc["nodes"][i]
            mesh=doc["meshes"][node["mesh"]]
            material=mesh["primitives"][j]["material"]
            if tuple(issue.get("target") or ())==("material",material):
                return node.get("name") or mesh.get("name") or subject(issue)
        except (IndexError,KeyError,TypeError):
            pass
    return subject(issue)


def finding_text(issue):
    """Short descriptions for known reports. Unknown causes stay verbatim."""
    cause=issue.get("cause","")
    if issue.get("rule")!="material.pbr" or issue.get("severity")!="Warning":
        return cause
    if identity:=light_areas(issue):
        count=identity[2]
        return ("1 possible light area" if count==1 else f"{count} possible light areas")
    if issue.get("component")=="Texture dictionary" and cause.startswith("Missing map "):
        return "Missing texture "+cause[len("Missing map "):].partition(" · ")[0]
    return {"near-black base factor":"Base colour is almost black",
            "mirror-like finish":"Highly reflective surface",
            "unknown alpha mode":"Unknown transparency setting"}.get(cause,cause)


def group_text(issues):
    """Keep the original group membership even if its display label is simplified."""
    first=issues[0]
    if first.get("rule")=="material.pbr":
        if all(light_areas(i) for i in issues):
            return "Check possible light surfaces" if first.get("surface") else "Unassigned lights"
        if all(i.get("component")=="Texture dictionary" and
               i.get("cause","").startswith("Missing map ") for i in issues):
            return "Missing textures"
        if first.get("action")=="Review material and reflections.":
            return "Check surface finish"
    return action_text(first)


def action_text(issue):
    if issue.get("rule") == "fit.axes" and issue.get("component") == "Automatic recovery":
        return "Use Auto Repair All. You can undo the changes here."
    if issue.get("cause") == "Invalid surface normals":
        return "Recalculate the face directions in the original model and import it again."
    if issue.get("cause") == "Source skin deformation is not transferred":
        return "Check the static model in Skeleton. The original animation cannot be imported."
    if issue.get("rule")=="material.pbr":
        action=issue.get("action","")
        if issue.get("component")=="Texture dictionary" and action.startswith("Restore the matching source texture dictionaries"):
            return "Add the matching texture files and reimport. In-game displays may have no image."
        if action=="Check the position and assign a function in Lighting.":
            return "In Lighting, check each position and choose a function."
    return issue.get("action", "")


def sections(issues, indices):
    """Fold repeated non-blocking recommendations with the same editor and remedy."""
    groups={}
    for i in sorted(indices,key=lambda i:issues[i]["severity"]!="Error"):
        item=issues[i]
        key=(item.get("severity"),item.get("page"),item.get("rule"),action_text(item))
        groups.setdefault(key,[]).append(i)
    for (severity,page,_,action),group in groups.items():
        if len(group)<3 or severity!="Warning" or not action:
            for index in group:
                yield None,[index]
            continue
        parts={subject(issues[k]) for k in group}
        if len(parts)==1:
            heading=next(iter(parts))
            if heading=="Texture dictionary":
                heading="Textures"
        else:
            from project_sections import GROUPS
            heading=next((section.label for _,items in GROUPS for section in items
                          if section.page==page),"Components")
        yield heading,group
