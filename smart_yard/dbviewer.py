"""Просмотр базы данных SQLite в отдельном окне (только чтение).

Открывается из приложения («Файл → База данных…», Ctrl+D) или отдельно:
    python dbviewer.py [путь_к_файлу.db]
"""
import os
import sqlite3
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QListWidget, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton,
                               QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

LIMIT = 5000  # сколько строк максимум показываем


def open_ro(path):
    """Подключение только для чтения — случайно испортить данные из этого окна нельзя."""
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)


def table_names(con):
    return [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def read_table(con, name):
    cur = con.execute('SELECT * FROM "%s" LIMIT %d' % (name.replace('"', '""'), LIMIT))
    return [d[0] for d in cur.description], cur.fetchall()


def run_query(con, sql):
    cur = con.execute(sql)
    if cur.description is None:
        raise ValueError("Разрешены только запросы на чтение (SELECT)")
    return [d[0] for d in cur.description], cur.fetchmany(LIMIT)


def make_table():
    t = QTableWidget()
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setAlternatingRowColors(True)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    t.verticalHeader().setVisible(False)
    return t


def fill(t, cols, rows):
    t.setSortingEnabled(False)
    t.clear(); t.setColumnCount(len(cols)); t.setRowCount(len(rows)); t.setHorizontalHeaderLabels(cols)
    for i, row in enumerate(rows):
        for j, v in enumerate(row):
            t.setItem(i, j, QTableWidgetItem("" if v is None else str(v)))
    t.resizeColumnsToContents()
    for j in range(len(cols)):  # слишком широкие колонки (длинные хеши, тексты) ограничиваем
        if t.columnWidth(j) > 320: t.setColumnWidth(j, 320)
    t.setSortingEnabled(True)


class DbWindow(QMainWindow):
    def __init__(self, path):
        super().__init__()
        self.path, self.rows, self.cols = None, [], []
        self.resize(1100, 680)

        self.tables = QListWidget(); self.tables.setMaximumWidth(220)
        self.tables.currentTextChanged.connect(self.show_table)

        self.search = QLineEdit(); self.search.setPlaceholderText("Поиск по таблице…")
        self.search.textChanged.connect(self.apply_filter)
        self.info = QLabel()
        refresh = QPushButton("Обновить"); refresh.clicked.connect(self.reload)
        other = QPushButton("Открыть другую БД…"); other.clicked.connect(self.choose_file)
        top = QHBoxLayout(); top.addWidget(self.search, 1); top.addWidget(refresh); top.addWidget(other)
        self.table = make_table()
        data_tab = QWidget(); lay = QVBoxLayout(data_tab); lay.addLayout(top); lay.addWidget(self.table); lay.addWidget(self.info)

        self.sql = QPlainTextEdit(); self.sql.setPlaceholderText("SELECT * FROM users;"); self.sql.setMaximumHeight(110)
        run = QPushButton("Выполнить (Ctrl+Enter)"); run.setShortcut("Ctrl+Return"); run.clicked.connect(self.run_sql)
        self.sql_result = make_table(); self.sql_info = QLabel()
        sql_tab = QWidget(); sl = QVBoxLayout(sql_tab)
        sl.addWidget(self.sql); sl.addWidget(run); sl.addWidget(self.sql_result); sl.addWidget(self.sql_info)

        tabs = QTabWidget(); tabs.addTab(data_tab, "Данные"); tabs.addTab(sql_tab, "SQL-запрос")
        split = QSplitter(); split.addWidget(self.tables); split.addWidget(tabs); split.setStretchFactor(1, 1)
        self.setCentralWidget(split)
        self.open_path(path)

    def open_path(self, path):
        if not os.path.exists(path):
            QMessageBox.warning(self, "База данных", f"Файл не найден:\n{path}\n\nСначала запустите приложение — база создастся сама.")
            return
        self.path = path
        self.setWindowTitle(f"База данных — {os.path.basename(path)}  (только чтение)")
        self.reload()

    def choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Открыть базу данных", "", "SQLite (*.db *.sqlite *.sqlite3);;Все файлы (*)")
        if path: self.open_path(path)

    def reload(self):
        if not self.path: return
        current = self.tables.currentItem().text() if self.tables.currentItem() else None
        try:
            with open_ro(self.path) as con: names = table_names(con)
        except sqlite3.Error as e:
            QMessageBox.warning(self, "База данных", f"Не удалось открыть файл:\n{e}"); return
        self.tables.blockSignals(True); self.tables.clear(); self.tables.addItems(names); self.tables.blockSignals(False)
        if names:
            self.tables.setCurrentRow(names.index(current) if current in names else 0)
            self.show_table(self.tables.currentItem().text())

    def show_table(self, name):
        if not name: return
        try:
            with open_ro(self.path) as con: self.cols, self.rows = read_table(con, name)
        except sqlite3.Error as e:
            self.info.setText(f"Ошибка: {e}"); return
        self.apply_filter()

    def apply_filter(self):
        q = self.search.text().strip().lower()
        rows = [r for r in self.rows if not q or any(q in str(v).lower() for v in r)]
        fill(self.table, self.cols, rows)
        self.info.setText(f"Строк: {len(rows)} из {len(self.rows)}" + (f" (показано не больше {LIMIT})" if len(self.rows) >= LIMIT else ""))

    def run_sql(self):
        sql = self.sql.toPlainText().strip()
        if not sql or not self.path: return
        try:
            with open_ro(self.path) as con: cols, rows = run_query(con, sql)
        except (sqlite3.Error, ValueError) as e:
            self.sql_info.setText(f"Ошибка: {e}"); return
        fill(self.sql_result, cols, rows); self.sql_info.setText(f"Строк: {len(rows)}")


def default_path():
    return os.environ.get("SMART_YARD_DB") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "smart_yard.db")


def main():
    app = QApplication(sys.argv)
    win = DbWindow(sys.argv[1] if len(sys.argv) > 1 else default_path())
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
