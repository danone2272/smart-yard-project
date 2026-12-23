"""Умный двор — десктопное приложение (PySide6 + QtWebEngine).

Flask остаётся «движком» внутри программы: он поднимается на случайном
свободном порту 127.0.0.1 в фоновом потоке и показывается в окне Qt.
Браузер и адрес localhost пользователю больше не нужны.

Запуск:  python desktop.py
"""
import os
import socket
import sys
import threading
import time

from PySide6.QtCore import QStandardPaths, QUrl, Qt, Signal
from PySide6.QtGui import QAction, QDesktopServices, QIcon, QKeySequence
from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMessageBox
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView

from ai_window import AiWindow
from dbviewer import DbWindow

APP_NAME = "Умный двор"
ICON_PATH = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "static", "icon.png")


def prepare_database():
    """В .exe база лежит в профиле пользователя (рядом с exe писать нельзя),
    при запуске из исходников — остаётся smart_yard.db в папке проекта."""
    if getattr(sys, "frozen", False):
        folder = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)
        os.makedirs(folder, exist_ok=True)
        os.environ["SMART_YARD_DB"] = os.path.join(folder, "smart_yard.db")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server():
    """Запускает Flask в фоне. Возвращает (server, port)."""
    from werkzeug.serving import make_server
    from app import create_app  # импорт после prepare_database(): data.py читает SMART_YARD_DB

    port = free_port()
    server = make_server("127.0.0.1", port, create_app(), threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for _ in range(100):  # ждём, пока порт начнёт отвечать (до ~5 с)
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.1).close()
            break
        except OSError:
            time.sleep(0.05)
    return server, port


TOOL_PATHS = ("/app/ai", "/app/db")      # ссылки бокового меню: открывают отдельные окна PySide6, а не страницы


class Page(QWebEnginePage):
    """Внешние ссылки открываем в системном браузере; ссылки инструментов — в отдельных окнах."""

    tool_requested = Signal(str)
    logged_out = Signal()

    def __init__(self, parent, port):
        super().__init__(parent)
        self.port = port

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        local = url.host() == "127.0.0.1" and url.port() == self.port
        if local and url.path() in TOOL_PATHS:
            self.tool_requested.emit(url.path())
            return False
        if local and url.path() in ("/logout", "/admin/logout"):
            self.logged_out.emit()
        if not local and url.scheme() in ("http", "https"):
            QDesktopServices.openUrl(url)
            return False
        return super().acceptNavigationRequest(url, nav_type, is_main_frame)

    def createWindow(self, _type):
        """Ссылки с target=_blank / window.open открываем в этом же окне."""
        return self


class MainWindow(QMainWindow):
    def __init__(self, port):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(ICON_PATH))
        self.resize(1360, 860)
        self.home = QUrl(f"http://127.0.0.1:{port}/")

        self.view = QWebEngineView(self)
        self.view.setPage(Page(self.view, port))
        self.view.setUrl(self.home)
        self.setCentralWidget(self.view)
        self.view.titleChanged.connect(lambda t: self.setWindowTitle(f"{t} — {APP_NAME}" if t else APP_NAME))
        self.view.page().pdfPrintingFinished.connect(self.on_pdf_done)
        self.view.page().profile().downloadRequested.connect(self.on_download)   # без этого файлы с сайта не сохраняются
        self.view.page().tool_requested.connect(self.request_tool)
        self.view.page().logged_out.connect(self.close_tools)

        self._build_menu()   # верхней панели кнопок больше нет: «назад» — стрелка в шапке страницы, Alt+←, боковая кнопка мыши

    def _action(self, menu, text, slot, shortcut=None):
        act = QAction(text, self)
        if shortcut:
            act.setShortcut(QKeySequence(shortcut))
        act.triggered.connect(slot)
        menu.addAction(act)
        return act

    def _build_menu(self):
        file_menu = self.menuBar().addMenu("Файл")
        self._action(file_menu, "Сохранить страницу в PDF…", self.export_pdf, "Ctrl+P")
        self._action(file_menu, "База данных…", lambda: self.request_tool("/app/db"), "Ctrl+D")
        self._action(file_menu, "ИИ-помощник…", lambda: self.request_tool("/app/ai"), "Ctrl+I")
        file_menu.addSeparator()
        self._action(file_menu, "Выход", self.close, "Ctrl+Q")

        nav = self.menuBar().addMenu("Навигация")
        self._action(nav, "На главную", lambda: self.view.setUrl(self.home), "Alt+Home")
        self._action(nav, "Назад", self.view.back, "Alt+Left")
        self._action(nav, "Вперёд", self.view.forward, "Alt+Right")
        self._action(nav, "Обновить", self.view.reload, "F5")

        view_menu = self.menuBar().addMenu("Вид")
        self._action(view_menu, "Увеличить", lambda: self.zoom(+0.1), "Ctrl+=")
        self._action(view_menu, "Уменьшить", lambda: self.zoom(-0.1), "Ctrl+-")
        self._action(view_menu, "Масштаб 100%", lambda: self.view.setZoomFactor(1.0), "Ctrl+0")
        self._action(view_menu, "Во весь экран", self.toggle_fullscreen, "F11")

    def request_tool(self, path):
        """ИИ-помощник и база данных — инструменты администратора: проверяем, что на странице выполнен вход админа."""
        self.view.page().runJavaScript("document.documentElement.dataset.admin || ''", lambda v, p=path: self._open_tool(p, v))

    def _open_tool(self, path, admin):
        if admin != "1":
            QMessageBox.information(self, APP_NAME, "ИИ-помощник и просмотр базы данных доступны администратору.\n"
                                    "Войдите как администратор (ссылка «Администратор» в шапке).")
            return
        (self.open_ai if path == "/app/ai" else self.open_db)()

    def close_tools(self):
        for name in ("db_win", "ai_win"):
            w = getattr(self, name, None)
            if w: w.close()
            setattr(self, name, None)

    def mousePressEvent(self, e):  # боковые кнопки мыши: назад / вперёд
        if e.button() == Qt.MouseButton.BackButton:
            self.view.back()
        elif e.button() == Qt.MouseButton.ForwardButton:
            self.view.forward()
        else:
            super().mousePressEvent(e)

    def open_db(self):
        """Отдельное окно с таблицами базы данных (только чтение)."""
        import data
        if getattr(self, "db_win", None) is None:
            self.db_win = DbWindow(data.DB_PATH)
        self.db_win.reload()
        self.db_win.show(); self.db_win.raise_(); self.db_win.activateWindow()

    def open_ai(self):
        """Отдельное окно ИИ-помощника (умный диспетчер, анализ отзывов, проверка моделей)."""
        import data
        if getattr(self, "ai_win", None) is None:
            self.ai_win = AiWindow(data.DB_PATH)
            self.ai_win.data_changed.connect(self.view.reload)  # после назначения мастера обновляем страницу
        else:
            self.ai_win.retrain()
        self.ai_win.show(); self.ai_win.raise_(); self.ai_win.activateWindow()

    def zoom(self, delta):
        self.view.setZoomFactor(min(3.0, max(0.5, self.view.zoomFactor() + delta)))

    def toggle_fullscreen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def export_pdf(self):
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить в PDF", "smart_yard.pdf", "PDF (*.pdf)")
        if path:
            self.view.page().printToPdf(path)

    def closeEvent(self, e):
        for name in ("db_win", "ai_win"):
            if getattr(self, name, None): getattr(self, name).close()
        super().closeEvent(e)

    def on_download(self, item):
        """Файл, который отдал сайт (резервная копия базы, CSV аналитики, .ics визита): спрашиваем, куда сохранить."""
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить файл", item.downloadFileName() or "file")
        if not path:
            item.cancel()
            return
        item.setDownloadDirectory(os.path.dirname(path))
        item.setDownloadFileName(os.path.basename(path))
        item.isFinishedChanged.connect(lambda: self.statusBar().showMessage(f"Файл сохранён: {path}", 8000))
        item.accept()

    def on_pdf_done(self, path, ok):
        if ok:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        else:
            QMessageBox.warning(self, APP_NAME, "Не удалось сохранить PDF.")


def main():
    # Чтобы WebEngine не ругался на отсутствие GPU на старых машинах:
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "")
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    qt = QApplication(sys.argv)
    qt.setApplicationName(APP_NAME)
    qt.setWindowIcon(QIcon(ICON_PATH))
    prepare_database()
    server, port = start_server()
    window = MainWindow(port)
    window.show()
    code = qt.exec()
    server.shutdown()
    sys.exit(code)


if __name__ == "__main__":
    main()
