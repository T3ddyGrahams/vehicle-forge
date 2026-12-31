"""Asset identity suggestions. Never use a publication date as a vehicle year."""
import re
import unicodedata
from pathlib import Path
from identity_text import model_label

FIELDS=("manufacturer","modelName","variant","modelYear","name","model","author","license","description")
ALIASES={
    "manufacturer":("manufacturer","make","brand","vehiclemake"),
    "modelName":("modelname","vehiclemodel","model"),
    "variant":("variant","trim","modelvariant"),
    "modelYear":("modelyear","vehicleyear","productionyear"),
    "name":("displayname","vehiclename","fulldisplayname"),
    "model":("modelid","internalidentifier"),
    "description":("description",),"author":("author","creator"),"license":("license",)
}

def compact(value):
    return " ".join(value.split())

def full_name(d):
    make=compact(d.get("manufacturer",""))
    part=compact(d.get("modelName",""))
    trim=compact(d.get("variant",""))
    if trim and not (" "+part.lower()).endswith(" "+trim.lower()):
        part=compact(part+" "+trim)
    return compact(make+" "+part) if make and not (part+" ").casefold().startswith(make.casefold()+" ") else part

def valid_year(s):
    if s and not re.fullmatch(r"[1-9][0-9]{3}",s):
        raise ValueError("Enter a four-digit model year or leave it empty.")

def valid_model_id(value):
    """Use the same native and Windows restrictions for import and validation."""
    from donor_sources import identities
    return (isinstance(value,str) and re.fullmatch(r"[a-z][a-z0-9_]{1,47}",value) is not None
            and not re.fullmatch(r"con|prn|aux|nul|(?:com|lpt)[0-9]",value)
            and value not in identities())


def import_model_id(value):
    """Derive a stable package ID. Leave the source key and display text intact."""
    if valid_model_id(value):
        return value
    text=unicodedata.normalize("NFKD",value).encode("ascii","ignore").decode()
    slug=re.sub("[^a-z0-9_]+","_",text.lower()).strip("_")
    # Keep a numeric prefix on compact model codes as a suffix. Preserve
    # Studio's existing vehicle_ convention for numeric years and numbers.
    code=re.fullmatch(r"([0-9]+)([a-z][a-z0-9_]*)",slug)
    if code:
        slug=code[2]+"_"+code[1]
    if slug and len(slug)<=48:
        if valid_model_id(slug):
            return slug
        slug="vehicle_"+slug
        if valid_model_id(slug):
            return slug
    # Do not silently merge long names sharing the same first 48 characters
    # or reduce different non-Latin names to a single generic identifier.
    import hashlib
    stem=slug if slug and slug[0].isalpha() else "vehicle_"+slug
    stem=stem[:35].rstrip("_")
    suffix=hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]
    return stem+"_"+suffix


def detect(doc,src, *, source_model=None):
    values={}
    provenance={}
    def add(k,v,source):
        if isinstance(v,(str,int)) and not isinstance(v,bool) and compact(str(v)) and k not in values:
            values[k]=compact(str(v))
            provenance[k]=source
    def extract(obj,origin):
        if not isinstance(obj,dict):return
        normalized={re.sub("[^a-z0-9]","",k.lower()):v for k,v in obj.items()}
        for field,aliases in ALIASES.items():
            for a in aliases:
                v=normalized.get(a)
                if field=="modelYear" and not re.fullmatch(r"[1-9][0-9]{3}",str(v)):continue
                add(field,v,"Imported / "+origin)
        for k in ("vehicle","metadata","customproperties","properties","identity"):
            if k in normalized:extract(normalized[k],origin+"."+k)
    asset=doc.get("asset",{})
    source=doc.get("extras")
    if source_model is None and asset.get("generator")=="Vehicle Forge" and isinstance(source,dict):
        source_model=source.get("sourceModel")
    add("model",source_model,"Imported / GTA V model")
    for tag,obj in [("asset",asset),("document",doc)]+[(tag+str(i),item) for tag in ("scenes","nodes") for i,item in enumerate(doc.get(tag,[]))]:
        extract(obj.get("extras"),tag+".extras")
        for key,data in obj.get("extensions",{}).items():
            if "vehicle" in key.lower() or "metadata" in key.lower():extract(data,tag+"."+key)
    description=values.get("description","")
    for line in re.split(r"[\n;,]|(?=\b(?:manufacturer|make|model year|model|trim|variant)\s*[:=])",description,flags=re.I):
        match=re.fullmatch(r"\s*(manufacturer|make|model year|model|trim|variant)\s*[:=]\s*([^:;]{1,80})",line,re.I)
        if match:extract({match[1]:match[2]},"description")
    extra=asset.get("extras",{})
    extra=extra if isinstance(extra,dict) else {}
    title=extra.get("title")
    if not isinstance(title,str) or not title.strip():
        title=next((v.get("name") for v in doc.get("scenes",[]) if isinstance(v.get("name"),str) and len(v["name"].split())>1),None)
    label=values.get("name") or title or Path(src).stem
    label=compact(re.sub(r"[_]+"," ",label))
    label=re.sub(r"^(?:free|download|3d model)\s+","",label,flags=re.I)
    reason="Inferred / "+("source title" if title else "filename")
    if not values.get("modelName"):
        make=values.get("manufacturer")
        if not make and len(label.split())>=2 and not label.split()[0].isdigit():
            make=label.split()[0]
            add("manufacturer",make.capitalize() if make.islower() else make,reason)
        if make:label=model_label(label,make)
        add("modelName",label.capitalize() if label.islower() else label,reason)
    add("name",full_name(values),"Inferred / vehicle fields")
    if "model" not in values:
        values["model"]=values.get("name") or Path(src).stem
        provenance["model"]="Inferred / display name"
    values["model"]=import_model_id(values["model"])
    return values,provenance

def migrate(p):
    for k in ("modelYear","variant","modelName"):p.setdefault(k,"")
    if not p["modelName"]:
        p["modelName"]=model_label(p["name"],p["manufacturer"])
    origins=p.setdefault("identityOrigins",{})
    # Earlier GTA imports overwrote the inferred ID with the raw YFT name.
    # Only migrate a demonstrably automatic invalid ID. Never edit the file here.
    model=p.get("model")
    origin=origins.get("model")
    gta=p.get("gta5")
    if isinstance(gta,dict):
        automatic=(model==gta.get("sourceModel") and origin in
                   (None,"Inferred / display name","Imported / GTA V model"))
    else:
        automatic=origin=="Inferred / display name"
    if automatic and isinstance(model,str) and not valid_model_id(model):
        p["model"]=import_model_id(model)
        origins["model"]="Generated / source ID"

