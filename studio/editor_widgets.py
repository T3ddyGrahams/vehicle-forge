"""Reusable controls for the editor chrome and property inspectors."""
from PySide6.QtCore import QEvent, QRect, QSignalBlocker, QSize, Qt, QTimer
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QComboBox, QFrame, QGridLayout,
    QLabel, QMenu, QSizePolicy, QStyle, QStyleOptionComboBox, QStylePainter, QToolButton, QWidget)
from design import COLORS, ICON, XS, icon


def tool(caption, symbol, slot, *, checked=None, size=ICON, tip=None, name="tool"):
    """Square, focusable action backed by the same handler as the menu."""
    control=QToolButton()
    control.setObjectName(name)
    control.setIcon(icon(symbol,size=size))
    control.setIconSize(QSize(size,size))
    control.setAccessibleName(caption)
    control.setToolTip(tip or caption)
    control.setFocusPolicy(Qt.StrongFocus)
    if checked is None:
        control.clicked.connect(lambda:slot())
    else:
        control.setCheckable(True)
        control.setChecked(checked)
        control.toggled.connect(slot)
    return control


def divider():
    w=QFrame()
    w.setObjectName("rule")
    w.setFixedSize(1,19)
    return w


class Caption(QLabel):
    """Elide long imported names visually. Text and accessibility keep the full value."""
    def __init__(self, value="", style="", center=False):
        super().__init__()
        self.setObjectName(style)
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        self.setAlignment(Qt.AlignCenter if center else Qt.AlignVCenter|Qt.AlignLeft)
        self.setText(value)

    def setText(self, value):
        super().setText(value)
        self.setToolTip(value)

    def paintEvent(self, event):
        rect=self.contentsRect()
        fm=self.fontMetrics()
        with QPainter(self) as p:
            p.setPen(self.palette().color(self.foregroundRole()))
            p.drawText(rect, int(self.alignment())|Qt.TextSingleLine.value,
                       fm.elidedText(self.text(),Qt.ElideRight,rect.width()))


class TaskHint(QLabel):
    """Inline feedback takes space only when there is a message."""
    def __init__(self, value="", *, style="muted"):
        super().__init__()
        self.setTextFormat(Qt.PlainText)
        self.setObjectName(style)
        self.setWordWrap(True)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Maximum)
        # A visible orphan would create a native window before layout insertion.
        super().setText(value)
        if not value:self.hide()

    def setText(self, value):
        super().setText(value)
        if self.parentWidget() is not None or not value:
            self.setVisible(bool(value))

    def clear(self):
        self.setText("")


class InfoRows(QWidget):
    """Short read-only facts. Keep full imported values available on hover."""
    def __init__(self):
        super().__init__()
        self.lines = []
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(XS)
        self.grid.setHorizontalSpacing(3 * XS)
        self.grid.setColumnStretch(1, 1)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)

    def set_rows(self, values):
        values = [(key, str(value)) for key, value in values if value is not None and value != ""]
        if getattr(self,"_values",None)==values:return
        self._values=values
        if not values:
            self.hide()
        while len(self.lines) < len(values):
            term, value = QLabel(), Caption()
            term.setObjectName("muted")
            term.setTextFormat(Qt.PlainText)
            self.grid.addWidget(term, len(self.lines), 0)
            self.grid.addWidget(value, len(self.lines), 1)
            self.lines.append((term, value))
        for i, (term, value) in enumerate(self.lines):
            if i < len(values):
                key, full = values[i]
                term.setText(key)
                value.setText(full)
                value.setAccessibleName(key + "  " + full)
            term.setVisible(i < len(values))
            value.setVisible(i < len(values))
        if self.parentWidget() is not None:self.setVisible(bool(values))


class IconChoice(QComboBox):
    """Show the current tool as a symbol. Keep a full-width native menu."""
    def __init__(self, symbol, title):
        super().__init__()
        self.symbol=symbol
        self.title=title
        self.setObjectName("iconChoice")
        self.setSizePolicy(QSizePolicy.Fixed,QSizePolicy.Fixed)
        self.setAccessibleName(title)
        self.setFixedSize(42,30)
        self.currentTextChanged.connect(self._describe)

    def _describe(self,text):
        self.setToolTip(self.currentData(Qt.ToolTipRole) or self.title+" · "+text)

    def showPopup(self):
        fm=self.fontMetrics()
        self.view().setMinimumWidth(max((fm.horizontalAdvance(self.itemText(i)) for i in range(self.count())),default=60)+52)
        super().showPopup()

    def paintEvent(self,event):
        with QStylePainter(self) as painter:
            option=QStyleOptionComboBox()
            self.initStyleOption(option)
            option.currentText=""
            painter.drawComplexControl(QStyle.CC_ComboBox,option)
            icon(self.symbol).paint(painter,QRect(5,5,20,20))


class SectionTabs(QWidget):
    """Visible category tabs sharing the existing selector and its model.

    The native combo remains the sole source of current index, item data,
    tooltips and enabled state. Wrap the buttons before losing their labels.
    """
    def __init__(self, selector, labels=None, *, per_row=None, parent=None):
        super().__init__(parent)
        self.selector=selector
        selector.setParent(self)
        selector.hide()
        self.labels=labels or {}
        self.per_row=per_row
        self.setAccessibleName(selector.accessibleName() or "Sections")
        self.grid=QGridLayout(self)
        self.grid.setContentsMargins(0,0,0,0)
        self.grid.setSpacing(3)
        self.group=QButtonGroup(self)
        self.group.setExclusive(True)
        self.group.idClicked.connect(self._select)
        self.columns=0
        self.buttons=[]
        for i in range(selector.count()):
            b=QToolButton()
            b.setObjectName("sectionTab")
            b.setFocusPolicy(Qt.StrongFocus)
            b.setCheckable(True)
            b.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
            self.buttons.append(b)
            self.group.addButton(b,i)
            b.installEventFilter(self)
        selector.currentIndexChanged.connect(self.refresh)
        selector.model().dataChanged.connect(self.refresh)
        self.refresh()
        self._arrange(300)

    def refresh(self,*_):
        for i,b in enumerate(self.buttons):
            text=self.selector.itemText(i)
            rich=self.labels.get(i,text)
            b.setText(rich.replace("&","&&"))
            b.setToolTip(self.selector.itemData(i,Qt.ToolTipRole) or text)
            b.setAccessibleName(text)
            idx=self.selector.model().index(i,0)
            b.setEnabled(bool(idx.flags() & Qt.ItemIsEnabled))
            b.setChecked(self.selector.currentIndex()==i)

    def _select(self,i):
        if i!=self.selector.currentIndex():
            self.selector.setCurrentIndex(i)
            self.selector.activated.emit(i)

    def _arrange(self,width):
        count=len(self.buttons)
        if not count:return
        columns=min(count,self.per_row or count)
        while columns>1:
            if all(sum(b.sizeHint().width() for b in self.buttons[i:i+columns])+
                   3*(len(self.buttons[i:i+columns])-1)<=width for i in range(0,count,columns)):
                break
            columns-=1
        if self.columns==columns:return
        self.columns=columns
        for b in self.buttons:self.grid.removeWidget(b)
        for i,b in enumerate(self.buttons):
            row,col=divmod(i,columns)
            self.grid.addWidget(b,row,col,1,(columns-col if i==count-1 else 1))
        self.setTabOrderSequence()

    def setTabOrderSequence(self):
        for first,second in zip(self.buttons,self.buttons[1:]):
            QWidget.setTabOrder(first,second)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self._arrange(event.size().width())

    def eventFilter(self,button,event):
        if event.type()==QEvent.KeyPress and event.key() in (Qt.Key_Right,Qt.Key_Left,Qt.Key_Down,Qt.Key_Up):
            delta={Qt.Key_Right:1,Qt.Key_Left:-1,Qt.Key_Down:self.columns,Qt.Key_Up:-self.columns}[event.key()]
            target=(self.group.id(button)+delta)%len(self.buttons)
            b=self.buttons[target]
            if b.isEnabled():
                b.setFocus()
                b.click()
            return True
        return super().eventFilter(button,event)
