"""Visual components for the local library."""

from datetime import datetime

from PySide6.QtCore import QAbstractTableModel, QMimeData, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableView,
    QVBoxLayout,
)

from .artwork import app_icon, icon, sleeve

STYLE = """
QWidget { color:#203832; font-size:14px; }
QMainWindow, QDialog, #main {background:#fafbf8;}
QDialog {min-width:350px;}
QLabel {background:transparent;}
QPushButton, QLineEdit, QComboBox, QPlainTextEdit {
    border:1px solid #dce3dd; background:white; border-radius:9px;
    padding: 0 13px; min-height:36px;
}
QPushButton {font-weight:600;}
QPushButton:hover,QComboBox:hover {background:#eaf1eb;border-color:#b4cabc;}
QPushButton:pressed {background:#dae9dd;}
QPushButton:disabled {color:#86958e;background:#eef1ed;border:none;}
QPushButton:focus,QLineEdit:focus,QComboBox:focus {border:1px solid #469276;}
QPushButton::menu-indicator {image:none;}
QPushButton#primary { background:#19674f; color:white; border:none; padding:0 18px;}
QPushButton#primary:hover {background:#248261;}
QPushButton#primary:disabled {background:#99aea7;}
QPushButton#flat {border:0; background:transparent; padding:0 7px;}
QPushButton#flat:hover {background:#e4ebe4;}
#sidebar {background:#142f2b;}
#brand {font-size:25px; font-weight:700; color:#f4f8ee;}
#sideTitle {font-size:12px; font-weight:600; color:#97b2a7;}
#sidebar QPushButton {padding:0 13px; min-height:41px; text-align:left;
  font-weight:500; background:transparent; color:#d8e6dc; border:none;}
#sidebar QPushButton:hover {background:#23433c;}
#sidebar QPushButton:checked {background:#c6efac; color:#143c31; font-weight:700;}
#sidebar QPushButton[dropTarget="true"] {background:#34785e; color:white; border:1px solid #c6efac;}
#sidebar QPushButton:disabled {color:#94a9a2;}
#sidebar #plus {padding:0; text-align:center; min-height:28px;}
#sidebar QScrollArea, #sidebar QScrollArea QWidget {background:transparent; border:none;}
#sidebar QScrollBar::handle {background:#426056;}
#rule {background:#325049;max-height:1px;min-height:1px;}
#kicker {font-size:11px;font-weight:700;color:#477c63;}
#title {font-size:32px;font-weight:700;color:#103e34;}
#stats {font-size:14px;color:#42645a;}
#section {font-size:18px;font-weight:700;}
#muted {font-size:13px;color:#667e74;}
#status {background:#e2f2e3;border-radius:9px;padding:9px 14px;color:#175340;}
#search {padding-left:6px;border-radius:11px;min-height:38px;}
QTableView {border:none; background:#fafbf8; selection-background-color:#dbefdf;
    selection-color:#144534;outline:none; }
QTableView::item {border-bottom:1px solid #e5eae5; padding:0 5px;}
QTableView::item:hover:!selected {background:#eff4ed;}
QHeaderView {background:transparent;}
QHeaderView::section {font-size:12px; font-weight:600; color:#647970;
   background:#f0f3ee; border:none; padding:0 9px; min-height:36px;}
QScrollBar:vertical {width:9px; background:transparent;}
QScrollBar::handle:vertical {background:#c9d5ce; border-radius:4px; min-height:30px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
QMenu {background:#fff;border:1px solid #dbe3dd; padding:5px;}
QMenu::item {padding:8px 24px 8px 14px;border-radius:5px;}
QMenu::item:selected {background:#e4f2e7;}
QMenu::item:disabled {color:#94a49c;}
QToolTip {background:#173b32; color:white; padding:5px; border:0;}
QProgressBar {background:#e0eae2;border:0;border-radius:3px;max-height:5px;}
QProgressBar::chunk {background:#359774;}
"""


def configure(app: QApplication):
    app.setStyle("Fusion")
    palette = app.palette()
    for role, value in [
        (QPalette.Window, "#fafbf8"),
        (QPalette.Base, "#ffffff"),
        (QPalette.Text, "#203832"),
        (QPalette.WindowText, "#203832"),
        (QPalette.ButtonText, "#203832"),
        (QPalette.PlaceholderText, "#7a8c85"),
        (QPalette.Highlight, "#267553"),
        (QPalette.HighlightedText, "#ffffff"),
    ]:
        palette.setColor(role, QColor(value))
    app.setPalette(palette)
    font = QFont()
    font.setFamilies(["Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei"])
    app.setFont(font)
    app.setWindowIcon(app_icon())
    app.setStyleSheet(STYLE)


def label(text, kind):
    result = QLabel(text)
    result.setTextFormat(Qt.PlainText)
    result.setObjectName(kind)
    return result


def button(text, symbol=None, callback=None, kind=""):
    btn = QPushButton(text)
    btn.setObjectName(kind)
    btn.setCursor(Qt.PointingHandCursor)
    if symbol:
        btn.setIcon(icon(symbol, "white" if kind == "primary" else "#30594e"))
        btn.setIconSize(QSize(18, 18))
    if callback:
        btn.clicked.connect(lambda: callback())
    return btn


def row(space=10):
    layout = QHBoxLayout()
    layout.setSpacing(space)
    return layout


def duration(seconds):
    if seconds is None:
        return "—"
    minutes, sec = divmod(round(seconds), 60)
    return f"{minutes}:{sec:02}"


class TrackTable(QTableView):
    dragged = ()
    reorder_requested = Signal(object, int)

    def __init__(self):
        super().__init__()
        self.setDragDropMode(QTableView.DragDrop)
        self.setDropIndicatorShown(False)
        self.marker = QLabel(self.viewport())
        self.marker.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.marker.setStyleSheet("background:#23815d; border-radius:1px")
        self.marker.hide()
        self.edge_scroll = QTimer(self, interval=40)
        self.edge_scroll.timeout.connect(self.scroll_drag)

    def insertion(self, y):
        """Return a gap in the visible list, before taking selected rows out."""
        row = self.rowAt(y)
        if row < 0:
            return self.model().rowCount()
        return row + int(y - self.rowViewportPosition(row) >= self.rowHeight(row) / 2)

    def mark_gap(self):
        gap = self.insertion(self.drag_y)
        y = self.rowViewportPosition(gap - 1) + self.rowHeight(gap - 1) if gap else 0
        y = max(0, min(y - 1, self.viewport().height() - 3))
        self.marker.setGeometry(0, y, self.viewport().width(), 3)
        self.marker.raise_()
        self.marker.show()

    def scroll_drag(self):
        bar = self.verticalScrollBar()
        bar.setValue(bar.value() + (-15 if self.drag_y < 28 else 15))
        self.mark_gap()

    def dragEnterEvent(self, event):
        if event.source() is not self or not self.dragged:
            event.ignore()
            return
        self.dragMoveEvent(event)

    def dragMoveEvent(self, event):
        if event.source() is not self or not self.dragged:
            event.ignore()
            return
        event.setDropAction(Qt.MoveAction)
        event.accept()
        self.drag_y = int(event.position().y())
        self.mark_gap()
        if 28 <= self.drag_y < self.viewport().height() - 28:
            self.edge_scroll.stop()
        elif not self.edge_scroll.isActive():
            self.edge_scroll.start()

    def clear_marker(self):
        self.edge_scroll.stop()
        self.marker.hide()

    def dragLeaveEvent(self, event):
        self.clear_marker()
        event.accept()

    def dropEvent(self, event):
        self.clear_marker()
        if event.source() is not self or not self.dragged:
            event.ignore()
            return
        event.setDropAction(Qt.MoveAction)
        event.accept()
        self.reorder_requested.emit(
            self.dragged, self.insertion(int(event.position().y()))
        )

    def startDrag(self, actions):
        self.dragged = tuple(
            self.model().rows[i]["song_id"]
            for i in sorted(
                index.row() for index in self.selectionModel().selectedRows()
            )
        )
        if not self.dragged:
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData("application/x-musix-tracks", b"1")
        drag.setMimeData(mime)
        drag.setPixmap(icon("music", "#19674f").pixmap(32, 32))
        try:
            drag.exec(Qt.CopyAction | Qt.MoveAction, Qt.CopyAction)
        finally:
            self.clear_marker()
            self.dragged = ()
            drag.deleteLater()


class Tracks(QAbstractTableModel):
    headers = ("#", "歌曲", "艺术家", "专辑", "格式", "时长", "")

    def __init__(self):
        super().__init__()
        self.rows = []
        self.show_time = False
        self.show_folder = False

    def replace(self, rows, playlist, show_folder=False):
        self.beginResetModel()
        self.rows = rows
        self.show_time = playlist
        self.show_folder = show_folder
        self.endResetModel()

    def flags(self, index):
        flags = super().flags(index)
        return flags | Qt.ItemIsDragEnabled if index.isValid() else flags

    def rowCount(self, parent=None):
        return 0 if parent and parent.isValid() else len(self.rows)

    def columnCount(self, parent=None):
        return len(self.headers)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            if self.show_folder and section == 4:
                return "来源 · 格式"
            return (
                "加入时间" if self.show_time and section == 4 else self.headers[section]
            )

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        r = self.rows[index.row()]
        col = index.column()
        if role == Qt.DisplayRole:
            if col == 4 and self.show_folder:
                return f"{r['folder']} · {r['format'].upper()}"
            if col == 4 and self.show_time:
                return (
                    datetime.fromtimestamp(r["added_at"] / 1000).strftime("%Y-%m-%d")
                    if r["added_at"] <= 253402214400000
                    else "时间超出范围"
                )
            return (
                index.row() + 1,
                r["title"],
                r["artist"] or "未知艺术家",
                r["album"] or "未知专辑",
                r["format"].upper() if r["available"] else "不可用",
                duration(r["duration"]),
                "",
            )[col]
        if role == Qt.DecorationRole:
            if col == 1:
                return sleeve(r["album"] or r["title"])
            if col == 6:
                return icon("more", "#6e8279")
        if role == Qt.TextAlignmentRole and col == 0:
            return Qt.AlignCenter
        if role == Qt.ToolTipRole:
            return "更多操作" if col == 6 else r["path"] or "文件暂不可用"
        if role == Qt.ForegroundRole:
            if not r["available"]:
                return QColor("#af6454")
            return QColor(
                (
                    "#87998f",
                    "#18382e",
                    "#435950",
                    "#65786f",
                    "#278060",
                    "#586f65",
                    "#70877c",
                )[col]
            )
        if role == Qt.FontRole and col in (1, 4):
            f = QFont()
            f.setPixelSize(14 if col == 1 else 12)
            f.setWeight(QFont.DemiBold)
            return f


def inspect_text(
    parent, title, summary, details, confirm=None, *, cancel_default=False
):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(600, 430)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(24, 22, 24, 22)
    layout.setSpacing(14)
    layout.addWidget(label(title, "section"))
    info = label(summary, "stats")
    info.setWordWrap(True)
    layout.addWidget(info)
    box = QPlainTextEdit()
    box.setPlainText(details)
    box.setReadOnly(True)
    layout.addWidget(box)
    buttons = QDialogButtonBox()
    cancel = buttons.addButton(
        "取消" if confirm else "关闭", QDialogButtonBox.RejectRole
    )
    if cancel_default:
        cancel.setDefault(True)
        cancel.setFocus()
    if confirm:
        buttons.addButton(confirm, QDialogButtonBox.AcceptRole).setObjectName("primary")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    return dialog.exec() == QDialog.Accepted
