"""Connect both import paths and the Studio undo stack to the shared matcher."""
from concurrent.futures import CancelledError
from copy import deepcopy

from activity import read_task
from donor_display import concise
from donor_inventory import Cancelled
from donor_matching import compare,on_import,reviewed
from donor_profiles import requested_wheels
import project


CONFIG=("donor","apply_seat_anchors","cabin","retain_donor_windows","panels")
FIT=("omit_visuals","private_handling_info")
TOP=("template","donorSelection","donorPending")


def fields(p,keys):
    return {k:deepcopy(p[k]) for k in keys if k in p}


def state(p):
    return fields(p,TOP),fields(p["config"],CONFIG),fields(p["fit"],FIT)


def restore(ui,snapshot):
    """Only restore what donor selection owns. Leave later identity and material edits alone."""
    for target,values,names in ((ui.p,snapshot[0],TOP),(ui.p["config"],snapshot[1],CONFIG),
                                (ui.p["fit"],snapshot[2],FIT)):
        for name in names:
            if name in values:
                target[name]=deepcopy(values[name])
            else:
                target.pop(name,None)
    ui.view.edit_config=ui.p["config"]
    ui.load_donor(clear=False)
    ui.hierarchy(ui.doc,ui.view.rows)
    ui.preview()
    ui.update_status()


def apply(ui,chosen):
    before,after=state(ui.p),state(chosen)
    if before==after:
        return
    try:
        restore(ui,after)
    except Exception:
        restore(ui,before)
        raise
    ui.edits.append(("donor",before,after))
    ui.redos.clear()
    ui.say("Selected "+ui.p["template"]+". Save and compile to update the vehicle.")


def caption(p):
    info=reviewed(p)
    pending=p.get("donorPending")
    if pending:
        return "Review donor selection\n"+str(pending)
    if info is None:
        return "Manual donor\n"+p["template"].replace("_"," ").title()+"\nRecalculate to compare donors."
    if info["id"]!=p["template"] or info.get("wheelMode")!=requested_wheels(p["config"]):
        return "Settings changed\nRecalculate to check the fit."
    mode="Automatic" if info["mode"]=="auto" else "Manual"
    return mode+"\n"+concise(info,alternatives=False)


def initial(ui,p,doc,data):
    if not project.has_index(project.HOME):
        return dict(p,donorPending="Set up the original game files, then recalculate the donor fit.")
    try:
        result,applied=read_task(ui,"Comparing original donors",
            lambda **kw:on_import(p,doc,data,**kw),progressive=True)
        if applied is None:
            return dict(p,donorPending=result.advice())
        ui.say("Automatic donor fit   "+concise(applied["donorSelection"]),"success")
        return applied
    except (CancelledError,Cancelled):
        return dict(p,donorPending="Comparison cancelled. Recalculate to finish donor selection.")
    except (OSError,ValueError,TypeError,KeyError,IndexError) as exc:
        ui.say("Donor preparation   "+str(exc),"warning")
        return dict(p,donorPending="Check the original resources and source settings, then recalculate. "+str(exc))


def select(ui,*,automatic=False,layer=None):
    if not ui.p:
        ui.activity.report("Open an imported model to compare native donors.")
        return False
    if ui.proc or getattr(ui,"reading",False):
        ui.activity.report("Wait for the current operation to finish.")
        return False
    from donor_dialog import ComparisonDialog
    try:
        ui.sync()
        data=ui.data
        doc=ui.material_editor.original
        p=deepcopy(ui.p)
        def run(**kw):
            return compare(p,doc,data,focus=() if automatic else (p["template"],),**kw)
        result=read_task(ui,"Comparing native donors",run,progressive=True)
        if ui.p!=p or ui.data is not data or ui.material_editor.original is not doc:
            raise ValueError("The source changed during comparison. Recalculate the fit.")
        if automatic and result.best and not p["fit"].get("omit_visuals"):
            chosen=read_task(ui,"Verifying the recommended donor",result.choose,progressive=True)
        else:
            if layer:
                from PySide6.QtCore import QTimer
                dialog=ComparisonDialog(ui,result,focus=p["template"])
                def inspect_layer():
                    if dialog.key==p["template"] and dialog.geometry.load.isEnabled():
                        dialog.warning(layer,None)
                    else:
                        dialog.activity.report("No measured overlay for the current donor. Check its compatibility.")
                QTimer.singleShot(0,dialog,inspect_layer)
            else:
                dialog=ComparisonDialog(ui,result)
            try:
                if not dialog.exec():
                    if dialog.route:
                        page,selected=dialog.route
                        ui.navigate(page)
                        ui.view.selection=selected
                        ui.view.update()
                    return False
                chosen=dialog.selection
            finally:
                dialog.deleteLater()
        if chosen is None:
            return False
        if ui.p!=p or ui.data is not data:
            raise ValueError("The current project changed. Compare the updated model again.")
        apply(ui,chosen)
        return True
    except (CancelledError,Cancelled):
        ui.activity.report("Comparison cancelled. Current vehicle unchanged.")
    except (OSError,ValueError,TypeError,KeyError,IndexError) as exc:
        ui.activity.failed("Donor comparison unavailable",exc,
            ui.runner_dialog if not project.has_index(project.HOME) else lambda:select(ui),
            "Runner setup" if not project.has_index(project.HOME) else "Recalculate")
    return False
