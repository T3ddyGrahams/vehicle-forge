"""Short local explanations for the active editor. No project changes."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QLabel, QLineEdit, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)
from project_sections import BY_PAGE, Page
from design import M, S, L

# Use the same short definitions in tooltips and in contextual help.
TERMS = {
    "Donor vehicle": "The original in-game vehicle that supplies the skeleton, joints and compatible parts. The imported body keeps its own identity.",
    "Wheel anchor": "The centre of the hub. Wheel rotation, steering and the fit to the donor all use this point.",
    "Pivot": "A point a part turns around, such as a door hinge. Moving it changes the path of the whole part.",
    "Native attachment": "A connection to a joint in the game's vehicle skeleton. It lets a part follow the motion of the car.",
    "Collision": "The shapes the game uses for contact with roads, objects and other vehicles. They can differ from the visible body.",
    "Deformation": "The way a surface bends or dents after an impact. What moves depends on the donor and the compiled parts.",
    "LOD": "Level of detail. The game switches to simpler meshes with distance. Source shows the imported model. Fitted views estimate the compiled result.",
    "Material assignment": "The link between a surface and its finish. Editing a shared material affects every part using that material.",
    "Shader": "The program that combines textures, surface settings and lighting to draw a material.",
    "Normal map": "A texture that changes how a surface catches light to suggest fine relief without adding geometry.",
    "Specular map": "A texture that controls highlights or reflections. The exact channel depends on the source shader.",
    "Roughness": "Low values give sharp reflections. High values spread the same highlights over a wider area.",
    "Metallic": "How much the surface behaves like exposed metal. Paint over metal can still be a non-metallic coating.",
    "Emission": "Light visible on the surface itself. Projected beams light up the road and have their own settings.",
    "Tint": "Colour and transparency of the glass. Check both the outside reflection and the view through the window.",
    "Handling": "The physical driving profile, including grip, acceleration and braking. Changing engine sound does not tune these forces.",
    "Engine sound": "The sound profile requested in game. A synthesized preview is separate from the original game recordings.",
    "Runner": "The local program that starts the game. Install the vehicle in the runner you plan to use.",
    "Compile": "Build game resources from the project. Compile only leaves the installed vehicles unchanged.",
    "Internal ID": "The game identifies installations by this ID. Change it to create a separate vehicle.",
    "Preview": "An offline estimate. The game controls final lighting, animation, physics and switching between levels of detail.",
}
TOPICS = {
    Page.OVERVIEW: ("Internal ID", "Donor vehicle", "Preview"),
    Page.IMPORT: ("LOD", "Material assignment", "Preview"),
    Page.MATERIALS: ("Material assignment", "Shader", "Normal map", "Specular map", "Roughness", "Metallic", "Emission"),
    Page.LIGHTING: ("Emission", "Native attachment", "Material assignment", "Preview"),
    Page.WHEELS: ("Wheel anchor", "Native attachment", "Donor vehicle"),
    Page.INTERIOR: ("Pivot", "Native attachment", "Preview"),
    Page.ANIMATIONS: ("Pivot", "Native attachment", "Collision"),
    Page.GLASS: ("Tint", "Native attachment", "Deformation"),
    Page.DAMAGE: ("Collision", "Deformation", "Native attachment"),
    Page.HANDLING: ("Handling", "Wheel anchor", "Collision"),
    Page.ENGINE: ("Engine sound", "Handling", "Preview"),
    Page.DONOR: ("Donor vehicle", "Wheel anchor", "Native attachment", "Collision"),
    Page.BUILD: ("Runner", "Compile", "Internal ID", "LOD"),
}


def tip(key):
    return key + " · " + TERMS[key]


class EditorHelp(QDialog):
    def __init__(self, host):
        super().__init__(host)
        self.setWindowTitle("Editor help")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        root = QVBoxLayout(self)
        root.setContentsMargins(L, M, L, M)
        root.setSpacing(S)
        self.title = QLabel()
        self.title.setObjectName("head")
        root.addWidget(self.title)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("Search all editor terms…")
        self.search.setAccessibleName("Search all editor terms")
        root.addWidget(self.search)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        root.addWidget(self.area, 1)
        self.content = QWidget()
        self.area.setWidget(self.content)
        self.list = QVBoxLayout(self.content)
        self.list.setContentsMargins(0, M, M, 0)
        self.list.setSpacing(S)
        self.empty = QLabel("No match. Try a different term.")
        self.empty.setWordWrap(True)
        root.addWidget(self.empty)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        close.setAutoDefault(False)
        root.addWidget(close, 0, Qt.AlignRight)
        self.entries = {}
        for name, body in TERMS.items():
            entry = QWidget()
            layout = QVBoxLayout(entry)
            layout.setContentsMargins(0, 0, 0, S)
            layout.setSpacing(3)
            caption = QLabel(name)
            caption.setObjectName("eyebrow")
            layout.addWidget(caption)
            note = QLabel(body)
            note.setWordWrap(True)
            note.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
            layout.addWidget(note)
            self.entries[name] = entry
        self.list.addStretch()
        self.search.textChanged.connect(self.filter)
        self.resize(min(432, host.width()-32), min(535, host.height()-48))

    def focus_page(self, page):
        self.page = page
        self.title.setText(BY_PAGE[page].label if page in BY_PAGE else "Vehicle Forge Studio")
        first = TOPICS.get(page, ("Runner", "Donor vehicle", "Compile"))
        for index, name in enumerate(dict.fromkeys((*first, *sorted(TERMS)))):
            self.list.insertWidget(index, self.entries[name])
        self.filter()

    def filter(self):
        words = self.search.text().lower().split()
        found = False
        for key, entry in self.entries.items():
            match = all(word in tip(key).lower() for word in words)
            entry.setVisible(match)
            found |= match
        self.empty.setVisible(not found)
        self.area.verticalScrollBar().setValue(0)


def show_help(host):
    if not hasattr(host, "term_help"):
        host.term_help = EditorHelp(host)
    dialog = host.term_help
    dialog.search.clear()
    dialog.focus_page(host.active_section if host.stack.currentIndex()==0 else None)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    dialog.search.setFocus()
