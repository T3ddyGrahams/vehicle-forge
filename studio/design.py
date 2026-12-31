"""Studio's shared palette, type and logical pixels. Qt owns display scaling."""
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QIcon, QFont, QColor, QPainter, QPixmap, QPalette, QPainterPath, QPen
from vehicle_runtime import platform_support
from PySide6.QtWidgets import (QApplication, QStyle, QToolButton, QVBoxLayout, QWidget,
                               QProxyStyle, QSizePolicy)

# Tokens are in logical pixels and points. One palette feeds native controls,
# the stylesheet, the tree delegates and on-canvas editing tools.
XS, S, M, L, XL, CONTROL, LARGE, HERO = 4, 8, 12, 16, 24, 32, 48, 64
ICON, RADIUS, LINE = 20, XS, 1
COLORS = dict(
    canvas="#131518", surface="#1a1d21", raised="#262a30", hover="#343b43",
    input="#171a1f", rail="#191c20", line="#353b41", border="#535c66",
    edge="#78828d", ink="#f2f4f6", muted="#bdc5ce", dim="#939da8", ghost="#858d98",
    accent="#65ead2", active="#99f6e5", down="#3ccab0", selected="#1e4542",
    text_select="#22675f", dark="#082d29", success="#62e6a3", warning="#ffb5a9",
    issue="#ffce80", error="#ff9488", info="#98c9ff", knob="#f5f7f9", track="#525963",
)
TYPE = dict(note=9, body=10, section=12, title=17)


# Segoe MDL2 glyphs are private-use characters. Prefer desktop theme icons
# elsewhere, with Qt's built-in icons for minimal and headless installs.
DESKTOP_ICONS = {
    0xe80f: ("go-home", QStyle.SP_DirHomeIcon),
    0xf158: ("applications-graphics", QStyle.SP_FileDialogContentsView),
    0xe790: ("applications-paint", QStyle.SP_FileDialogDetailedView),
    0xe74c: ("applications-engineering", QStyle.SP_FileDialogListView),
    0xe77b: ("avatar-default", QStyle.SP_ComputerIcon),
    0xe8a9: ("view-list-tree", QStyle.SP_FileDialogToParent),
    0xe81e: ("view-grid", QStyle.SP_FileDialogInfoView),
    0xe706: ("display-brightness", QStyle.SP_DesktopIcon),
    0xe710: ("document-new", QStyle.SP_FileIcon),
    0xe8e5: ("document-open", QStyle.SP_DialogOpenButton),
    0xe74e: ("document-save", QStyle.SP_DialogSaveButton),
    0xe8b5: ("document-import", QStyle.SP_DirOpenIcon),
    0xe804: ("applications-games", QStyle.SP_DriveHDIcon),
    0xe9d9: ("dialog-information", QStyle.SP_MessageBoxInformation),
    0xe7a7: ("edit-undo", QStyle.SP_ArrowBack),
    0xe7a6: ("edit-redo", QStyle.SP_ArrowForward),
    0xe945: ("preferences-system", QStyle.SP_BrowserReload),
    0xe73e: ("emblem-default", QStyle.SP_DialogOkButton),
    0xe90f: ("system-run", QStyle.SP_CommandLink),
    0xe896: ("system-software-install", QStyle.SP_ArrowDown),
    0xe767: ("audio-volume-high", QStyle.SP_MediaVolume),
    0xe768: ("media-playback-start", QStyle.SP_MediaPlay),
    0xe70d: ("pan-down", QStyle.SP_ArrowDown),
    0xe82d: ("help-browser", QStyle.SP_DialogHelpButton),
    0xe713: ("preferences-system", QStyle.SP_ComputerIcon),
    0xe72a: ("go-next", QStyle.SP_ArrowForward),
    0xe7b8: ("folder", QStyle.SP_DirIcon),
    0xe777: ("document-revert", QStyle.SP_DialogResetButton),
}

_GLYPHS = {
    0xe80f:"home", 0xf158:"components", 0xe790:"materials", 0xe74c:"damage",
    0xe77b:"interior", 0xe8a9:"donor", 0xe81e:"glass", 0xe706:"lighting",
    0xe710:"new", 0xe8e5:"open", 0xe74e:"save", 0xe8b5:"import", 0xe804:"wheels",
    0xe9d9:"physics", 0xe7a7:"undo", 0xe7a6:"redo", 0xe945:"reset", 0xe73e:"check",
    0xe90f:"build", 0xe896:"cube", 0xe767:"sound", 0xe768:"play", 0xe70d:"chevron-down",
    0xe713:"settings", 0xe72a:"chevron-right", 0xe7b8:"folder", 0xe777:"reset",
}


def icon(code, col=COLORS["ink"], size=ICON):
    """Use one stroke family at all display scales. Keep platform fallbacks."""
    name = code if isinstance(code,str) else _GLYPHS.get(code)
    if name:
        try:
            from studio_icons import line_icon
        except ModuleNotFoundError as e:
            if e.name!="studio_icons":
                raise
        else:
            result = line_icon(name, col, size)
            if result is not None:
                return result
    if isinstance(code,str):
        code=next((k for k,v in _GLYPHS.items() if v==code),0xe81e)
    if not platform_support.IS_WINDOWS:
        name, fallback = DESKTOP_ICONS.get(code, ("text-x-generic", QStyle.SP_FileIcon))
        return QIcon.fromTheme(name, QApplication.style().standardIcon(fallback))
    result = QIcon()
    for size in (16, ICON, 24, 32, 40, 48, 64):
        pix = QPixmap(size, size)
        pix.fill(Qt.transparent)
        font = QFont("Segoe MDL2 Assets")
        font.setPixelSize(round(size * .82))
        with QPainter(pix) as painter:
            painter.setRenderHint(QPainter.TextAntialiasing)
            painter.setPen(QColor(col))
            painter.setFont(font)
            painter.drawText(pix.rect(), Qt.AlignCenter, chr(code))
        result.addPixmap(pix)
    return result


def disclosure(parent, title, expanded=False):
    """Return a content layout with a keyboard accessible disclosure header."""
    toggle = QToolButton()
    toggle.setText(title)
    toggle.setAccessibleName(title.replace("&&","&"))
    toggle.setToolTip("Show or hide "+title.lower().replace("&&","&"))
    toggle.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    toggle.setCheckable(True)
    toggle.setObjectName("disclosure")
    parent.addWidget(toggle)
    content = QWidget()
    layout = QVBoxLayout(content)
    layout.setContentsMargins(0, 0, 0, S)
    layout.setSpacing(S)
    parent.addWidget(content)

    def update(opened):
        toggle.setArrowType(Qt.DownArrow if opened else Qt.RightArrow)
        content.setVisible(opened)
    toggle.toggled.connect(update)
    toggle.setChecked(expanded)
    update(expanded)
    return layout


class StudioStyle(QProxyStyle):
    """Keep Fusion's keyboard, text and high-DPI behaviour with legible marks."""
    _arrows = {
        QStyle.PE_IndicatorArrowDown: 0, QStyle.PE_IndicatorSpinDown: 0,
        QStyle.PE_IndicatorArrowUp: 180, QStyle.PE_IndicatorSpinUp: 180,
        QStyle.PE_IndicatorArrowLeft: 90, QStyle.PE_IndicatorArrowRight: -90,
    }

    def __init__(self):
        super().__init__("Fusion")

    def drawPrimitive(self, element, opt, painter, widget=None):
        state = opt.state
        enabled = state & QStyle.State_Enabled
        if element in (QStyle.PE_IndicatorCheckBox,QStyle.PE_IndicatorItemViewItemCheck):
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            r=QRectF(opt.rect)
            size=min(17.,r.width()-1.,r.height()-1.)
            painter.translate(r.center())
            painter.scale(size/16,size/16)
            on=state & (QStyle.State_On|QStyle.State_NoChange)
            focus=state & (QStyle.State_MouseOver|QStyle.State_HasFocus)
            border="dim" if not enabled else "accent" if on or focus else "muted"
            painter.setPen(QPen(QColor(COLORS[border]),1.2))
            painter.setBrush(QColor(COLORS[border if on else "input"]))
            painter.drawRoundedRect(QRectF(-7.3,-7.3,14.6,14.6),2.6,2.6)
            if on:
                painter.setPen(QPen(QColor(COLORS["dark"]),2.,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
                path=QPainterPath()
                if state & QStyle.State_NoChange:
                    path.moveTo(-3.7,0)
                    path.lineTo(3.7,0)
                else:
                    path.moveTo(-3.8,.0)
                    path.lineTo(-1.1,2.8)
                    path.lineTo(4.,-3.)
                painter.drawPath(path)
            painter.restore()
        elif element in self._arrows:
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            painter.translate(QRectF(opt.rect).center())
            painter.rotate(self._arrows[element])
            length=min(3.9,min(opt.rect.width(), opt.rect.height())*.30)
            painter.setPen(QPen(QColor(COLORS["ink" if enabled else "dim"]),1.35,
                                Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            path=QPainterPath()
            path.moveTo(-length,-length*.48)
            path.lineTo(0.,length*.48)
            path.lineTo(length,-length*.48)
            painter.drawPath(path)
            painter.restore()
        else:
            super().drawPrimitive(element,opt,painter,widget)

    def pixelMetric(self, metric, option=None, widget=None):
        if metric in (QStyle.PM_IndicatorWidth,QStyle.PM_IndicatorHeight):
            return 17
        return super().pixelMetric(metric,option,widget)


def install_theme(app):
    """Keep native pop-ups, menus and editor widgets on the same theme."""
    app.setStyle(StudioStyle())
    palette=app.palette()
    for role, token in (
        (QPalette.Window,"surface"),(QPalette.WindowText,"ink"),(QPalette.Text,"ink"),
        (QPalette.Button,"raised"),(QPalette.ButtonText,"ink"),(QPalette.Base,"input"),
        (QPalette.PlaceholderText,"dim"),(QPalette.Highlight,"selected"),
        (QPalette.HighlightedText,"ink"),(QPalette.AlternateBase,"canvas"),
        (QPalette.Link,"accent"),(QPalette.LinkVisited,"muted"),(QPalette.BrightText,"ink"),
        (QPalette.ToolTipBase,"raised"),(QPalette.ToolTipText,"ink"),
        (QPalette.Dark,"canvas"),(QPalette.Light,"border"),(QPalette.Mid,"line")
    ):
        palette.setColor(role,QColor(COLORS[token]))
    for role in (QPalette.Text,QPalette.ButtonText,QPalette.WindowText):
        palette.setColor(QPalette.Disabled,role,QColor(COLORS["dim"]))
    app.setPalette(palette)
    app.setFont(QFont("Segoe UI",TYPE["body"]))
    app.setStyleSheet(THEME)


THEME = """
QWidget {
 background:%(surface)s; color:%(ink)s; font:%(body)dpt "Segoe UI";
 selection-background-color:%(text_select)s; selection-color:%(ink)s
}
QLabel, QCheckBox, QRadioButton, QSlider {background:transparent}
QMenuBar,QMenuBar::item,QToolBar,QStatusBar,QWidget#rail,QListWidget#nav {background:%(rail)s}
QMenuBar {padding:2px 6px; border-bottom:1px solid %(line)s}
QMenuBar::item {padding:5px 11px; border-radius:3px}
QMenu {padding:5px; background:%(raised)s; border:1px solid %(border)s}
QMenu::item {padding:6px 26px 6px 24px; border-radius:3px}
QMenu::separator {margin:4px 8px; height:1px; background:%(border)s}
QMenu::item:selected,QMenuBar::item:selected,QComboBox QAbstractItemView::item:selected {
 background:%(selected)s; color:%(ink)s
}
QMenu::item:disabled,QMenuBar::item:disabled {color:%(dim)s}
QToolBar {spacing:4px; padding:6px 8px; border:0; border-bottom:1px solid %(border)s}
QToolBar::separator {background:%(border)s; width:1px; margin:4px 6px}
QPushButton, QToolButton {
 background:%(raised)s; border:1px solid %(border)s; border-radius:%(radius)dpx;
 min-height:20px; padding:4px 9px
}
QToolButton,QPushButton#ghost {background:transparent; border-color:transparent; padding:4px 6px}
QToolBar QToolButton {font-weight:500; padding:5px 9px; min-width:16px}
QToolButton#launch {border-color:%(edge)s; padding:5px 11px}
QToolButton#disclosure {
 color:%(ink)s; text-align:left; font-weight:600; background:%(raised)s; padding:3px 6px
}
QToolButton#disclosure:checked {background:%(raised)s; color:%(ink)s}
QToolButton#resetField, QToolButton#tool {padding:1px; min-width:20px; min-height:20px}
QToolButton#resetField {color:%(muted)s}
QWidget#rail QPushButton {text-align:left; padding:7px 10px}
QPushButton#remove,QLabel#error {color:%(warning)s}
QPushButton#remove:hover {border-color:%(warning)s}
QToolButton:checked,QPushButton:checked {background:%(selected)s; border-color:%(accent)s}
QToolButton:hover,QPushButton:hover,QPushButton#ghost:hover,QToolButton#disclosure:hover {
 background:%(hover)s; border-color:%(edge)s
}
QToolButton:pressed,QPushButton:pressed {background:%(selected)s}
QToolButton#install,QPushButton#primary {
 background:%(accent)s; color:%(dark)s; border:1px solid %(accent)s; font-weight:600
}
QToolButton#install {padding:5px 14px}
QToolButton#install:hover,QPushButton#primary:hover {background:%(active)s}
QToolButton#install:pressed,QPushButton#primary:pressed {background:%(down)s}
QWidget:disabled {color:%(dim)s}
QToolButton#install:disabled,QPushButton#primary:disabled,QPushButton:disabled {
 background:%(surface)s; color:%(dim)s; border-color:%(line)s
}
QLabel#success {color:%(success)s; font-weight:600}
QLabel#brand,QLabel#eyebrow {color:%(accent)s; font-weight:600}
QLabel#muted {color:%(muted)s; font-size:%(note)dpt}
QLabel#head {font:600 %(section)dpt "Segoe UI"}
QLabel#hero {font:600 %(title)dpt "Segoe UI"}
QLabel#panelTitle {font:600 11pt "Segoe UI"}
QWidget#masthead,QFrame#viewControls,QWidget#viewBar {background:%(rail)s}
QWidget#viewBar,QFrame#panelHeading {border-bottom:1px solid %(line)s}
QFrame#rule {background:%(border)s}
QFrame#voicePreview {background:%(canvas)s; border-radius:4px}
QFrame#voicePreview QLabel,QFrame#voicePreview QCheckBox {background:transparent}
QFrame#voicePreview QScrollArea {border:0}
QFrame#worldBar {background:rgba(20,23,27,242); border:1px solid %(border)s; border-radius:6px}
QFrame#worldBar QWidget,QFrame#panelHeading QLabel,QWidget#masthead QLabel {background:transparent}
QFrame#worldBar QComboBox,QFrame#worldBar QDoubleSpinBox {background:%(input)s}
QToolButton#brandMenu {font:600 12pt "Segoe UI"; padding:1px 9px 1px 2px}
QToolButton#brandMenu::menu-indicator {image:none; width:0}
QToolButton#editSelection {padding:2px 14px 2px 6px}
QToolButton#editSelection::menu-indicator {subcontrol-position:center right; margin-right:4px}
QToolBar QToolButton {font:500 11pt "Segoe UI"; min-height:24px}
QMenuBar::item {font:11pt "Segoe UI"; padding:7px 12px}
QListWidget#nav {font:11pt "Segoe UI"}
QListView#quickRail {background:%(rail)s; border:0; border-right:1px solid %(line)s; padding:0}
QToolButton#sectionTab {background:%(input)s; padding:3px 6px; border:1px solid %(line)s}
QToolButton#sectionTab:hover {background:%(hover)s; border:1px solid %(edge)s}
QToolButton#sectionTab:checked {background:%(selected)s; border:1px solid %(selected)s; color:%(active)s}
QToolButton#sectionTab:focus {border:1px solid %(accent)s}
QComboBox#iconChoice,QComboBox#lod {border-color:transparent; min-height:18px; padding:2px 6px}
QToolBar QLabel#head {font:600 14pt "Segoe UI"; padding:2px}
QToolButton#tool:checked {background:%(selected)s; border-color:%(selected)s}
QToolButton#tool:focus {border-color:%(accent)s}
QToolButton#tool:hover,QComboBox#iconChoice:hover,QComboBox#lod:hover {background:%(hover)s}
QTreeWidget#scene::item {padding:2px 0}
QToolButton::menu-button {border:0;width:16px}
QToolBar QToolButton::menu-button:hover {border-left:1px solid %(edge)s}
QStatusBar QToolButton {padding:2px 6px}
QStatusBar QLabel {font-size:%(body)dpt}
QStatusBar QLabel#projectStats {color:%(ink)s}
QStatusBar QLabel#statusMark {padding:0 0 0 4px}
QStatusBar QLabel#lodCaption {color:%(muted)s; padding-right:0}
QStatusBar QComboBox#lod {font-size:%(body)dpt}
QLineEdit,QComboBox,QSpinBox,QDoubleSpinBox,QPlainTextEdit,QTextEdit {
 background:%(input)s; border:1px solid %(border)s; border-radius:%(radius)dpx;
 min-height:20px; padding:3px 7px
}
QComboBox {padding-right:7px}
QComboBox[assetSearch="true"] {min-height:24px}
QComboBox QAbstractItemView {background:%(raised)s; border:1px solid %(edge)s;
 selection-background-color:%(selected)s; outline:0}
QComboBox QAbstractItemView::item {min-height:25px; padding:1px 5px}
QAbstractSpinBox {padding-right:5px}
QComboBox QLineEdit,QSpinBox QLineEdit,QDoubleSpinBox QLineEdit {
 border:0; padding:0; min-height:0; background:transparent
}
QPlainTextEdit#log {font:%(note)dpt "Consolas"}
QLineEdit:hover,QComboBox:hover,QSpinBox:hover,QDoubleSpinBox:hover {border-color:%(edge)s}
QSpinBox#parameter,QDoubleSpinBox#parameter {padding:2px 3px 2px 5px; min-height:18px}
QTreeWidget,QListWidget,QTableView,QListView,QTreeView {
 border:1px solid transparent; alternate-background-color:%(input)s; gridline-color:%(line)s
}
QTreeWidget::item,QListWidget::item {padding:3px; border-radius:3px}
QTreeWidget#library::item {padding:11px 8px}
QListWidget#nav::item {min-height:20px; padding:4px 8px}
QListWidget::item:hover,QTreeWidget::item:hover,QTableView::item:hover {background:%(raised)s}
QListWidget::item:selected,QTreeWidget::item:selected,QTableView::item:selected {
 background:%(selected)s; color:%(ink)s
}
QHeaderView::section {
 background:%(raised)s; color:%(muted)s; padding:6px 7px; border:0; border-right:1px solid %(line)s
}
QScrollArea,QTabWidget::pane,QStatusBar::item {border:0}
QScrollArea>QWidget>QWidget {background:transparent}
QStatusBar {border-top:1px solid %(border)s; padding:0 6px}
QStatusBar QLabel {padding:2px 5px}
QSplitter::handle {background:%(line)s; width:3px; height:3px}
QSplitter::handle:hover {background:%(accent)s}
QTabBar::tab {padding:6px 9px; color:%(muted)s; border-bottom:2px solid transparent}
QTabBar::tab:selected {border-bottom-color:%(accent)s; color:%(ink)s}
QTabBar::tab:hover {background:%(raised)s}
QProgressBar {border:0; background:%(raised)s; text-align:center; min-height:5px}
QProgressBar::chunk {background:%(text_select)s}
QScrollBar:vertical {width:10px; background:%(surface)s}
QScrollBar:horizontal {height:10px; background:%(surface)s}
QScrollBar::handle {background:%(border)s; min-height:24px; min-width:24px; border-radius:4px}
QScrollBar::handle:hover {background:%(edge)s}
QScrollBar::add-line,QScrollBar::sub-line {height:0; width:0}
QScrollBar::add-page,QScrollBar::sub-page {background:transparent}
QSlider:horizontal {min-height:22px}
QSlider::groove:horizontal {height:5px; border-radius:2px; background:%(track)s}
QSlider::sub-page:horizontal {background:%(accent)s; border-radius:2px}
QSlider::handle:horizontal {
 width:12px; height:12px; margin:-5px 0; border-radius:7px; border:1px solid %(muted)s; background:%(knob)s
}
QSlider::handle:horizontal:hover,QSlider::handle:horizontal:focus {
 background:%(accent)s; border:1px solid %(ink)s
}
QSlider::sub-page:horizontal:disabled,QSlider::handle:horizontal:disabled {background:%(border)s}
QGroupBox {border:0; margin-top:15px; padding-top:10px; font-weight:600}
QGroupBox::title {color:%(ink)s; subcontrol-origin:margin; left:0}
QCheckBox,QRadioButton {spacing:8px; padding:3px 1px; border:1px solid transparent; border-radius:3px}
QCheckBox:hover,QRadioButton:hover {background:%(raised)s}
QToolTip {background:%(raised)s; color:%(ink)s; border:1px solid %(edge)s; padding:5px}
QLineEdit:focus,QComboBox:focus,QPushButton:focus,QToolButton:focus,QDoubleSpinBox:focus,
QSpinBox:focus,QListWidget:focus,QTreeWidget:focus,QPlainTextEdit:focus,QTableView:focus,
QRadioButton:focus,QCheckBox:focus,QToolButton#launch:focus,QToolButton#disclosure:focus {
 border-color:%(accent)s
}
QPushButton#primary:focus,QToolButton#install:focus {border:1px solid %(ink)s}
""" % dict(COLORS, **TYPE, radius=RADIUS)
