"""First launch: choose storage, then prepare a runner if desired."""
from pathlib import Path
import sys
from PySide6.QtWidgets import QWizard, QWizardPage, QVBoxLayout, QLabel, QPushButton, QCheckBox
from project import HOME, workspace_paths
from vehicle_runtime import platform_support


def setup(window):
    wizard=QWizard(window)
    wizard.setWizardStyle(QWizard.ModernStyle)
    wizard.setWindowTitle("Vehicle Forge | Local setup")
    wizard.setMinimumSize(620,380)
    wizard.setButtonText(QWizard.CancelButton,"Skip setup")

    def page(title, description):
        screen=QWizardPage()
        screen.setTitle(title)
        layout=QVBoxLayout(screen)
        body=QLabel(description)
        body.setWordWrap(True)
        layout.addWidget(body)
        wizard.addPage(screen)
        return layout

    storage=page("Choose your workspace",
                 "Choose where Studio stores projects, compiled vehicles, prepared resources and logs. Select a dedicated local folder or keep the default.")
    location_label=QLabel()
    location_label.setWordWrap(True)

    def update_location():
        try:
            location_label.setText(str(workspace_paths.location(HOME)))
        except (OSError,ValueError,TypeError,KeyError):
            location_label.setText("Workspace unavailable. Open Settings to reconnect or reset it.")

    def choose_workspace():
        window.settings_dialog()
        update_location()
    update_location()
    workspace_button=QPushButton("Choose workspace…")
    workspace_button.clicked.connect(choose_workspace)
    storage.addWidget(location_label)
    storage.addWidget(workspace_button)
    guide=QPushButton("Quick Start Guide")
    guide.clicked.connect(window.guide)
    storage.addWidget(guide)
    storage.addStretch()

    if platform_support.IS_WINDOWS:
        native=page("Prepare your runner",
                    "The Runner Setup Wizard guides you through selecting your runner and original game files, then prepares Vise Forge and the compact modded game environment. You can also finish now and create vehicles offline.")
        control=QPushButton("Open Runner Setup Wizard")

        def configure():
            if window.runner_dialog():
                wizard.accept()
        control.clicked.connect(configure)
        native.addWidget(control)
    else:
        native=page("Create vehicles offline",
                    "You can edit projects, prepare resources and compile packages here. Runner setup and game launch require Windows.")
    example=QCheckBox("Open the Kiri '86 example when finished")
    native.addWidget(example)
    native.addStretch()
    result=wizard.exec()
    window.prefs.setValue("setupCompleted",True)
    if result==QWizard.Accepted and example.isChecked():
        root=Path(getattr(sys,"_MEIPASS",Path(__file__).resolve().parents[1]))
        window.open(root/"examples/kiri86/kiri86.vehicle")
