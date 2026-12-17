import json
import os
import shutil
from pathlib import Path
from time import monotonic
from unittest.mock import Mock

import numpy as np
import pytest
import soundfile as sf
from PySide6.QtCore import QMimeData, QPointF, Qt, QTimer
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QMenu, QPushButton

from music_manager import Library
from music_manager.desktop import Window, configure


@pytest.fixture(scope="module")
def app():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    application = QApplication.instance() or QApplication([])
    configure(application)
    return application


@pytest.fixture
def window(app, tmp_path):
    path = tmp_path / "library.db"
    folder = tmp_path / "audio"
    folder.mkdir()
    for i, title in enumerate(["first", "second", "third"]):
        sf.write(folder / (title + ".flac"), np.zeros((i + 1) * 8000), 8000)
    shutil.copyfile(folder / "first.flac", folder / "same.flac")
    with Library(path, initialize=True) as lib:
        lib.scan(folder)
        lib.create("测试歌单")
    win = Window(path)
    win.show()
    app.processEvents()
    yield win
    win.close()
    app.processEvents()


def wait_until_idle(win):
    deadline = monotonic() + 8
    while win.job is not None and monotonic() < deadline:
        QTest.qWait(20)
    assert win.job is None


def test_cleanup_missing(window, tmp_path, monkeypatch):
    folder = tmp_path / "audio"
    for name in ("second.flac", "third.flac", "same.flac"):
        (folder / name).rename(tmp_path / name)
    with Library(window.path) as lib:
        lib.scan(folder)
        ids = {r["title"]: r["song_id"] for r in lib.songs()}
        pid = lib.playlists()[0]["id"]
        edit = lib.add(pid, [ids["second"], ids["first"]])
        other = lib.add(lib.create("其他歌单"), [ids["first"]])
        lib.db.execute("UPDATE songs SET title='second' WHERE id=?", (ids["first"],))
        lib.db.commit()
    window.last_edit = edit
    window.undo_btn.setEnabled(True)
    assert not window.cleanup_btn.isVisible()
    window.navigate("missing")
    assert window.cleanup_btn.isVisible()
    assert window.model.rowCount() == 2
    confirm = Mock(return_value=False)
    monkeypatch.setattr("music_manager.desktop.inspect_text", confirm)
    window.table.selectAll()
    actions = []

    def choose():
        menu = QApplication.activePopupWidget()
        actions.extend(a for a in menu.actions() if a.text() == "清理失效记录…")
        menu.close()

    QTimer.singleShot(10, choose)
    window.context(window.table.visualRect(window.model.index(0, 1)).center())
    actions[0].trigger()
    wait_until_idle(window)
    details = confirm.call_args.args[3]
    assert "测试歌单" in details and "third.flac" in details
    assert window.model.rowCount() == 2
    confirm.return_value = True
    window.cleanup_btn.click()
    wait_until_idle(window)
    assert "second.flac" not in confirm.call_args.args[3]
    assert window.model.rowCount() == 1
    assert window.last_edit == edit
    window.cleanup_missing([ids["second"]])
    wait_until_idle(window)
    assert window.model.rowCount() == 0
    assert window.last_edit is None and not window.undo_btn.isEnabled()
    with Library(window.path) as lib:
        assert {r["song_id"] for r in lib.songs()} == {ids["first"]}
        assert (
            lib.db.execute(
                "SELECT position FROM members WHERE playlist_id=?", (pid,)
            ).fetchone()[0]
            == 0
        )
        assert not lib.db.execute("PRAGMA foreign_key_check").fetchall()
        lib.undo(other["operation_id"])
    assert (folder / "first.flac").is_file()
    assert (tmp_path / "second.flac").is_file()


def test_cleanup_rechecks_plan(window, tmp_path):
    from music_manager.errors import LibraryError

    folder = tmp_path / "audio"
    path = folder / "third.flac"
    path.rename(tmp_path / path.name)
    with Library(window.path) as lib:
        lib.scan(folder)
        ids = {r["title"]: r["song_id"] for r in lib.songs()}
        with pytest.raises(LibraryError):
            lib.cleanup_missing([ids["first"]])
        plan = lib.cleanup_missing()["plan"]
        pid = lib.playlists()[0]["id"]
        lib.add(pid, [ids["third"]])
        with pytest.raises(LibraryError):
            lib.cleanup_missing(plan=plan)
        selection = [ids["third"]]
        plan = lib.cleanup_missing(selection)["plan"]
        (tmp_path / path.name).rename(path)
        with pytest.raises(LibraryError):
            lib.cleanup_missing(selection, plan=plan)
        assert lib.playlists_for_song(ids["third"])
        assert path.is_file()


def test_browse(window):
    assert window.model.rowCount() == 3
    window.nav["copies"].click()
    assert window.model.rowCount() == 1
    window.nav["all"].click()
    window.search.setText("SECOND")
    QTest.qWait(220)
    assert window.model.rowCount() == 1
    assert window.model.index(0, 1).data() == "second"
    window.search.setText("no match")
    QTest.qWait(220)
    assert window.empty.isVisible()
    window.empty_action.click()
    QTest.qWait(220)
    assert window.model.rowCount() == 3


def open_action(window, row):
    actions = []

    def inspect_menu():
        menu = QApplication.activePopupWidget()
        actions.extend(menu.actions())
        menu.close()

    QTimer.singleShot(10, inspect_menu)
    point = window.table.visualRect(window.model.index(row, 1)).center()
    window.table.customContextMenuRequested.emit(point)
    assert actions[0].text() == "打开"
    return actions[0]


def test_open_only_right_clicked_track(window, monkeypatch):
    services = Mock()
    monkeypatch.setattr("music_manager.desktop.QDesktopServices", services)
    window.table.selectAll()
    for row in (1, 0):
        action = open_action(window, row)
        assert action.isEnabled()
        action.trigger()
    opened = [call.args[0] for call in services.openUrl.call_args_list]
    assert len(opened) == 2 and all(url.isLocalFile() for url in opened)
    assert [Path(url.toLocalFile()) for url in opened] == [
        Path(window.model.rows[row]["path"]) for row in (1, 0)
    ]
    assert len(window.selected_ids()) == 3


def test_edit_track_preview_cancel_and_save(window, tmp_path, monkeypatch):
    preview = Mock(side_effect=[False, True])
    monkeypatch.setattr("music_manager.desktop.inspect_text", preview)
    errors = Mock()
    monkeypatch.setattr("music_manager.desktop.notice", errors)
    original = tmp_path / "audio" / "second.flac"
    data = original.read_bytes()
    track = window.model.rows[1]

    def fill():
        dialog = QApplication.activeModalWidget()
        title, artist = dialog.findChildren(QLineEdit)
        title.setText("新标题")
        artist.setText("歌手")
        dialog.accept()

    for accepted in (False, True):
        QTimer.singleShot(20, fill)
        window.edit_track(track)
        wait_until_idle(window)
        assert "新标题 - 歌手.flac" in preview.call_args.args[3]
        assert original.exists() != accepted
        errors.assert_not_called()
    assert (original.parent / "新标题 - 歌手.flac").read_bytes() == data
    updated = window.songs[track["song_id"]]
    assert (updated["title"], updated["artist"]) == ("新标题", "歌手")


def test_open_track_errors(window, tmp_path, monkeypatch):
    messages = []
    services = Mock()
    services.openUrl.return_value = False
    monkeypatch.setattr(
        "music_manager.desktop.notice", lambda _, title, msg: messages.append(msg)
    )
    monkeypatch.setattr("music_manager.desktop.QDesktopServices", services)
    path = tmp_path / "audio" / "second.flac"
    window.open_track(path)
    assert "默认播放器" in messages[-1]
    path.rename(tmp_path / "moved.flac")
    window.open_track(path)
    assert "重新扫描" in messages[-1]
    window.open_track(window.path)
    assert len(messages) == 3
    services.openUrl.assert_called_once()
    with Library(window.path) as lib:
        lib.scan(path.parent)
    window.navigate("missing")
    assert not open_action(window, 0).isEnabled()


def test_details_show_current_playlists_for_song(window, monkeypatch):
    shown = []
    monkeypatch.setattr(
        "music_manager.desktop.inspect_text",
        lambda parent, title, summary, details: shown.append(details),
    )
    window.navigate("copies")
    song = window.model.rows[0]["song_id"]
    window.details(0)
    assert "暂未加入任何歌单" in shown[-1]
    with Library(window.path) as lib:
        a = lib.create("A 歌单")
        b = lib.create("B 歌单")
        lib.add(b, [song])
        lib.add(a, [song])
    window.navigate(b)
    window.table.doubleClicked.emit(window.model.index(0, 1))
    assert "所属歌单（2）\n  •  A 歌单\n  •  B 歌单" in shown[-1]
    assert "测试歌单" not in shown[-1]
    with Library(window.path) as lib:
        lib.remove(a, [song])
        lib.rename(b, "改名后")
    window.details(0)
    assert "所属歌单（1）\n  •  改名后" in shown[-1]
    assert "A 歌单" not in shown[-1]


def test_sidebar_rename_targets_clicked_playlist_and_supports_undo(window, monkeypatch):
    key = next(iter(window.playlists))
    with Library(window.path) as lib:
        lib.add(key, list(window.songs))
        before = lib.playlist(key)
        other = lib.create("另一个歌单")
    window.navigate(other)
    button = next(
        b
        for b in window.lists.findChildren(QPushButton)
        if b.property("playlistId") == key
    )
    assert button.contextMenuPolicy() == Qt.ActionsContextMenu
    action = button.actions()[0]
    assert action.text() == "重命名歌单"
    prompt = Mock(return_value=("新名字", True))
    monkeypatch.setattr("music_manager.desktop.QInputDialog.getText", prompt)
    action.trigger()
    wait_until_idle(window)
    assert prompt.call_args.kwargs["text"] == before["name"]
    assert window.view == other and window.heading == "另一个歌单"
    assert window.playlists[key]["name"] == "新名字"
    with Library(window.path) as lib:
        assert lib.playlist(key) == {**before, "name": "新名字"}
    monkeypatch.setattr("music_manager.desktop.notice", lambda *args: True)
    window.undo_btn.click()
    wait_until_idle(window)
    assert window.view == key and window.heading == before["name"]
    assert not window.nav["inbox"].actions()


def test_playlist_operations(window):
    key = next(iter(window.playlists))
    window.lists.findChild(QPushButton).click()
    assert window.view == key and window.empty.isVisible()
    keys = list(window.songs)
    window.run_task("添加", "add", key, keys)
    wait_until_idle(window)
    assert window.model.rowCount() == 3
    window.table.selectRow(1)
    window.up.click()
    wait_until_idle(window)
    assert window.selected_ids() == [keys[1]]
    with Library(window.path) as lib:
        assert lib.playlist(key)["tracks"][0]["song_id"] == keys[1]
    QTimer.singleShot(10, lambda: QApplication.activeModalWidget().buttons()[0].click())
    window.undo_btn.click()
    wait_until_idle(window)
    with Library(window.path) as lib:
        assert [r["song_id"] for r in lib.playlist(key)["tracks"]] == keys


def test_preview_and_apply(window, tmp_path):
    key = next(iter(window.playlists))
    window.navigate(key)
    path = tmp_path / "order.json"
    ids = list(window.songs)[::-1]
    path.write_text(json.dumps([{"song_id": k} for k in ids]))
    with Library(window.path) as lib:
        report = lib.import_playlist(key, path)
        assert not lib.playlist(key)["tracks"]

    def accept():
        dialog = QApplication.activeModalWidget()
        for btn in dialog.findChildren(QPushButton):
            if btn.text() == "确认替换歌单":
                btn.click()
                return
        dialog.reject()

    QTimer.singleShot(10, accept)
    window.preview(path, report)
    wait_until_idle(window)
    assert [r["song_id"] for r in window.model.rows] == ids
    with Library(window.path) as lib:
        assert [r["song_id"] for r in lib.playlist(key)["tracks"]] == ids


def test_snapshot_button(window, tmp_path, monkeypatch):
    target = tmp_path / "全库.musix.json"
    replies = []
    monkeypatch.setattr(
        "music_manager.desktop.QFileDialog.getSaveFileName",
        lambda *a, **kw: (str(target), ""),
    )
    monkeypatch.setattr("music_manager.desktop.notice", lambda *a: replies.append(a[1]))
    window.search.setText("no match")
    window.snapshot_btn.click()
    wait_until_idle(window)
    assert replies == ["全库导出成功"]
    data = json.loads(target.read_bytes())
    assert len(data["songs"]) == 3
    assert data["playlists"][0]["name"] == "测试歌单"


def test_drag_and_delete_confirmation(window, monkeypatch):
    key = next(iter(window.playlists))
    window.table.selectRow(0)
    target = window.lists.findChild(QPushButton)
    assert window.table.dragEnabled() and target.acceptDrops()
    assert target.property("playlistId") == key
    ids = window.selected_ids()
    drag_to(window, target, Qt.NoModifier)
    wait_until_idle(window)
    window.navigate(key)
    assert [r["song_id"] for r in window.rows] == ids
    item = window.sources[ids[0]][0]
    seen = []

    def cancel(parent, title, text, ask):
        seen.append((item["path"] in text, ask))
        return False

    monkeypatch.setattr("music_manager.desktop.notice", cancel)
    window.recycle(item)
    assert seen == [(True, True)] and not window.job
    assert os.path.isfile(item["path"])


def drag_to(window, target, modifiers):
    class Enter(QDragEnterEvent):
        def source(self):
            return window.table

    class Drop(QDropEvent):
        def source(self):
            return window.table

    mime = QMimeData()
    mime.setData("application/x-musix-tracks", b"1")
    window.table.dragged = tuple(window.selected_ids())
    for cls in (Enter, Drop):
        event = cls(
            QPointF(4, 4), Qt.CopyAction | Qt.MoveAction, mime, Qt.LeftButton, modifiers
        )
        assert window.eventFilter(target, event) and event.isAccepted()
        assert event.dropAction() == (Qt.MoveAction if modifiers else Qt.CopyAction)
    window.table.dragged = ()


def test_shift_drag_between_playlists(window, monkeypatch):
    a = next(iter(window.playlists))
    ids = list(window.songs)
    with Library(window.path) as lib:
        b = lib.create("目标")
        lib.add(a, ids)
    window.navigate(a)
    window.table.selectRow(1)
    target = next(
        btn
        for btn in window.lists.findChildren(QPushButton)
        if btn.property("playlistId") == b
    )
    drag_to(window, target, Qt.ShiftModifier)
    wait_until_idle(window)
    assert window.playlists[b]["total"] == 1 and window.playlists[a]["total"] == 2
    monkeypatch.setattr("music_manager.desktop.notice", lambda *args: True)
    window.undo_btn.click()
    wait_until_idle(window)
    assert window.playlists[b]["total"] == 0 and window.playlists[a]["total"] == 3


def displayed(window):
    return [row["song_id"] for row in window.model.rows]


def test_add_menu_skips_existing_tracks_and_preserves_undo(window, monkeypatch):
    notice = Mock(return_value=True)
    monkeypatch.setattr("music_manager.desktop.notice", notice)
    target = next(iter(window.playlists))
    ids = displayed(window)
    with Library(window.path) as lib:
        lib.add(target, [ids[1]])
        before = lib.playlist(target)["tracks"]

    def add_selection():
        menu = QMenu()
        window.add_actions(menu)
        menu.actions()[-1].trigger()
        wait_until_idle(window)

    window.table.selectAll()
    add_selection()
    assert "成功添加 2 首，已存在 1 首" in window.status.text()
    with Library(window.path) as lib:
        tracks = lib.playlist(target)["tracks"]
        assert tracks[:1] == before
        assert [t["song_id"] for t in tracks[1:]] == [ids[0], ids[2]]
    window.table.selectRow(1)
    add_selection()
    assert "成功添加 0 首，已存在 1 首" in window.status.text()
    notice.assert_not_called()
    with Library(window.path) as lib:
        assert lib.playlist(target)["tracks"] == tracks
    window.undo_btn.click()
    wait_until_idle(window)
    with Library(window.path) as lib:
        assert lib.playlist(target)["tracks"] == before


def test_inbox_watcher_drag_and_menu(window, tmp_path, monkeypatch):
    errors = []
    monkeypatch.setattr(
        "music_manager.desktop.notice", lambda *args: errors.append(args[2])
    )
    dest = tmp_path / "library"
    src = tmp_path / "inbox" / "album"
    dest.mkdir()
    src.mkdir(parents=True)
    local = dest / "local.flac"
    sf.write(local, np.zeros(3000), 8000)
    with Library(window.path) as lib:
        lib.scan(dest)
    window.nav["inbox"].click()
    wait_until_idle(window)
    assert window.heading == "待整理" and len(displayed(window)) == 1
    assert window.model.index(0, 4).data() == "library · FLAC"
    window.table.selectRow(0)
    selected = window.selected_ids()
    incoming = src / "incoming.flac"
    sf.write(incoming, np.zeros(3100), 8000)
    deadline = monotonic() + 6
    while len(displayed(window)) < 2 and monotonic() < deadline:
        QTest.qWait(40)
    wait_until_idle(window)
    assert not errors and len(displayed(window)) == 2
    assert window.selected_ids() == selected
    assert window.model.index(0, 4).data() == "inbox · FLAC"
    window.table.selectRow(0)
    drag_to(window, window.lists.findChild(QPushButton), Qt.NoModifier)
    wait_until_idle(window)
    assert not incoming.exists() and (dest / incoming.name).exists()
    assert len(displayed(window)) == 1
    window.table.selectRow(0)
    menu = QMenu()
    window.add_actions(menu)
    menu.actions()[-1].trigger()
    wait_until_idle(window)
    assert local.is_file() and window.empty.isVisible()
    assert next(iter(window.playlists.values()))["total"] == 2
    assert not errors


def test_inbox_new_playlist_and_normal_add(window, tmp_path, monkeypatch):
    errors = []
    monkeypatch.setattr(
        "music_manager.desktop.notice", lambda *args: errors.append(args[2])
    )
    dest = tmp_path / "library"
    src = tmp_path / "inbox"
    dest.mkdir()
    src.mkdir()
    song = src / "incoming.flac"
    sf.write(song, np.zeros(5000), 8000)
    with Library(window.path) as lib:
        lib.scan(src)
    window.navigate("all")
    key = next(iter(window.playlists))
    window.table.selectRow(
        next(i for i, r in enumerate(window.model.rows) if r["title"] == "incoming")
    )
    window.drop_tracks(key, window.selected_ids(), False)
    wait_until_idle(window)
    assert song.exists()
    window.navigate("inbox")
    wait_until_idle(window)
    window.table.selectRow(0)
    menu = QMenu()
    window.add_actions(menu)
    monkeypatch.setattr(
        "music_manager.desktop.QInputDialog.getText", lambda *args: ("新收藏", True)
    )
    menu.actions()[0].trigger()
    wait_until_idle(window)
    assert not errors
    assert window.heading == "新收藏" and len(displayed(window)) == 1
    assert not song.exists() and (dest / song.name).exists()
    window.navigate("inbox")
    wait_until_idle(window)
    assert not displayed(window)


def populate(window):
    key = next(iter(window.playlists))
    ids = list(window.songs)[::-1]
    with Library(window.path) as lib:
        lib.add(key, ids)
    window.navigate(key)
    return key, ids


def drag_rows(window, indices, gap):
    table = window.table
    table.dragged = tuple(displayed(window)[i] for i in indices)

    class Enter(QDragEnterEvent):
        def source(self):
            return table

    class Drop(QDropEvent):
        def source(self):
            return table

    y = table.rowViewportPosition(gap - 1) + table.rowHeight(gap - 1) - 3 if gap else 3
    mime = QMimeData()
    mime.setData("application/x-musix-tracks", b"1")
    args = (
        QPointF(30, y),
        Qt.CopyAction | Qt.MoveAction,
        mime,
        Qt.LeftButton,
        Qt.NoModifier,
    )
    enter = Enter(*args)
    table.dragEnterEvent(enter)
    assert enter.isAccepted() and not table.marker.isHidden()
    drop = Drop(*args)
    table.dropEvent(drop)
    assert drop.isAccepted() and drop.dropAction() == Qt.MoveAction
    assert table.marker.isHidden() and not table.edge_scroll.isActive()
    table.dragged = ()
    wait_until_idle(window)


def test_custom_drop_persists_and_undo_preserves_times(window, monkeypatch):
    key, ids = populate(window)
    assert "自定义排序" in window.sort.text() and displayed(window) == ids
    with Library(window.path) as lib:
        before = lib.playlist(key)
    drag_rows(window, [0], 3)
    assert displayed(window) == ids[1:] + ids[:1]
    assert window.selected_ids() == ids[:1]
    with Library(window.path) as lib:
        saved = lib.playlist(key)["tracks"]
        assert [r["song_id"] for r in saved] == displayed(window)
        assert {r["song_id"]: (r["added_at"], r["batch_rank"]) for r in saved} == {
            r["song_id"]: (r["added_at"], r["batch_rank"]) for r in before["tracks"]
        }
    reopened = Window(window.path)
    reopened.navigate(key)
    assert displayed(reopened) == displayed(window)
    reopened.close()
    monkeypatch.setattr("music_manager.desktop.notice", lambda *a: True)
    window.undo_btn.click()
    wait_until_idle(window)
    assert displayed(window) == ids


def test_rule_drop_is_session_only(window, tmp_path):
    key, ids = populate(window)
    for rule in ("title", "artist", "album", "duration", "added", "newest", "format"):
        window.set_order(rule)
        original = displayed(window)
        drag_rows(window, [0, 2], 0)
        moved = [original[0], original[2], original[1]]
        assert displayed(window) == moved and "临时" in window.sort.text()
        window.refresh()
        assert displayed(window) == moved
        window.navigate("all")
        window.navigate(key)
        assert displayed(window) == moved
        window.set_order("manual")
        assert displayed(window) == ids
        window.set_order(rule)
        assert displayed(window) == original
    drag_rows(window, [2], 0)
    assert not window.last_edit
    with Library(window.path) as lib:
        target = tmp_path / "temporary.musix.json"
        lib.export_snapshot(target)
        exported = json.loads(target.read_bytes())["playlists"][0]
        assert [t["song_id"] for t in exported["tracks"]] == ids
    reopened = Window(window.path)
    reopened.navigate(key)
    reopened.set_order("format")
    assert displayed(reopened) == ids and "临时" not in reopened.sort.text()
    reopened.close()


def test_filtered_drag_keeps_hidden_slots(window):
    key, ids = populate(window)
    window.search.setText("ir")  # third and first, second stays hidden
    window.filter_rows()
    assert displayed(window) == [ids[0], ids[2]]
    drag_rows(window, [1], 0)
    window.search.clear()
    window.filter_rows()
    assert displayed(window) == ids[::-1]
    with Library(window.path) as lib:
        assert [t["song_id"] for t in lib.playlist(key)["tracks"]] == ids[::-1]


def test_stale_drop_does_not_overwrite_other_order(window, monkeypatch):
    key, ids = populate(window)
    with Library(window.path) as lib:
        lib.reorder(key, ids[::-1])
    messages = []
    monkeypatch.setattr(
        "music_manager.desktop.notice", lambda *a: messages.append(a[2])
    )
    drag_rows(window, [1], 0)
    assert "conflict" in messages[0]
    assert displayed(window) == ids[::-1]
