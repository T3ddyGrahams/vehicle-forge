"""One donor comparison per source revision. Opening a saved file never changes its selection."""
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

import donor_inventory as inventory
import donor_ranking as rank
import donor_source
import donor_sources
import donor_support
from donor_profiles import FIXED_PROFILES, fingerprint, requested_wheels
import project


def reviewed(p):
    """Treat optional fit notes from project files as display data only."""
    row=p.get("donorSelection")
    if not isinstance(row,dict):
        return None
    if row.get("mode") not in ("manual","auto") or not all(
            isinstance(row.get(k),str) for k in ("name","id","confidence","summary")):
        return None
    score=row.get("score")
    if type(score) not in (int,float) or not 0<=score<=100:
        return None
    others=row.get("alternatives",[])
    if not isinstance(others,list) or not all(
            isinstance(v,dict) and isinstance(v.get("id"),str) for v in others):
        return None
    if not isinstance(row.get("concerns",[]),list) or not isinstance(row.get("results",{}),dict):
        return None
    return row


def description(row):
    make, model = row.get("make"), row.get("name") or row["id"]
    return (make+" "+model) if make and not model.lower().startswith(make.lower()) else model


def silent(*args):
    pass


def running():
    return False


def check(cancelled):
    if cancelled():
        raise inventory.Cancelled("Donor comparison cancelled.")


def change_note(p,key):
    if key != p["template"] and p["fit"].get("omit_visuals"):
        return "Extra parts are specific to the current donor. Its visibility settings will be saved for a return to this donor."
    return ""


def configure(original, key, selection):
    """Park owner-specific visibility without losing it or applying it to different resources."""
    from startup_family import attachment_filters
    candidate = deepcopy(original)
    cfg, fit = candidate["config"],candidate["fit"]
    previous = candidate.get("donorSelection") or {}
    if not isinstance(previous,dict):
        raise ValueError("Invalid donor selection. Review the saved project.")
    stored = deepcopy(previous.get("visibility",{}))
    old = candidate["template"]
    if old!=key:
        if not isinstance(stored,dict):
            raise ValueError("Invalid saved part visibility. Review the optional parts in Donor.")
        omitted = fit.pop("omit_visuals",[])
        if omitted:
            attachment_filters(old,omitted)
            stored[old] = omitted
        else:
            stored.pop(old,None)
        if key in stored:
            restored = stored.pop(key)
            attachment_filters(key,restored)
            fit["omit_visuals"] = restored
    candidate.pop("donorPending",None)
    candidate["template"] = cfg["donor"] = key
    fit["private_handling_info"] = True
    cfg.setdefault("cabin",{"mode":"auto"})
    if key in FIXED_PROFILES:
        cfg.setdefault("apply_seat_anchors",False)
    candidate["donorSelection"] = dict(selection, visibility=stored, id=key,
                                       fingerprint=fingerprint(key), build=donor_sources.VERSION)
    return candidate


def snapshot(row, fit):
    """Save small diagnostics, never the source, contact shapes or native skeleton."""
    details = fit.details
    return dict(id=row["id"], name=description(row), category=row["category"],stage=row["stage"],
                score=fit.score, confidence=fit.confidence, measured=fit.measured, summary=fit.summary,
                strengths=list(fit.strengths), concerns=list(fit.concerns), blocked=list(fit.blocked),
                differences=deepcopy(fit.differences),
                results={k:details[k] for k in ("coverage","nearCoverage","contact","seatErrors",
                         "hingeErrors","signals","switched","glass","inactive","maxGap") if k in details})


@dataclass
class Comparison:
    source: object
    index: object
    rows: dict
    matches: list
    error: str = ""

    @property
    def best(self):
        return rank.recommended(self.matches)

    def get(self,key):
        return next((r for r in self.matches if r.key==key),None)

    def inspect(self,key):
        """Apply the same complete fit check even on alternatives outside the shortlist."""
        result = self.get(key)
        if result is None:
            raise ValueError("Unknown donor. Refresh the comparison.")
        if not result.measured and not result.blocked:
            self.index.check()
            scored = rank.assess(self.source,self.rows[key])
            if not scored.blocked:
                rank.refine(self.source,self.rows[key],scored,self.index)
            self.index.check()
            self.matches[self.matches.index(result)]=scored
            self.matches.sort(key=lambda r:r.order)
            result=scored
        return result

    def choose(self,key=None,*,cancelled=running,progress=silent):
        """Manual choices may accept reviewed, moderate fits. No automatic structural guesses."""
        mode = "manual" if key else "auto"
        if mode=="auto":
            if self.best is None:
                raise ValueError(self.advice())
            key=self.best.key
        check(cancelled)
        match=self.inspect(key)
        row=self.rows[key]
        problems = match.blocked or rank.restrictions(self.source,row)
        if problems:
            raise ValueError(" / ".join(problems))
        if (not match.measured or not inventory.available(row) or row["build"]!=donor_sources.VERSION
                or self.source.facts["wheelMode"] not in donor_support.wheel_modes(key)):
            raise ValueError("No current compiler evidence for this donor and wheel mode.")
        facts = self.source.facts
        record=snapshot(row,match)
        record.update(mode=mode, sourceClass=deepcopy(facts["classification"]),
                      wheelMode=facts["wheelMode"], dimensions=deepcopy(facts["dimensions"]),
                      metres=facts["metres"], alternatives=[
                          snapshot(self.rows[r.key],r) for r in self.matches
                          if r.key!=key and r.measured and not r.blocked][:3])
        p=configure(self.source.project,key,record)
        check(cancelled)
        self.index.check()
        progress("Preparing "+description(row),1,2)
        paths=project.native_build_inputs(key)
        if Path(paths["archive"]) != self.index.archive:
            raise ValueError("The original game changed during preparation. Refresh the comparison.")
        check(cancelled)
        progress("Verifying project settings",2,2)
        project.validate(p,source_only=True)
        self.index.check()
        check(cancelled)
        return p

    def advice(self):
        if self.error:
            return self.error
        if not self.matches or self.matches[0].blocked:
            return "No compatible donor. Compare the source axles, panels and seats with the donor list."
        m=self.matches[0]
        msg=next(iter(m.concerns),"Review wheel and cabin alignment before confirming.")
        return f"Review {description(self.rows[m.key])} ({m.confidence}, {m.score:.0f}%). "+msg


def compare(p,doc,data,*,progress=silent,cancelled=running,reader=None,depth=5,focus=()):
    """Scan all rows, including unsupported ones. Missing source cues never qualify a default."""
    check(cancelled)
    progress("Checking original vehicle definitions",0,0)
    index=reader or inventory.Inventory()
    index.check()
    def notify(n,total,row):
        if n==1 or n%8==0 or n==total:
            progress("Measuring donors",n,total)
    rows=index.scan(progress=notify,cancelled=cancelled,priority=(*focus,p["template"]))
    check(cancelled)
    progress("Measuring source geometry",0,0)
    try:
        source=donor_source.source(deepcopy(p),doc,data)
    except (ValueError, KeyError, IndexError, OSError) as exc:
        msg=str(exc) or "No usable source geometry. Run import checks first."
        matches=[rank.Match(k,blocked=[v.get("reason") or msg]) for k,v in rows.items()]
        return Comparison(None,index,rows,matches,error=msg)

    def trials(i,n,key):
        progress("Fitting "+description(rows[key]),i,n)
    matches=rank.ranking(source,rows,index,progress=trials,cancelled=cancelled,
                         extra=tuple(focus),depth=depth)
    check(cancelled)
    index.check()
    return Comparison(source,index,rows,matches)


def on_import(p,doc,data,*,progress=silent,cancelled=running):
    comparison=compare(p,doc,data,progress=progress,cancelled=cancelled)
    applied=comparison.choose(progress=progress,cancelled=cancelled) if comparison.best else None
    return comparison,applied
