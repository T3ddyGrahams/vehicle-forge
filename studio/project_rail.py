"""Responsive project navigation with non-interactive section captions."""
from PySide6.QtCore import Qt, QSize, QEvent
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QListWidget, QListView, QToolTip,
    QListWidgetItem, QStyleOptionViewItem, QStyledItemDelegate, QTabWidget, QStyle, QTreeWidget)
from design import COLORS, ICON, S, XS, TYPE, icon
from project_sections import HEADERS, SECTIONS


class InspectorTabs(QTabWidget):
    """Ctrl+Tab advances the visible categories, including shared inspectors."""

    def __init__(self, nav):
        super().__init__()
        self.nav = nav
        self.tabBar().hide()

    def keyPressEvent(self, event):
        if event.modifiers() & Qt.ControlModifier and event.key() in (Qt.Key_Tab, Qt.Key_Backtab):
            reverse = event.key() == Qt.Key_Backtab or event.modifiers() & Qt.ShiftModifier
            self.nav.setCurrentRow((self.nav.currentRow() + (-1 if reverse else 1)) % self.nav.count())
            event.accept()
            return
        super().keyPressEvent(event)


class WorkspaceRow(QStyledItemDelegate):
    """Match the visible hit area to the selection at each display density."""
    def sizeHint(self, option, index):
        return QSize(24 if isinstance(self.parent(),CompactRail) else 100,self.parent().row_height)

    def paint(self,painter,option,index):
        painter.save()
        row=option.rect.adjusted(1,1,-1,-1)
        active=bool(option.state & QStyle.State_Selected)
        hover=bool(option.state & QStyle.State_MouseOver)
        focus=bool(option.state & QStyle.State_HasFocus)
        if active or hover or focus:
            painter.setBrush(QColor(COLORS["selected" if active else "hover"]))
            painter.setPen(QColor(COLORS["accent"]) if focus else Qt.NoPen)
            painter.drawRoundedRect(row.adjusted(1,0,-1,-1),4,4)
        size=min(20,row.height()-2)
        if isinstance(self.parent(),CompactRail):
            index.data(Qt.DecorationRole).paint(painter,row.center().x()-size//2+1,
                                                row.center().y()-size//2+1,size,size)
            painter.restore()
            return
        index.data(Qt.DecorationRole).paint(painter,row.left()+12,row.center().y()-size//2+1,size,size)
        font=QFont(option.font)
        font.setWeight(QFont.DemiBold if active else QFont.Normal)
        painter.setFont(font)
        painter.setPen(QColor(COLORS["ink"]))
        rect=row.adjusted(45,0,-5,0)
        painter.drawText(rect,Qt.AlignVCenter|Qt.AlignLeft,
                         painter.fontMetrics().elidedText(index.data().strip(),Qt.ElideRight,rect.width()))
        painter.restore()


class CompactRail(QListView):
    """Expose the same translated destinations when there is no room for labels."""
    row_height = 30

    def __init__(self, picker, open_row):
        super().__init__()
        self.setAccessibleName("Vehicle editor sections")
        self.setModel(picker.model())
        self.setItemDelegate(WorkspaceRow(self))
        self.setMouseTracking(True)
        self.setFixedWidth(40)
        self.setMinimumHeight(0)
        self.setObjectName("quickRail")
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.clicked.connect(lambda index: open_row(index.row()))
        self.hide()

    def select(self, row):
        self.setCurrentIndex(self.model().index(row, 0))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        height=min(38,max(24,self.viewport().height()//self.model().rowCount()))
        if height!=self.row_height:
            self.row_height=height
            self.scheduleDelayedItemsLayout()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return,Qt.Key_Enter,Qt.Key_Space):
            if self.currentIndex().isValid():
                self.clicked.emit(self.currentIndex())
            event.accept()
            return
        super().keyPressEvent(event)

    def viewportEvent(self, event):
        if event.type()==QEvent.ToolTip:
            index=self.indexAt(event.pos())
            if index.isValid():
                QToolTip.showText(event.globalPos(),index.data(),self.viewport(),self.visualRect(index))
                return True
        return super().viewportEvent(event)


class ProjectRail(QListWidget):
    row_height=32

    def resizeEvent(self, event):
        super().resizeEvent(event)
        height=min(34,max(self.fontMetrics().height()+4,
                          self.viewport().height()//len(SECTIONS)))
        if height!=self.row_height:
            self.row_height=height
            self.scheduleDelayedItemsLayout()


class MeshRow(QStyledItemDelegate):
    """Only preview visibility uses eyes. Export choices retain check marks."""
    def initStyleOption(self,opt,index):
        super().initStyleOption(opt,index)
        key=index.data(Qt.UserRole)
        if key and key[0]=="mesh":
            opt.features &= ~QStyleOptionViewItem.HasCheckIndicator

    def sizeHint(self,option,index):
        size=super().sizeHint(option,index)
        size.setHeight(max(size.height(),23))
        return size

    def paint(self,painter,option,index):
        key=index.data(Qt.UserRole)
        if not key or key[0]!="mesh":
            return super().paint(painter,option,index)
        opt=QStyleOptionViewItem(option)
        opt.rect.adjust(0,0,-25,0)
        super().paint(painter,opt,index)
        enabled=index.data(Qt.CheckStateRole)==Qt.Checked.value
        art=self.parent().shown if enabled else self.parent().suppressed
        art.paint(painter,option.rect.right()-22,option.rect.center().y()-8,17,17)

    def editorEvent(self,event,model,opt,index):
        key=index.data(Qt.UserRole)
        if (key and key[0]=="mesh" and event.type() in
                (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick)):
            if (event.button()==Qt.LeftButton and event.position().x()>=opt.rect.right()-25):
                if event.type()==QEvent.MouseButtonRelease:
                    model.setData(index,Qt.Unchecked.value if
                                  index.data(Qt.CheckStateRole)==Qt.Checked.value else Qt.Checked.value,
                                  Qt.CheckStateRole)
                return True
            return False
        return super().editorEvent(event,model,opt,index)


class SceneTree(QTreeWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("scene")
        self.setAccessibleName("Scene hierarchy")
        self.shown=icon("eye")
        self.suppressed=icon("eye-off",COLORS["dim"])
        self.setItemDelegate(MeshRow(self))
        self.setIconSize(QSize(16,16))
        self.setUniformRowHeights(True)
        self.setTextElideMode(Qt.ElideMiddle)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)


def rail():
    nav = ProjectRail()
    nav.setObjectName("nav")
    nav.setAccessibleName("Vehicle editor sections")
    nav.setIconSize(QSize(ICON, ICON))
    nav.setMouseTracking(True)
    nav.setItemDelegate(WorkspaceRow(nav))
    for row, section in enumerate(SECTIONS):
        item = QListWidgetItem(icon(section.glyph), section.label, nav)
        if row in HEADERS:
            group = HEADERS[row].title()
        item.setData(Qt.AccessibleTextRole, f"{group} · {section.label}")
        item.setToolTip(section.tip)
    nav.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    return nav


def picker():
    box = QComboBox()
    box.setAccessibleName("Project section")
    box.setToolTip("Change section or show the vehicle hierarchy")
    for row, section in enumerate(SECTIONS):
        box.addItem(icon(section.glyph), section.label, int(section.page))
        box.setItemData(row, section.label, Qt.AccessibleTextRole)
        box.setItemData(row, section.tip, Qt.ToolTipRole)
    box.addItem(icon("hierarchy"), "Hierarchy")
    return box
