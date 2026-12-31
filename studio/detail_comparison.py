"""An optional, single-project inspection of the native compiler's triangle lists."""
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from complex_drawable import DRAWABLE_TIERS, parts
from donor_profiles import require
from drawable_plan import prepare, pose, fit_grid
from reference_data import reference


@dataclass
class Level:
    indices: dict
    sections: int
    vertices: int
    triangles: int
    biggest: int


@dataclass
class Comparison:
    original: object
    state: str
    source: int
    levels: tuple
    steering: set
    hidden: int

    def summary(self):
        full,mid,far = self.levels
        def row(level):
            reduction = 1-level.triangles/max(full.triangles,1)
            return f"{level.triangles:,}   ({reduction:.1%} removed)"
        return (f"Source    {self.source:,} triangles\n"
                f"High        {full.triangles:,}\n"
                f"Medium  {row(mid)}\nDistant   {row(far)}\n"
                f"{self.hidden:,} source triangles excluded before reduction.")

    def changes(self,tier):
        """Largest losses by source mesh. Shared instances count as actually drawn."""
        if tier<2:
            return []
        def totals(level):
            by_mesh = Counter()
            for (n,_),ix in level.indices.items():
                by_mesh[self.original["nodes"][n]["mesh"]] += len(ix)//3
            return by_mesh
        high = totals(self.levels[0])
        shown = totals(self.levels[tier-1])
        return [(m,high[m],shown[m]) for m,_ in (high-shown).most_common()]


def signature(vehicle):
    encoded=json.dumps([vehicle["source"],vehicle["template"],vehicle["config"]],
                       sort_keys=True,allow_nan=False,separators=(",",":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def triangles(doc):
    from complex_drawable import scene_nodes
    instances,_=scene_nodes(doc,dict(wheels={},orientation=[0.,0.,0.,1.],wheel_source="imported"))
    return sum(doc["accessors"][p["indices"] if "indices" in p else p["attributes"]["POSITION"]]["count"]//3
               for n,_,_ in instances for p in doc["meshes"][doc["nodes"][n]["mesh"]]["primitives"])


def measure(plan,doc,data,cfg,ref,grid,cancelled):
    """Use the writer's actual indices. Glass subdivision only redistributes faces."""
    from activity import CancelledError
    seen={}
    def receive(node,index,ix):
        if cancelled():
            raise CancelledError()
        if (node,index) in seen:
            raise ValueError("A repeated node is ambiguous. Make instances separate nodes to compare detail.")
        seen[node,index] = np.asarray(ix,dtype=np.uint32)
    count=vertices=sections=biggest=0
    for v,_,_,ix,_,_ in parts(doc,data,cfg,ref,grid,plan.surfaces,plan.slots,
                               assembly=plan.assembly,steering=plan.steering,rig=plan.rig,
                               index_sink=receive,detail=plan.detail):
        count+=len(ix)
        vertices+=len(v)
        sections+=1
        biggest=max(biggest,len(ix))
    if not count or count!=sum(map(len,seen.values())):
        raise ValueError("The fitted geometry does not match the native triangle partition.")
    return Level(seen,sections,vertices,count//3,biggest)


def inspect(vehicle,original,data,*,progress=lambda *a:None,cancelled=lambda:False):
    from activity import CancelledError
    from material_edits import apply
    from material_sources import store_materials
    from glb_geometry import GeometryDocument
    from project import HOME,workspace_paths,reversed_axles

    source = Path(vehicle["source"])
    config=vehicle["config"]
    donor=require(config.get("donor","phoenix"))
    if donor!=vehicle["template"] or reversed_axles(config["wheels"]):
        raise ValueError("Check the selected donor and wheel orientation before comparing detail.")
    jobs=workspace_paths.root(HOME)/"Jobs"
    jobs.mkdir(exist_ok=True,parents=True)
    total=triangles(original)
    levels=[]
    progress("Checking the current fit and materials",0,4)
    if cancelled():
        raise CancelledError()
    doc=apply(original,config)
    doc=GeometryDocument(doc,materials=list(doc["materials"]))
    with TemporaryDirectory(prefix="detail-",dir=jobs) as folder:
        root=Path(folder)
        appearance=store_materials(source,root,geometry=(doc,data))
        plan=prepare(source,original,doc,data,config,donor,vehicle,None,{"sourceAppearance":appearance},
                     root,announce=lambda *a,**kw:None)
    stock_grid,lamp_map=plan.damage.grid,None
    for i,((suffix,grid),title) in enumerate(zip(DRAWABLE_TIERS,("high","medium","distant"),strict=True),1):
        progress(f"Measuring {title} detail",i,4)
        if cancelled():
            raise CancelledError()
        name=donor+suffix+".zft"
        path,ref=reference(name)
        if grid and (plan.detail.shell or (plan.rig is not None and plan.rig.fixed_glass)):
            # Fitted hinges translate the native deformation cells used to
            # protect shared surfaces. Do this before deriving reduction IDs.
            placed=pose(plan,doc,config,ref,appearance["automotive"],name,path,lamp_map,
                        announce=lambda *a,**kw:None)
            fit_grid(plan,placed.fragment,ref["drawable"]["skeleton"],stock_grid)
            lamp_map=placed.lamps
            del placed
        levels.append(measure(plan,doc,data,config,ref,grid,cancelled))
    progress("Detail comparison ready",4,4)
    return Comparison(original,signature(vehicle),total,tuple(levels),plan.steering,total-levels[0].triangles)
