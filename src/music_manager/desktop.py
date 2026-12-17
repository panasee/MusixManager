"""Musix desktop. Database operations always go through Library."""

import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from mutagen import MutagenError
from PySide6.QtCore import (
    QEvent,
    QFile,
    QFileSystemWatcher,
    QItemSelection,
    QItemSelectionModel,
    QSettings,
    QSize,
    Qt,
    QThread,
    QTimer,
    QUrl,
)
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHeaderView,
    QInputDialog,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .artwork import Panorama, icon
from .catalog import AUDIO, check_location
from .errors import LibraryError
from .library import Library
from .widgets import Tracks, TrackTable, button, configure, inspect_text, label, row

ERRORS = (OSError, sqlite3.Error, ValueError, MutagenError)
FILTERS = {
    "all": ("全部音乐", "music"),
    "inbox": ("待整理", "in"),
    "flac": ("FLAC 无损", "album"),
    "copies": ("重复来源", "copy"),
    "missing": ("暂不可用", "missing"),
}
SORTS = {
    "manual": "自定义排序",
    "format": "音频格式",
    "title": "歌曲名称",
    "artist": "艺术家",
    "album": "专辑",
    "duration": "时长",
    "newest": "最近加入",
    "added": "最早加入",
}


def error_message(error):
    if isinstance(error, LibraryError):
        if error.code == "restore_failed":
            return (
                "数据库已回滚，部分文件无法移回。请核对以下路径后重新扫描。\n"
                + "\n".join(error.details["paths"])
            )
        reason = {
            "empty_title": "请填写有效的歌名。",
            "missing_audio": "所选歌曲中有不可用的文件，请重新扫描。",
            "trash_failed": "系统无法将此文件移入回收站。请检查文件占用和磁盘设置，再重新扫描。",
            "snapshot_suffix": "全库歌单文件名必须以 .musix.json 结尾。",
            "conflict": "歌单、文件或曲库已变化，或撤销记录已失效。请刷新并重新操作。",
            "schema": "数据库标识或结构不匹配。请选择 MusixManager v2 数据库，旧版须先备份再迁移。",
            "invalid_ids": "选择中含有重复歌曲或已存在的成员。",
            "capacity": "歌单不能超过 100,000 首。",
            "empty_root": "之前有音乐的文件夹现在为空，请检查磁盘连接。未修改曲库。",
            "overlap": "与已扫描的根目录重叠，请选择原根目录。",
            "linked_root": "请选择实际文件夹，不能使用目录链接。",
            "unknown_field": "歌单中有不支持的字段。",
            "invalid_input": "输入格式不正确。导出 M3U8 时所有本地文件必须可用。",
            "not_found": "歌单已不存在，请刷新。",
        }.get(error.code, str(error))
        if "row" in error.details:
            reason += (
                f"\n记录 {error.details['row']} · {error.details.get('field', '')}"
            )
        return f"{reason}\n\n错误代码  {error.code}"
    if isinstance(error, FileExistsError):
        return "目标文件已存在。为保护原文件，请使用新的文件名。"
    if isinstance(error, OSError):
        return f"文件操作失败。请检查文件夹、权限及磁盘空间。系统错误 {error.errno}"
    if isinstance(error, sqlite3.Error):
        return "数据库操作失败。请检查文件状态。" + getattr(
            error, "sqlite_errorname", ""
        )
    return "无法解析输入文件或音频元数据。请检查文件格式。"


def notice(parent, title, text, ask=False):
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setTextFormat(Qt.PlainText)
    box.setText(text)
    accept = box.addButton("确定", QMessageBox.AcceptRole)
    if ask:
        cancel = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
    box.exec()
    return box.clickedButton() == accept


class Job(QThread):
    """Create a separate connection on the worker thread."""

    def __init__(self, path, method, args, kwargs):
        super().__init__()
        self.path, self.method, self.args, self.kwargs = path, method, args, kwargs
        self.result = self.error = None

    def run(self):
        try:
            with Library(self.path) as lib:
                self.result = getattr(lib, self.method)(*self.args, **self.kwargs)
        except ERRORS as exc:
            self.error = error_message(exc)


class Window(QMainWindow):
    def __init__(self, path):
        super().__init__()
        self.path = Path(path)
        self.view = "all"
        self.job = None
        self.last_edit = None
        self.operation = None
        self.order = "title"
        self.temporary_orders = {}
        self.inbox_folders = set()
        self.watcher = QFileSystemWatcher(self)
        self.rescan_delay = QTimer(self, interval=800, singleShot=True)
        self.watcher.directoryChanged.connect(lambda _: self.rescan_delay.start())
        self.rescan_delay.timeout.connect(self.reload)
        self.resize(1220, 790)
        self.setMinimumSize(940, 620)
        self.setWindowTitle("Musix  ·  本地音乐管理")
        central = QWidget()
        self.setCentralWidget(central)
        shell = row(0)
        shell.setContentsMargins(0, 0, 0, 0)
        central.setLayout(shell)
        shell.addWidget(self.sidebar())
        main = QWidget()
        main.setObjectName("main")
        shell.addWidget(main, 1)
        layout = QVBoxLayout(main)
        layout.setContentsMargins(30, 22, 30, 16)
        layout.setSpacing(16)
        top = row()
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("搜索歌曲、艺术家或专辑     Ctrl+K")
        self.search.addAction(icon("search"), QLineEdit.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(440)
        self.search.setMinimumWidth(265)
        self.delay = QTimer(self, interval=140, singleShot=True)
        self.delay.timeout.connect(self.filter_rows)
        self.search.textChanged.connect(lambda: self.delay.start())
        top.addWidget(self.search, 1)
        top.addStretch()
        reload_btn = button("", "refresh", self.reload, "flat")
        reload_btn.setToolTip("刷新曲库  F5")
        top.addWidget(reload_btn)
        self.snapshot_btn = button("导出全库", "out", self.export_snapshot)
        self.snapshot_btn.setToolTip(
            "导出全部歌曲信息和歌单顺序到 .musix.json，不含音频和本地路径"
        )
        top.addWidget(self.snapshot_btn)
        top.addWidget(button("备份", "backup", self.backup))
        top.addWidget(button("扫描文件夹", "folder", self.scan, "primary"))
        layout.addLayout(top)
        hero = Panorama()
        hero.setFixedHeight(158)
        banner = QVBoxLayout(hero)
        banner.setContentsMargins(30, 21, 18, 22)
        banner.setSpacing(4)
        self.kicker = label("M Y   L I B R A R Y", "kicker")
        self.title = label("全部音乐", "title")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.stats = label("", "stats")
        for item in (self.kicker, self.title, self.stats):
            banner.addWidget(item)
        layout.addWidget(hero)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.status = label("", "status")
        self.status.setWordWrap(True)
        self.status.hide()
        layout.addWidget(self.status)
        self.timer = QTimer(self, interval=5500, singleShot=True)
        self.timer.timeout.connect(self.status.hide)
        bar = row(4)
        self.section = label("曲目", "section")
        bar.addWidget(self.section)
        bar.addStretch()
        self.sort = button("", "sort", self.sort_menu, "flat")
        self.sort.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        self.import_btn = button("导入", "in", self.import_list, "flat")
        self.export_btn = button("导出", "out", self.export, "flat")
        self.edit_btn = button("", "more", self.edit_menu, "flat")
        self.edit_btn.setToolTip("重命名、删除歌单")
        self.cleanup_btn = button("一键清理", None, self.cleanup_missing, "flat")
        self.cleanup_btn.setToolTip(
            "清理全库中未加入任何歌单的失效记录，不受搜索条件限制"
        )
        self.add_btn = button("加入歌单", "plus", self.add_menu)
        self.up = button("", "up", lambda: self.move_selection(-1), "flat")
        self.down = button("", "down", lambda: self.move_selection(1), "flat")
        self.remove_btn = button("移出", "remove", self.remove, "flat")
        self.up.setToolTip("上移选中歌曲")
        self.down.setToolTip("下移选中歌曲")
        for btn in (
            self.up,
            self.down,
            self.remove_btn,
            self.sort,
            self.import_btn,
            self.export_btn,
            self.edit_btn,
            self.cleanup_btn,
            self.add_btn,
        ):
            bar.addWidget(btn)
        layout.addLayout(bar)
        self.table = TrackTable()
        self.table.reorder_requested.connect(self.reorder_drop)
        self.add_btn.setToolTip(
            "拖到左侧歌单即可加入。歌单间按住 Shift 拖动可移动歌曲。"
        )
        self.model = Tracks()
        self.table.setModel(self.model)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(57)
        head = self.table.horizontalHeader()
        head.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        head.setSectionResizeMode(QHeaderView.Fixed)
        head.setMinimumSectionSize(30)
        head.setHighlightSections(False)
        head.setSectionResizeMode(6, QHeaderView.Stretch)
        head.sectionClicked.connect(self.sort_column)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.viewport().installEventFilter(self)
        self.table.setIconSize(QSize(37, 37))
        self.table.setWordWrap(False)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.clicked.connect(self.click_row)
        self.table.doubleClicked.connect(
            lambda i: self.details(i.row()) if i.column() != 6 else None
        )
        self.table.selectionModel().selectionChanged.connect(self.selection)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.context)
        layout.addWidget(self.table, 1)
        self.empty = QWidget()
        place = QVBoxLayout(self.empty)
        place.setAlignment(Qt.AlignCenter)
        place.setSpacing(13)
        art = label("", "")
        art.setPixmap(icon("album", "#61947b").pixmap(48, 48))
        self.empty_title = label("", "section")
        self.empty_hint = label("", "muted")
        for item in (art, self.empty_title, self.empty_hint):
            place.addWidget(item, 0, Qt.AlignCenter)
        self.empty_action = button("", None, self.empty_click, "primary")
        place.addWidget(self.empty_action, 0, Qt.AlignCenter)
        layout.addWidget(self.empty, 1)
        self.footer = label("", "muted")
        layout.addWidget(self.footer)
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self.search.setFocus)
        QShortcut(QKeySequence("F5"), self, activated=self.reload)
        self.refresh()

    def sidebar(self):
        panel = QWidget()
        panel.setObjectName("sidebar")
        panel.setFixedWidth(215)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 23, 16, 18)
        layout.setSpacing(5)
        brand = row(10)
        mark = label("", "")
        mark.setPixmap(icon("logo", "#c6efac").pixmap(34, 34))
        brand.addSpacing(7)
        brand.addWidget(mark)
        brand.addWidget(label("Musix", "brand"))
        brand.addStretch()
        layout.addLayout(brand)
        layout.addSpacing(27)
        layout.addWidget(label("   音乐库", "sideTitle"))
        layout.addSpacing(5)
        self.nav = {}
        for key, (title, symbol) in FILTERS.items():
            btn = self.nav_button(title, symbol, key)
            self.nav[key] = btn
            layout.addWidget(btn)
        layout.addSpacing(23)
        actions = row()
        actions.addWidget(label("   我的歌单", "sideTitle"))
        actions.addStretch()
        new = button("", None, self.create, "plus")
        new.setFixedSize(30, 30)
        new.setIcon(icon("plus", "#c6efac"))
        new.setToolTip("新建歌单")
        actions.addWidget(new)
        layout.addLayout(actions)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.lists = scroll
        layout.addWidget(scroll, 1)
        layout.addWidget(label("", "rule"))
        self.undo_btn = button("  撤销上次修改", None, self.undo)
        self.undo_btn.setIcon(icon("undo", "#c3d7cc"))
        self.undo_btn.setEnabled(False)
        layout.addWidget(self.undo_btn)
        db = button("  本地数据库", None, self.database)
        db.setIcon(icon("db", "#c3d7cc"))
        layout.addWidget(db)
        return panel

    def nav_button(self, text, symbol, key):
        btn = button("", None, lambda: self.navigate(key))
        btn.setCheckable(True)
        active = key == self.view
        btn.setChecked(active)
        btn.setIcon(icon(symbol, "#14402d" if active else "#bad2c6"))
        btn.setIconSize(QSize(19, 19))
        btn.setToolTip(text)
        if key not in FILTERS:
            btn.setContextMenuPolicy(Qt.ActionsContextMenu)
            btn.addAction("重命名歌单").triggered.connect(
                lambda: self.rename_playlist(key)
            )
        if key not in FILTERS and not active:
            btn.setProperty("playlistId", key)
            btn.setAcceptDrops(True)
            btn.installEventFilter(self)
            btn.setToolTip(text + "\n拖入歌曲即可加入，按住 Shift 移动")
        btn.setText(
            "  "
            + btn.fontMetrics().elidedText(text, Qt.ElideRight, 114).replace("&", "&&")
        )
        return btn

    def navigate(self, key):
        self.rescan_delay.stop()
        if self.watcher.directories():
            self.watcher.removePaths(self.watcher.directories())
        self.view = key
        self.search.clear()
        self.order = self.view_order(key)
        self.refresh()
        if key == "inbox":
            self.reload()

    def reload(self):
        if self.view != "inbox":
            self.refresh()
            return
        if (
            self.job
            or self.table.dragged
            or QApplication.activePopupWidget()
            or QApplication.activeModalWidget()
        ):
            self.rescan_delay.start()
            return
        self.rescan_delay.stop()

        def scanned(paths):
            current = set(self.watcher.directories())
            added = set(paths) - current
            removed = current - set(paths)
            if removed:
                self.watcher.removePaths(list(removed))
            if added and self.watcher.addPaths(list(added)):
                self.flash("部分文件夹无法监听，可按 F5 重新检查。")
            # An automatic rescan can arrive while the next batch is selected.
            selected = set(self.selected_ids())
            scroll = self.table.verticalScrollBar().value()
            self.refresh()
            if selected:
                self.select_ids(selected)
            self.table.verticalScrollBar().setValue(scroll)

        self.run_task(
            "正在检查 inbox 和 library…",
            "scan_inbox",
            tuple(self.inbox_folders),
            rename_new=True,
            done=scanned,
        )

    def view_order(self, key):
        if key in self.temporary_orders:
            return self.temporary_orders[key][0]
        return "title" if key in FILTERS else "manual"

    def refresh(self):
        try:
            with Library(self.path) as lib:
                sources = lib.songs()
                if self.view == "inbox":
                    self.pending = lib.pending()
                self.playlists = {r["id"]: r for r in lib.playlists()}
                if self.view not in self.playlists and self.view not in FILTERS:
                    self.temporary_orders.pop(self.view, None)
                    self.view = "all"
                    self.order = self.view_order("all")
                playlist = (
                    lib.playlist(self.view) if self.view in self.playlists else None
                )
        except ERRORS as error:
            notice(self, "加载失败", error_message(error))
            return
        self.sources = {}
        for source in sources:
            self.sources.setdefault(source["song_id"], []).append(source)
        self.songs = {
            k: max(v, key=lambda s: s["available"]) for k, v in self.sources.items()
        }
        self.is_list = playlist is not None
        for key, btn in self.nav.items():
            btn.setChecked(self.view == key)
            btn.setIcon(
                icon(FILTERS[key][1], "#14402d" if self.view == key else "#bad2c6")
            )
        content = QWidget()
        side = QVBoxLayout(content)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(3)
        for key, p in self.playlists.items():
            side.addWidget(self.nav_button(p["name"], "list", key))
        if not self.playlists:
            create = button("  新建歌单", None, self.create)
            create.setIcon(icon("list", "#89ae9a"))
            side.addWidget(create)
        side.addStretch()
        self.lists.setWidget(content)
        if playlist:
            self.heading = playlist["name"]
            self.rows = [{**self.songs[t["song_id"]], **t} for t in playlist["tracks"]]
        else:
            self.heading = FILTERS[self.view][0]
            self.rows = list(self.songs.values())
            if self.view == "inbox":
                self.rows = []
                for key, files in self.pending.items():
                    first = files[0]
                    item = next(
                        s for s in self.sources[key] if s["path"] == first["path"]
                    )
                    self.rows.append(dict(item, folder=Path(first["root"]).name))
            if self.view == "flac":
                self.rows = [r for r in self.rows if r["format"] == "flac"]
            if self.view == "copies":
                self.rows = [
                    r
                    for r in self.rows
                    if sum(s["available"] for s in self.sources[r["song_id"]]) > 1
                ]
            if self.view == "missing":
                self.rows = [r for r in self.rows if not r["available"]]
        self.kicker.setText(
            "M Y   P L A Y L I S T" if playlist else "M Y   L I B R A R Y"
        )
        self.title.setToolTip(self.heading)
        minutes = round(sum(t["duration"] for t in self.rows) / 60)
        albums = len({r["album"] for r in self.rows if r["album"]})
        length = (
            f"{minutes // 60:,} 小时 " if minutes >= 60 else ""
        ) + f"{minutes % 60} 分钟"
        self.stats.setText(
            f"{len(self.rows):,} 首歌曲    ·    {albums:,} 张专辑    ·    {length}"
        )
        for b in (self.import_btn, self.export_btn, self.edit_btn):
            b.setVisible(self.is_list)
        self.export_btn.setEnabled(bool(self.rows))
        self.cleanup_btn.setVisible(self.view == "missing" and bool(self.rows))
        self.filter_rows()

    def filter_rows(self):
        self.delay.stop()
        query = self.search.text().casefold().split()
        rows = self.rows.copy()
        if self.order in ("newest", "added"):
            rows.sort(
                key=lambda r: (r["added_at"], r["batch_rank"], r["song_id"]),
                reverse=self.order == "newest",
            )
        elif self.order != "manual":
            rows.sort(
                key=lambda r: (
                    r[self.order]
                    if self.order == "duration"
                    else r[self.order].casefold()
                )
            )
        if self.view in self.temporary_orders:
            _, rank = self.temporary_orders[self.view]
            rows.sort(key=lambda r: rank.get(r["song_id"], len(rank)))
        self.ordered = rows
        if query:
            rows = [
                r
                for r in rows
                if all(
                    q in " ".join((r["title"], r["artist"], r["album"])).casefold()
                    for q in query
                )
            ]
        self.model.replace(rows, self.is_list, self.view == "inbox")
        suffix = " · 临时" if self.view in self.temporary_orders else ""
        self.sort.setText(" " + SORTS[self.order] + suffix)
        self.table.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        self.empty_action.setVisible(True)
        if query:
            title, hint, action = (
                "没有匹配的歌曲",
                "换个关键词，或清除搜索条件。",
                "清除搜索",
            )
        elif self.is_list:
            title, hint, action = (
                "歌单还是空的",
                "从曲库选择歌曲加入，或导入 JSON / CSV 歌单。",
                "去曲库选歌",
            )
        elif self.view == "inbox":
            title, hint, action = (
                "暂无待整理歌曲",
                "放入 inbox 的歌曲和 library 中未加入任何歌单的歌曲会出现在这里。",
                "重新检查" if self.watcher.directories() else "选择 library 文件夹",
            )
        elif self.view == "all":
            title, hint, action = (
                "把你的音乐带进来",
                "选择本地音乐文件夹，扫描时可按歌名和歌手自动命名。",
                "选择音乐文件夹",
            )
        else:
            title, hint, action = (
                "这里暂时没有歌曲",
                "可以在全部音乐中浏览其他曲目。",
                "查看全部音乐",
            )
        self.empty_title.setText(title)
        self.empty_hint.setText(hint)
        self.empty_action.setText(action)
        self.selection()
        self.fit_columns()
        QTimer.singleShot(0, self.fit_columns)

    def empty_click(self):
        if self.search.text().strip():
            self.search.clear()
        elif self.view == "inbox":
            if self.watcher.directories():
                self.reload()
            else:
                self.scan()
        elif self.view == "all":
            self.scan()
        else:
            self.navigate("all")

    def eventFilter(self, obj, event):
        if event.type() in (
            QEvent.DragEnter,
            QEvent.DragMove,
            QEvent.Drop,
            QEvent.DragLeave,
        ):
            target = obj.property("playlistId")
            if target:
                hover = event.type() in (QEvent.DragEnter, QEvent.DragMove)
                if event.type() != QEvent.DragLeave:
                    if (
                        self.job
                        or event.source() is not self.table
                        or not self.table.dragged
                    ):
                        event.ignore()
                        return True
                    move = self.is_list and bool(event.modifiers() & Qt.ShiftModifier)
                    event.setDropAction(Qt.MoveAction if move else Qt.CopyAction)
                    event.accept()
                    if event.type() == QEvent.Drop:
                        self.drop_tracks(target, list(self.table.dragged), move)
                if obj.property("dropTarget") != hover:
                    obj.setProperty("dropTarget", hover)
                    obj.style().unpolish(obj)
                    obj.style().polish(obj)
                    obj.update()
                return True
        if (
            event.type() == QEvent.Resize
            and hasattr(self, "heading")
            and obj is self.table.viewport()
        ):
            self.fit_columns()
        return super().eventFilter(obj, event)

    def drop_tracks(self, target, ids, move, *, new_name=None):
        source = self.view if move and self.is_list else None
        title = self.playlists[target]["name"] if target else new_name

        def complete(result):
            if result["operation_id"]:
                self.last_edit = result
                self.undo_btn.setEnabled(True)
            if new_name is not None:
                self.navigate(result["playlist_id"])
            else:
                self.refresh()
            detail = f"成功添加 {result['inserted']} 首，已存在 {result['skipped']} 首"
            if result.get("moved"):
                detail += f"，已移入 library {result['moved']} 个文件"
            if source:
                detail += f"，从原歌单移出 {len(ids)} 首"
            self.flash(f"「{title}」{detail}")

        if self.view == "inbox":
            self.run_task(
                "正在核对文件并加入歌单…",
                "organize",
                target,
                {key: self.pending[key] for key in ids},
                new_name=new_name,
                dry_run=False,
                done=complete,
            )
            return
        self.run_task(
            "正在更新歌单…", "transfer", target, ids, move_from=source, done=complete
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "model") and hasattr(self, "heading"):
            self.fit_columns()

    def fit_columns(self):
        self.title.setText(
            self.title.fontMetrics().elidedText(
                self.heading, Qt.ElideRight, max(250, self.width() // 2 - 225)
            )
        )
        w = self.table.viewport().width()
        span = 116 if self.is_list or self.view == "inbox" else 84
        remaining = max(320, w - 54 - span - 80 - 50)
        artist = round(remaining * 0.27)
        album = round(remaining * 0.31)
        for i, width in enumerate(
            [54, remaining - artist - album, artist, album, span, 80, 48]
        ):
            self.table.setColumnWidth(i, width)

    def selected(self):
        return sorted(i.row() for i in self.table.selectionModel().selectedRows())

    def selection(self):
        count = len(self.selected())
        self.section.setText(
            f"已选 {count:,} 首" if count else f"曲目  {len(self.model.rows):,}"
        )
        self.add_btn.setEnabled(count > 0)
        self.remove_btn.setVisible(self.is_list and count > 0)
        for btn in (self.up, self.down):
            btn.setVisible(self.order == "manual" and count > 0)
        if self.view == "inbox":
            hint = "新文件按标签自动命名  ·  加入歌单时，inbox 文件将移入 library"
        elif self.order == "manual":
            hint = "拖动调整自定义排序，松开即保存   ·   Ctrl / Shift 多选"
        else:
            hint = "拖动仅临时调整，切换排序或关闭程序后恢复   ·   Ctrl / Shift 多选"
        self.footer.setText(hint)

    def sort_column(self, col):
        if 1 <= col <= 5:
            self.set_order(
                [
                    "",
                    "title",
                    "artist",
                    "album",
                    "newest" if self.is_list else "format",
                    "duration",
                ][col]
            )

    def set_order(self, key):
        self.temporary_orders.pop(self.view, None)
        self.order = key
        self.filter_rows()

    def sort_menu(self):
        menu = QMenu(self)
        for key, text in SORTS.items():
            if self.is_list or key not in {"manual", "newest", "added"}:
                action = menu.addAction(text)
                action.setCheckable(True)
                action.setChecked(self.order == key)
                action.triggered.connect(lambda checked=False, k=key: self.set_order(k))
        if self.view in self.temporary_orders:
            menu.addSeparator()
            menu.addAction("取消临时排序", lambda: self.set_order(self.order))
        elif self.is_list and self.order != "manual" and not self.search.text().strip():
            menu.addSeparator()
            menu.addAction("将当前规则排序保存为自定义排序…", self.save_order)
        menu.exec(self.sort.mapToGlobal(self.sort.rect().bottomLeft()))

    def flash(self, text):
        self.status.setText(text)
        self.status.show()
        self.timer.start()

    def run_task(self, message, method, *args, done=None, **kwargs):
        if self.job:
            return
        self.timer.stop()
        self.status.setText(message)
        self.status.show()
        self.progress.show()
        self.centralWidget().setEnabled(False)
        self.job = Job(self.path, method, args, kwargs)
        self.operation = done
        self.job.finished.connect(self.finished)
        self.job.start()

    def finished(self):
        job, done = self.job, self.operation
        self.job = self.operation = None
        self.centralWidget().setEnabled(True)
        self.status.hide()
        self.progress.hide()
        job.deleteLater()
        if job.error or job.result is None:
            notice(
                self, "操作未完成", job.error or "后台任务意外结束。请刷新并核对结果。"
            )
            self.refresh()
        elif done:
            done(job.result)
        else:
            self.changed(job.result)

    def closeEvent(self, event):
        if self.job:
            event.ignore()
            self.status.setText("正在处理，请等本次操作结束后关闭窗口。")
        else:
            self.rescan_delay.stop()
            self.watcher.blockSignals(True)
            super().closeEvent(event)

    def changed(self, result):
        if result.get("operation_id"):
            self.last_edit = result
            self.undo_btn.setEnabled(True)
        if result["operation"] == "delete":
            self.temporary_orders.pop(self.view, None)
            self.navigate("all")
        else:
            self.refresh()
        self.flash(
            "歌单已更新  ·  可在左下角撤销"
            if result["operation_id"]
            else "歌单没有变化"
        )

    def undo(self):
        if not self.last_edit:
            return

        def restored(result):
            self.last_edit = None
            self.undo_btn.setEnabled(False)
            self.navigate(result["playlist_id"])
            self.flash("已恢复修改前的歌单")

        if notice(
            self, "撤销上次修改", "恢复上次操作前的歌单？撤销完成后不能重做。", True
        ):
            paired = self.last_edit.get("paired")
            args = (
                ("undo_transfer", self.last_edit["operation_id"], paired)
                if paired
                else ("undo", self.last_edit["operation_id"])
            )
            self.run_task("正在恢复歌单…", *args, done=restored)

    def scan(self):
        folder = QFileDialog.getExistingDirectory(self, "选择音乐文件夹（包含子目录）")
        if not folder:
            return
        box = QMessageBox(self)
        box.setTextFormat(Qt.PlainText)
        box.setWindowTitle("扫描音乐")
        rename = QCheckBox("新文件有标题标签时自动改名为「歌名 - 歌手」")
        rename.setChecked(True)
        box.setCheckBox(rename)
        box.setText(
            f"{folder}\n\n快速扫描跳过未变化的文件。完整校验会重新计算全部音频的哈希，耗时更长。\n\n首次扫描会读取所有音频，可能触发网盘下载。"
        )
        fast = box.addButton("快速扫描", QMessageBox.AcceptRole)
        verify = box.addButton("完整校验", QMessageBox.ActionRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(fast)
        box.exec()
        if box.clickedButton() not in (fast, verify):
            return

        def scanned(result):
            if Path(folder).name in ("library", "inbox"):
                self.inbox_folders.add(Path(folder).resolve())
            self.navigate("all")
            notice(
                self,
                "扫描完成",
                f"新增歌曲  {result['new_songs']}\n自动改名  {result.get('renamed', 0)}\n校验文件  {result['hashed']}\n跳过未变文件  {result['skipped']}\n新发现缺失路径  {result['missing']}\n跳过链接  {result['skipped_links']}",
            )

        self.run_task(
            "正在扫描文件夹，首次读取大曲库可能需要几分钟…",
            "scan",
            folder,
            verify=box.clickedButton() == verify,
            rename_new=rename.isChecked(),
            done=scanned,
        )

    def export_snapshot(self):
        target, _ = QFileDialog.getSaveFileName(
            self,
            "导出全部歌曲信息和歌单（含文件名，不含音频）",
            datetime.now().strftime("library-%Y%m%d-%H%M%S.musix.json"),
            "Musix 歌单快照 (*.musix.json)",
            options=QFileDialog.DontConfirmOverwrite,
        )
        if not target:
            return
        if not target.lower().endswith(".musix.json"):
            target = str(Path(target).with_suffix(".musix.json"))
        self.run_task(
            "正在导出全部歌单…",
            "export_snapshot",
            target,
            done=lambda result: notice(
                self,
                "全库导出成功",
                f"{result['playlists']} 个歌单 · {result['songs']} 首歌曲\n{target}",
            ),
        )

    def backup(self):
        target, _ = QFileDialog.getSaveFileName(
            self,
            "备份本地数据库",
            "musix-backup.db",
            "SQLite 数据库 (*.db)",
            options=QFileDialog.DontConfirmOverwrite,
        )
        if target:
            self.run_task(
                "正在创建并校验备份…",
                "backup",
                target,
                done=lambda _: notice(
                    self, "备份完成", "仅备份数据库，不包含音频。\n" + target
                ),
            )

    def database(self):
        box = QMessageBox(self)
        box.setWindowTitle("本地数据库")
        box.setTextFormat(Qt.PlainText)
        box.setText(
            f"正在使用\n{self.path}\n\n数据库包含本地路径。请将工作库保存在非同步目录。切换数据库不会合并内容。"
        )
        choose = box.addButton("打开已有库", QMessageBox.ActionRole)
        new = box.addButton("新建数据库", QMessageBox.ActionRole)
        box.addButton("关闭", QMessageBox.RejectRole)
        box.exec()
        make = box.clickedButton() == new
        if not make and box.clickedButton() != choose:
            return
        picker = QFileDialog.getSaveFileName if make else QFileDialog.getOpenFileName
        name, _ = picker(
            self,
            "选择本地数据库",
            str(self.path.parent),
            "SQLite (*.db *.sqlite *.sqlite3)",
            options=QFileDialog.DontConfirmOverwrite,
        )
        if not name:
            return
        path = Path(name)
        try:
            if make and path.exists():
                raise FileExistsError()
            with Library(path, initialize=make):
                pass
        except ERRORS as error:
            notice(self, "无法打开数据库", error_message(error))
            return
        self.path = path
        self.inbox_folders.clear()
        self.temporary_orders.clear()
        self.last_edit = None
        self.undo_btn.setEnabled(False)
        self.navigate("all")
        QSettings("Musix", "Desktop").setValue("database", str(path))
        self.flash("已切换到 " + path.name)

    def create(self, ids=None):
        name, ok = QInputDialog.getText(self, "新建歌单", "歌单名称")
        if not ok:
            return
        if ids and self.view == "inbox":
            self.drop_tracks(None, ids, False, new_name=name)
            return

        def created(key):
            self.navigate(key)
            if ids:
                self.run_task("正在添加歌曲…", "add", key, ids)

        self.run_task("正在创建歌单…", "create", name, done=created)

    def rename_playlist(self, key):
        current = self.playlists[key]["name"]
        name, ok = QInputDialog.getText(self, "重命名歌单", "歌单名称", text=current)
        if ok and name.strip() != current:
            self.run_task("正在保存…", "rename", key, name)

    def edit_menu(self):
        menu = QMenu(self)
        rename = menu.addAction("重命名歌单")
        delete = menu.addAction("删除歌单")
        action = menu.exec(self.edit_btn.mapToGlobal(self.edit_btn.rect().bottomLeft()))
        if action == rename:
            self.rename_playlist(self.view)
        elif action == delete and notice(
            self,
            "删除歌单",
            f"确定删除「{self.heading}」及全部歌单关系？\n不会删除本地音乐文件。",
            True,
        ):
            self.run_task("正在删除歌单…", "delete", self.view)

    def selected_ids(self):
        return [self.model.rows[i]["song_id"] for i in self.selected()]

    def select_ids(self, selected):
        selection = QItemSelection()
        for i, item in enumerate(self.model.rows):
            if item["song_id"] in selected:
                selection.select(self.model.index(i, 0), self.model.index(i, 6))
        self.table.selectionModel().select(
            selection, QItemSelectionModel.ClearAndSelect
        )
        return selection

    def add_actions(self, menu):
        keys = self.selected_ids()
        menu.addAction("新建歌单并加入…", lambda: self.create(keys))
        menu.addSeparator()
        for key, p in self.playlists.items():
            if key != self.view:
                action = menu.addAction(p["name"].replace("&", "&&"))
                action.triggered.connect(
                    lambda checked=False, k=key: self.drop_tracks(k, keys, False)
                )

    def add_menu(self):
        menu = QMenu(self)
        self.add_actions(menu)
        menu.exec(self.add_btn.mapToGlobal(self.add_btn.rect().bottomLeft()))

    def remove(self):
        ids = self.selected_ids()
        if ids and notice(
            self,
            "移出歌单",
            f"将选中的 {len(ids)} 首歌曲移出「{self.heading}」？\n本地文件会保留。",
            True,
        ):
            self.run_task("正在移出歌曲…", "remove", self.view, ids)

    def save_order(self):
        if self.view in self.temporary_orders:
            return
        if notice(
            self,
            "保存自定义排序",
            "用当前规则排序替换整张歌单的自定义排序？原加入时间会保留。",
            True,
        ):
            self.order = "manual"
            self.run_task(
                "正在保存顺序…",
                "reorder",
                self.view,
                [r["song_id"] for r in self.model.rows],
                expected_order=[r["song_id"] for r in self.rows],
            )

    def reorder_drop(self, dragged, gap):
        visible = [r["song_id"] for r in self.model.rows]
        selected = set(dragged)
        if self.job or not selected or not selected.issubset(visible):
            return
        order = [k for k in visible[:gap] if k not in selected]
        order.extend(dragged)
        order.extend(k for k in visible[gap:] if k not in selected)
        self.apply_positions(order, selected)

    def move_selection(self, step):
        order = [r["song_id"] for r in self.model.rows]
        selected = set(self.selected_ids())
        if not selected or self.order != "manual":
            return
        indices = range(1, len(order)) if step < 0 else range(len(order) - 2, -1, -1)
        for i in indices:
            if order[i] in selected and order[i + step] not in selected:
                order[i], order[i + step] = order[i + step], order[i]

        self.apply_positions(order, selected, step)

    def apply_positions(self, visible, selected, step=0):
        # Search hides rows. Only replace positions occupied by visible songs.
        keys = set(visible)
        remaining = iter(visible)
        before = [r["song_id"] for r in self.ordered]
        order = [next(remaining) if k in keys else k for k in before]
        if order == before:
            return
        scroll = self.table.verticalScrollBar().value()

        def restore_selection():
            selection = self.select_ids(selected)
            self.table.verticalScrollBar().setValue(scroll)
            if selection:
                self.table.scrollTo(
                    selection.last().bottomRight()
                    if step > 0
                    else selection.first().topLeft()
                )

        if self.order != "manual":
            self.temporary_orders[self.view] = (
                self.order,
                {k: i for i, k in enumerate(order)},
            )
            self.filter_rows()
            restore_selection()
            return

        def saved(receipt):
            self.changed(receipt)
            restore_selection()

        self.run_task(
            "正在保存自定义排序…",
            "reorder",
            self.view,
            order,
            expected_order=before,
            done=saved,
        )

    def click_row(self, index):
        if index.column() == 6:
            self.context(self.table.visualRect(index).center())

    def context(self, point):
        index = self.table.indexAt(point)
        if not index.isValid():
            return
        if index.row() not in self.selected():
            self.table.selectRow(index.row())
        track = self.model.rows[index.row()]
        menu = QMenu(self)
        open_action = menu.addAction("打开")
        open_action.setEnabled(bool(track["available"] and track["path"]))
        open_action.triggered.connect(lambda: self.open_track(track["path"]))
        menu.addAction("查看歌曲详情", lambda: self.details(index.row()))
        edit = menu.addAction("编辑歌名和歌手…", lambda: self.edit_track(track))
        edit.setEnabled(bool(track["available"]))
        menu.addAction(
            "按歌名 - 歌手整理文件名…", lambda: self.name_tracks(self.selected_ids())
        )
        self.add_actions(menu.addMenu("加入歌单"))
        if self.is_list:
            menu.addAction("移出歌单", self.remove)
        if self.view == "missing":
            ids = self.selected_ids()
            menu.addAction("清理失效记录…", lambda: self.cleanup_missing(ids))
        sources = [s for s in self.sources[track["song_id"]] if s["available"]]
        menu.addSeparator()
        if len(sources) > 1 and len(self.selected()) == 1:
            files = menu.addMenu("删除本地文件…")
            for s in sources:
                files.addAction(
                    s["path"].replace("&", "&&"),
                    lambda checked=False, item=s: self.recycle(item),
                )
        else:
            action = menu.addAction("删除本地文件（移入回收站）…")
            action.setEnabled(bool(sources) and len(self.selected()) == 1)
            action.triggered.connect(lambda: self.recycle(sources[0]))
        menu.exec(self.table.viewport().mapToGlobal(point))

    def edit_track(self, track):
        dialog = QDialog(self)
        dialog.setWindowTitle("编辑歌名和歌手")
        form = QFormLayout(dialog)
        form.setContentsMargins(24, 22, 24, 20)
        form.setSpacing(14)
        title = QLineEdit(track["title"])
        artist = QLineEdit(track["artist"])
        artist.setPlaceholderText("可留空，文件名将只用歌名")
        form.addRow("歌名", title)
        form.addRow("歌手", artist)
        form.addRow(label("同时修改本地文件名，不改写音频标签。", "muted"))
        buttons = QDialogButtonBox()
        buttons.addButton("取消", QDialogButtonBox.RejectRole)
        preview = buttons.addButton("预览改名", QDialogButtonBox.AcceptRole)
        preview.setObjectName("primary")
        title.textChanged.connect(lambda value: preview.setEnabled(bool(value.strip())))
        buttons.rejected.connect(dialog.reject)
        buttons.accepted.connect(dialog.accept)
        form.addRow(buttons)
        if dialog.exec() == QDialog.Accepted:
            self.name_tracks([track["song_id"]], (title.text(), artist.text()))

    def cleanup_missing(self, ids=None):
        def saved(result):
            if self.last_edit and any(
                self.last_edit.get(key) in result["invalidated"]
                for key in ("operation_id", "paired")
            ):
                self.last_edit = None
                self.undo_btn.setEnabled(False)
            self.refresh()
            self.flash(f"已清理 {result['removed']} 条失效记录")

        def preview(result):
            tracks = result["tracks"]
            if not tracks:
                self.flash("没有可清理的记录。已跳过有歌单关联或文件已恢复的歌曲。")
                return
            details = []
            for track in tracks:
                sources = track["sources"]
                song = sources[0]
                names = "、".join(p["name"] for p in track["playlists"])
                paths = "\n".join(s["path"] for s in sources)
                details.append(
                    f"{song['title']} - {song['artist']}\n关联歌单  {names or '无'}\n{paths}"
                )
            scope = (
                "范围为全库，跳过已加入歌单的歌曲，不受搜索条件限制。"
                if ids is None
                else "这些歌曲也将从下列关联歌单中移除。"
            )
            if inspect_text(
                self,
                "清理失效记录",
                f"将永久清理 {len(tracks)} 条曲库记录。{scope}"
                "不会删除本地文件。此操作不可撤销，相关歌单的撤销记录也会清除。",
                "\n\n".join(details),
                "确认清理",
                cancel_default=True,
            ):
                self.run_task(
                    "正在清理…", "cleanup_missing", ids, plan=result["plan"], done=saved
                )

        self.run_task("正在核对失效记录…", "cleanup_missing", ids, done=preview)

    def name_tracks(self, ids, edit=None):
        def saved(result):
            self.refresh()
            self.flash(f"已保存，重命名 {result['renamed']} 个文件")

        def preview(result):
            paths = result["paths"]
            if not edit and not paths:
                self.flash("文件名已符合命名规则")
                return
            details = "\n\n".join(f"{old}\n→ {new}" for old, new in paths)
            if edit:
                details = (
                    f"歌名    {edit[0].strip()}\n歌手    {edit[1].strip()}\n\n"
                    + details
                )
            if inspect_text(
                self,
                "重命名预览",
                f"将重命名 {len(paths)} 个文件。网盘可能同步改名，歌单撤销不恢复文件名。",
                details,
                "确认保存",
            ):
                self.run_task(
                    "正在保存歌曲信息…",
                    "name_tracks",
                    ids,
                    edit=edit,
                    plan=result["plan"],
                    done=saved,
                )

        self.run_task("正在检查文件名…", "name_tracks", ids, edit=edit, done=preview)

    def open_track(self, filename):
        path = Path(filename)
        if not path.is_absolute() or path.suffix.lower() not in AUDIO:
            notice(self, "无法打开", "请选择本地音频文件。")
            return
        try:
            check_location(path)
            available = path.is_file()
        except (OSError, LibraryError):
            available = False
        if not available:
            notice(self, "无法打开", "文件已移动或不可访问，请重新扫描文件夹。")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            notice(self, "无法打开", "请检查系统是否已为此音频格式设置默认播放器。")

    def recycle(self, item):
        filename = item["path"]
        if not QFile.supportsMoveToTrash():
            notice(self, "无法删除", "当前系统不支持回收站。")
            return
        if not notice(
            self,
            "删除本地音乐文件？",
            f"将以下文件移入系统回收站？\n\n{filename}\n\n所有歌单都会失去这个文件，歌单记录保留。网盘可能同步删除。此操作不能在 Manager 中撤销。",
            True,
        ):
            return

        def completed(_):
            self.refresh()
            self.flash("已移入回收站 · 如需恢复，请在系统还原后重新扫描")

        self.run_task(
            "正在校验文件并移入回收站…",
            "recycle_source",
            item["song_id"],
            filename,
            item["sha256"],
            recycle=lambda path: QFile(path).moveToTrash(),
            done=completed,
        )

    def details(self, i):
        track = self.model.rows[i]
        sources = self.sources[track["song_id"]]
        try:
            with Library(self.path) as lib:
                playlists = lib.playlists_for_song(track["song_id"])
        except ERRORS as error:
            notice(self, "加载歌曲详情失败", error_message(error))
            return
        lines = [
            f"艺术家    {track['artist']}",
            "专辑    " + track["album"],
            "",
        ]
        if playlists:
            lines.append(f"所属歌单（{len(playlists)}）")
            lines.extend(f"  •  {p['name']}" for p in playlists)
        else:
            lines.append("所属歌单    暂未加入任何歌单")
        lines.extend(["", "歌曲 ID    " + track["song_id"]])
        for item in sources:
            lines.extend(
                [
                    "",
                    "可用" if item["available"] else "暂不可用",
                    item["path"],
                    f"{item['format'].upper()}    {item['size'] / 1048576:.1f} MB",
                    "SHA-256    " + item["sha256"],
                ]
            )
        inspect_text(self, "歌曲详情", track["title"], "\n".join(lines))

    def import_list(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "导入单个歌单", "", "歌单 (*.json *.csv)"
        )
        if path:
            self.run_task(
                "正在生成匹配预览…",
                "import_playlist",
                self.view,
                path,
                done=lambda report: self.preview(path, report),
            )

    def preview(self, path, report):
        count = len(report["matched"])
        details = []
        for key, text in [
            ("unmatched", "未匹配"),
            ("ambiguous", "多个候选"),
            ("duplicates", "重复歌曲"),
            ("conflicts", "身份有冲突或缺少艺术家"),
        ]:
            for issue in report[key]:
                details.append(f"第 {issue['row']} 行    {text}")
        if report["ok"]:
            summary = f"将替换「{self.heading}」的全部成员顺序。匹配 {count} 首，新增 {len(report['would_add'])} 首，移出 {len(report['would_remove'])} 首。"
            for entry in report["matched"]:
                song = self.songs.get(entry["song_id"])
                if not song:
                    notice(self, "请刷新", "曲库已变化，请刷新后重新预览。")
                    return
                details.append(
                    f"{entry['row']:>3}    {song['title']}    ·    {song['artist']}"
                )
        else:
            summary = f"匹配 {count} 首，另有 {len(details)} 项需处理。请修正后重新导入。当前歌单未修改。"
        if (
            inspect_text(
                self,
                "导入预览",
                summary,
                "\n".join(details),
                "确认替换歌单" if report["ok"] else None,
            )
            and report["ok"]
        ):
            self.run_task(
                "正在校验并提交…",
                "import_playlist",
                self.view,
                path,
                dry_run=False,
                plan=report["plan"],
            )

    def export(self):
        path, fmt = QFileDialog.getSaveFileName(
            self,
            "导出完整歌单（按已保存顺序）",
            "",
            "M3U8 (*.m3u8);;JSON (*.json);;CSV (*.csv)",
            options=QFileDialog.DontConfirmOverwrite,
        )
        if path:
            if not Path(path).suffix:
                path += "." + fmt.split()[0].lower()
            self.run_task(
                "正在导出…",
                "export",
                self.view,
                path,
                done=lambda _: notice(self, "导出成功", path),
            )


def main():
    app = QApplication(sys.argv)
    configure(app)
    default = (
        Path(os.environ.get("LOCALAPPDATA", Path.home()))
        / "MusixManager"
        / "library.db"
    )
    settings = QSettings("Musix", "Desktop")
    path = Path(settings.value("database", str(default)))
    try:
        if not settings.contains("database"):
            path.parent.mkdir(parents=True, exist_ok=True)
            with Library(path, initialize=not path.exists()):
                pass
        with Library(path):
            pass
    except ERRORS as error:
        notice(
            None, "无法打开本地数据库", error_message(error) + "\n请另选 v2 数据库。"
        )
        name, _ = QFileDialog.getOpenFileName(
            None, "打开已有数据库", "", "SQLite (*.db *.sqlite *.sqlite3)"
        )
        if not name:
            return
        path = Path(name)
        try:
            with Library(path):
                pass
        except ERRORS as error:
            notice(None, "打开失败", error_message(error))
            return
        settings.setValue("database", name)
    window = Window(path)
    window.show()
    return app.exec()


if __name__ == "__main__":
    main()
