"""Scene-space wheel recovery. An anchor frame is never a drawable exclusion."""
import numpy as np

from wheel_measure import CORNERS, bounds, circular, compatible, joint_hubs, wheel_clusters


def islands(vertices,indices):
    """Vertex connectivity, including isolated islands within one triangle primitive."""
    parent=np.arange(len(vertices))
    tri=indices.reshape(-1,3)
    if not len(tri):return
    if tri.max()>=len(parent):raise ValueError("A triangle references a missing vertex.")
    while True:
        roots=parent[tri]
        smallest=roots.min(axis=1)
        if np.all(roots==smallest[:,None]):break
        for column in roots.T:np.minimum.at(parent,column,smallest)
        while not np.array_equal(parent,parent[parent]):parent=parent[parent]
    order=parent.argsort()
    for ids in np.split(order,np.flatnonzero(np.diff(parent[order]))+1):
        if len(ids)>=12:yield vertices[ids]


def recover(pieces,indices,nodes,matrices,low,high,partial,*,markers=None):
    width,height,length=high-low
    if not (1.45*width<length<3.6*width and .14*length<height<.72*length):return {},None
    mid=(low+high)/2
    candidates={}
    def add(vertices,i,method):
        hit=circular(vertices,low,high)
        if hit:
            k,c,r,w=hit
            if k not in candidates or candidates[k][1]<r:candidates[k]=(c,r,w,i,method)
    for (i,v,_),ix in zip(pieces,indices):
        if len(v)<12 or v[:,1].min()>low[1]+.1*height:continue
        add(v,i,"cylinder")
        if len(ix)%3==0:
            for island in islands(v,ix):add(island,i,"island")
        for q in wheel_clusters(v,low,high):
            add(q,i,"cluster")
    names=[n.get("name") for n in nodes]
    frame=next((i for i in matrices if names[i] and names.count(names[i])==1
                and abs(np.linalg.det(matrices[i][:3,:3]))>1e-18),None)
    if frame is None:return {},None
    out=dict(partial)
    methods=set()
    def hub(k,c,r,w):
        local=np.linalg.solve(matrices[frame],np.r_[c,1])[:3]
        out[k]=dict(node=names[frame],point=local.tolist(),center=c.tolist(),
                    radius=float(r),width=float(w),anchor_only=True)
    for k,(c,r,w,i,method) in candidates.items():
        if k not in out:
            hub(k,c,r,w)
            methods.add(method)
    if len(out)<4 and markers:
        measured=joint_hubs(out,markers,nodes,matrices,low,high)
        if measured:
            return measured," + ".join(sorted(methods | {"wheel and hub joints"}))
    # Mirror a single missing partner before falling back to an axle estimate.
    for k in CORNERS:
        opposite=("r" if k[0]=="l" else "l")+k[1]
        if k not in out and opposite in out:
            other=out[opposite]
            c=np.array(other["center"])
            c[0]=2*mid[0]-c[0]
            hub(k,c,other["radius"],other["width"])
            methods.add("symmetry")
    if len(out)<4:
        # Use outer sill gaps as arch hints. Otherwise use conservative ratios
        # only for plausible road-car proportions on the verified template.
        cloud=np.vstack([v for _,v,_ in pieces])
        z=cloud[(abs(cloud[:,0]-mid[0])>.36*width)&(cloud[:,1]<low[1]+height*.22),2]
        r=next((w["radius"] for w in out.values()),.073*length)
        for end,sign in (("f",-1),("r",1)):
            if "l"+end in out:continue
            longitudinal=.295*length
            method="proportions"
            side=np.unique((z-mid[2])*sign)
            for left,right in zip(side,side[1:]):
                if .2*length<(left+right)/2<.38*length and 1.45*r<right-left<2.6*r:
                    longitudinal=(left+right)/2
                    method="arch"
                    break
            methods.add(method)
            for letter,x in (("l",-1),("r",1)):
                hub(letter+end,np.array([mid[0]+x*.402*width,low[1]+r,mid[2]+sign*longitudinal]),r,.12*width)
    if not compatible(out,low,high):return {},None
    return out," + ".join(sorted(methods))
