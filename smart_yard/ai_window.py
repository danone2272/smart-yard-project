"""Окно «ИИ-помощник» (нативные виджеты PySide6): умный диспетчер заявок, анализ отзывов, проверка моделей.
Открывается из приложения (кнопка «🤖 ИИ-помощник», Ctrl+I) или отдельно:  python ai_window.py [путь.db]"""
import html
import os
import sqlite3
import sys
from datetime import datetime, timedelta

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QApplication, QComboBox, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
                               QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

from ai import db as aidb, evaluation, reviews as rv
from ai.forecast import Forecaster, describe, human
from ai.patterns import find_patterns
from ai.models import CONF_MIN, PRIO_NAMES, Dispatcher, Sentiment
from dbviewer import fill, make_table

def esc(v):
    """Экранирует текст для HTML; None (например, «не распознано») показывается как «—»."""
    return html.escape("—" if v is None else str(v))

SLA = {"high": 24, "mid": 72, "low": 168}   # как в data.SLA_HOURS
LEVEL_BG = {"good": "#dcefd6", "warn": "#fff1c9", "bad": "#fbe0dc", "few": "#e6e6e6", "none": "#e6e6e6"}
LIMITS = ("Модель обучена на небольшом наборе заявок (около 130 примеров + заявки из БД), поэтому знает только 11 известных категорий, "
          "хуже понимает опечатки, сленг и заявки сразу про несколько проблем. При низкой уверенности ИИ прямо пишет «не уверен» — "
          "тогда заявку нужно проверить вручную. Приоритет определяется по словам-признакам срочности и может ошибаться; "
          "итоговое решение всегда принимает человек.")


def words_html(pairs):
    return ", ".join(f"<b>{esc(w)}</b> (+{c})" for w, c in pairs) or "—"


class AiWindow(QMainWindow):
    data_changed = Signal()   # после назначения мастера — чтобы основное окно обновило страницу

    def __init__(self, path):
        super().__init__()
        self.path, self.current_req, self.requests, self.masters, self.reviews, self.summary = path, None, [], [], [], {}
        self.setWindowTitle("ИИ-помощник — Умный двор"); self.resize(1320, 820)
        tabs = QTabWidget()
        tabs.addTab(self._build_dispatcher(), "Умный диспетчер")
        tabs.addTab(self._build_reviews(), "Анализ отзывов")
        tabs.addTab(self._build_patterns(), "Закономерности и сроки")
        tabs.addTab(self._build_check(), "Проверка моделей")
        self.setCentralWidget(tabs)
        self.retrain()

    # ------------------------------------------------------------------ данные / обучение
    def retrain(self):
        if not os.path.exists(self.path):
            QMessageBox.warning(self, "ИИ-помощник", f"Файл базы не найден:\n{self.path}\n\nСначала запустите приложение."); return
        try:
            con = aidb.connect(self.path)
            try:
                self.requests, self.masters, self.reviews = aidb.load_requests(con), aidb.load_masters(con), aidb.load_reviews(con)
                self.raw = aidb.load_requests_raw(con)
            finally: con.close()
        except sqlite3.Error as e:
            QMessageBox.warning(self, "ИИ-помощник", f"Не удалось прочитать базу:\n{e}"); return
        self.disp = Dispatcher().fit(self.requests); self.sent = Sentiment().fit(self.reviews)
        self.summary = rv.summarize(self.sent, self.reviews, [m["name"] for m in self.masters])
        self.history = aidb.history_hours(self.raw); self.forecaster = Forecaster().fit(self.history)
        self._fill_requests(); self._fill_review_table(); self._fill_patterns()
        self.statusBar().showMessage(f"Модели обучены: примеров для заявок — {self.disp.n_builtin} встроенных + {self.disp.n_db} из БД; "
                                     f"отзывов в БД — {len(self.reviews)}")

    # ------------------------------------------------------------------ вкладка 1: диспетчер
    def _build_dispatcher(self):
        self.req_box = QComboBox(); self.req_box.currentIndexChanged.connect(self.pick_request)
        self.text = QPlainTextEdit(); self.text.setPlaceholderText("Опишите проблему своими словами, например: «Прорвало трубу в подвале, вода хлещет»")
        self.text.setMaximumHeight(110)
        go = QPushButton("Проанализировать заявку"); go.clicked.connect(self.analyze)
        g1 = QGroupBox("1. Заявка"); l1 = QVBoxLayout(g1)
        l1.addWidget(QLabel("Выберите заявку из базы или введите свой текст:")); l1.addWidget(self.req_box); l1.addWidget(self.text); l1.addWidget(go)

        self.lbl_cat, self.lbl_prio = QLabel("—"), QLabel("—")
        for lb in (self.lbl_cat, self.lbl_prio): lb.setTextFormat(Qt.TextFormat.RichText); lb.setStyleSheet("font-size:15px")
        self.cat_table = QTableWidget(0, 2); self.cat_table.setHorizontalHeaderLabels(["Вероятные категории", "Вероятность"])
        self.cat_table.horizontalHeader().setStretchLastSection(True); self.cat_table.setColumnWidth(0, 220); self.cat_table.setMaximumHeight(130)
        g2 = QGroupBox("2. Результат ИИ"); l2 = QVBoxLayout(g2)
        l2.addWidget(self.lbl_cat); l2.addWidget(self.lbl_prio); l2.addWidget(self.cat_table)

        self.cand_table = make_table()
        self.btn_assign = QPushButton("Назначить выбранного мастера на заявку"); self.btn_assign.setEnabled(False)
        self.btn_assign.clicked.connect(self.assign)
        g3 = QGroupBox("3. Рекомендуемые мастера (чем выше итог, тем лучше)"); l3 = QVBoxLayout(g3)
        l3.addWidget(self.cand_table); l3.addWidget(self.btn_assign)

        self.explain = QTextBrowser(); self.explain.setOpenLinks(False)
        self.explain.setHtml("<h3>Почему ИИ так решил</h3><p>Здесь появится объяснение: по каким словам определена категория, "
                             "какие похожие заявки найдены, на каких данных построена оценка мастеров и какие есть ограничения.</p>")
        left = QWidget(); ll = QVBoxLayout(left); ll.addWidget(g1); ll.addWidget(g2); ll.addWidget(g3)
        sp = QSplitter(); sp.addWidget(left); sp.addWidget(self.explain); sp.setStretchFactor(0, 3); sp.setStretchFactor(1, 2)
        return sp

    def _fill_requests(self):
        self.req_box.blockSignals(True); self.req_box.clear(); self.req_box.addItem("— ввести свой текст —")
        for r in self.requests: self.req_box.addItem(f"№{r['id']:04d} · {r['title']} · {r['status']}" + (f" · {r['master']}" if r["master"] else ""))
        self.req_box.blockSignals(False); self.current_req = None

    def pick_request(self, i):
        self.current_req = self.requests[i - 1] if i > 0 else None
        if self.current_req:
            r = self.current_req; t = r["title"]
            if r["text"] and r["text"].strip(". ") != t: t += ". " + r["text"]
            self.text.setPlainText(t)

    def analyze(self):
        text = self.text.toPlainText().strip()
        if not text:
            QMessageBox.information(self, "ИИ-помощник", "Введите текст заявки или выберите её из списка."); return
        res = self.disp.predict(text)
        self.cat_table.setRowCount(0); self.cand_table.setRowCount(0); self.cand_table.setColumnCount(0); self.btn_assign.setEnabled(False)
        if res["empty"]:
            self.lbl_cat.setText("<b>Категория:</b> не удалось определить"); self.lbl_prio.setText("<b>Приоритет:</b> не удалось определить")
            self.explain.setHtml("<h3>ИИ не смог разобрать заявку</h3><p>В тексте нет слов, которые модель знает. Опишите проблему "
                                 "подробнее (что сломано и где).</p><p><i>Ограничения:</i> " + esc(LIMITS) + "</p>"); return
        warn = " &nbsp;<span style='color:#c4412b'>⚠ не уверен — проверьте вручную</span>" if res["uncertain"] else ""
        self.lbl_cat.setText(f"<b>Категория:</b> {esc(res['category'])} — {res['cat_conf']:.0%}{warn}")
        self.lbl_prio.setText(f"<b>Приоритет:</b> {PRIO_NAMES[res['priority']]} — {res['prio_conf']:.0%}")
        self.cat_table.setRowCount(len(res["cat_top"]))
        for i, (name, p) in enumerate(res["cat_top"]):
            self.cat_table.setItem(i, 0, QTableWidgetItem(name))
            bar = QProgressBar(); bar.setRange(0, 100); bar.setValue(int(round(p * 100))); self.cat_table.setCellWidget(i, 1, bar)
        pos = {n: s["pos_share"] for n, s in self.summary.items() if s["n"]}
        cands, w = self.disp.recommend(self.masters, res["category"], res["priority"], pos)
        cols = ["Мастер", "Итог", "Специальность", "Совпадение", "Рейтинг", "Нагрузка", "Статус", "Отзывы"]
        rows = [(c["name"], f"{c['score']:.2f}", c["specialty"], {1.0: "точное", 0.5: "смежное", 0.0: "нет"}[c["match"]], c["rating"],
                 f"{c['load']} акт.", c["status"], f"{pos[c['name']]:.0%} позитивных" if c["name"] in pos else "нет данных") for c in cands]
        fill(self.cand_table, cols, rows); self.cand_table.setSortingEnabled(False)
        if rows: self.cand_table.selectRow(0)
        self.btn_assign.setEnabled(bool(self.current_req) and bool(rows) and self.text.toPlainText().strip() != "")
        self.explain.setHtml(self._explain_html(res, cands, w))

    def _explain_html(self, res, cands, w):
        h = [f"<h3>Почему ИИ так решил</h3><p><b>Категория «{esc(res['category'])}»</b> — модель опиралась на слова заявки "
             f"(в скобках вес слова):<br>{words_html(res['why_cat'])}</p>",
             f"<p><b>Приоритет «{PRIO_NAMES[res['priority']]}»</b> — слова-признаки:<br>{words_html(res['why_prio'])}</p>"]
        if res["unknown"]: h.append("<p>Слова, которых модель не знает (не учитывались): " + esc(", ".join(res["unknown"])) + ".</p>")
        if res["similar"]:
            h.append("<p><b>Похожие заявки из обучающих данных:</b></p><ul>" + "".join(
                f"<li>«{esc(t)}» → {esc(c)} (сходство {s:.0%})</li>" for t, c, s in res["similar"]) + "</ul>")
        fc = self.forecaster.predict(res["category"])
        h.append("<p><b>Прогноз срока.</b> " + esc(describe(fc)) + "</p>")
        h.append(f"<p><b>На каких данных построена рекомендация.</b> Модель обучена на {self.disp.n_builtin} размеченных примерах и "
                 f"{self.disp.n_db} заявках из базы (категории: {len(self.disp.counts)}). Мастера оцениваются по данным БД: специальность, "
                 f"рейтинг, число активных заявок, статус и доля положительных отзывов (по тексту отзывов, определяет ИИ).</p>")
        names = dict(match="совпадение специальности", rating="рейтинг", load="нагрузка", avail="доступность", reviews="отзывы")
        h.append("<p><b>Формула итога</b>" + (" (приоритет высокий — важнее, чтобы мастер был свободен)" if res["priority"] == "high" else "") +
                 ": " + " + ".join(f"{int(v * 100)}%·{names[k]}" for k, v in w.items()) + "</p>")
        if cands and cands[0]["match"] == 0:
            h.append("<p style='color:#c4412b'><b>Внимание:</b> в базе нет мастера нужной или смежной специальности — рекомендация ориентировочная.</p>")
        h.append("<p><b>Ограничения.</b> " + esc(LIMITS) + f" (порог уверенности — {CONF_MIN:.0%})</p>")
        return "".join(h)

    def assign(self):
        row = self.cand_table.currentRow()
        if not self.current_req or row < 0: return
        name = self.cand_table.item(row, 0).text(); rid = self.current_req["id"]
        if QMessageBox.question(self, "Назначить мастера", f"Назначить «{name}» на заявку №{rid:04d}?") != QMessageBox.StandardButton.Yes: return
        try: aidb.assign_master(self.path, rid, name)
        except (sqlite3.Error, ValueError) as e:
            QMessageBox.warning(self, "ИИ-помощник", f"Не удалось назначить мастера:\n{e}"); return
        QMessageBox.information(self, "ИИ-помощник", f"Мастер «{name}» назначен на заявку №{rid:04d}.")
        self.data_changed.emit(); self.retrain()

    # ------------------------------------------------------------------ вкладка 2: отзывы
    def _build_reviews(self):
        self.rev_table = make_table(); self.rev_table.currentCellChanged.connect(lambda r, *_: self.show_master(r))
        self.rev_detail = QTextBrowser()
        demo = QPushButton("Загрузить демо-отзывы"); demo.clicked.connect(self.demo_load)
        undemo = QPushButton("Удалить демо-отзывы"); undemo.clicked.connect(self.demo_remove)
        refresh = QPushButton("Обновить"); refresh.clicked.connect(self.retrain)
        bar = QHBoxLayout(); [bar.addWidget(b) for b in (demo, undemo, refresh)]; bar.addStretch(1)
        self.tone_in = QLineEdit(); self.tone_in.setPlaceholderText("Проверьте тональность любого отзыва: например «Не плохо, но мастер опоздал»")
        self.tone_in.returnPressed.connect(self.check_tone)
        tb = QPushButton("Определить тональность"); tb.clicked.connect(self.check_tone)
        row = QHBoxLayout(); row.addWidget(self.tone_in, 1); row.addWidget(tb)
        self.tone_out = QLabel(); self.tone_out.setTextFormat(Qt.TextFormat.RichText); self.tone_out.setWordWrap(True)
        top = QWidget(); tl = QVBoxLayout(top); tl.addLayout(bar); tl.addWidget(self.rev_table); tl.addLayout(row); tl.addWidget(self.tone_out)
        sp = QSplitter(Qt.Orientation.Vertical); sp.addWidget(top); sp.addWidget(self.rev_detail); sp.setStretchFactor(0, 2); sp.setStretchFactor(1, 3)
        return sp

    def _fill_review_table(self):
        cols = ["Мастер", "Отзывов", "Средняя оценка", "Позитивных", "Тренд", "Вывод ИИ"]
        rows = []
        for m in self.masters:
            s = self.summary.get(m["name"], {"n": 0, "verdict": "Нет отзывов", "level": "none"})
            rows.append((m["name"], s["n"], s.get("avg", "—"), f"{s['pos_share']:.0%}" if s["n"] else "—", s.get("trend", "—"), s["verdict"]))
        fill(self.rev_table, cols, rows); self.rev_table.setSortingEnabled(False)
        for i, m in enumerate(self.masters):
            bg = QColor(LEVEL_BG[self.summary.get(m["name"], {"level": "none"})["level"]])
            for j in range(len(cols)):
                it = self.rev_table.item(i, j); it.setBackground(bg); it.setForeground(QColor("#222"))
        self.rev_table.setColumnWidth(5, 360)
        if rows: self.rev_table.selectRow(0); self.show_master(0)
        else: self.rev_detail.setHtml("<p>Мастеров нет.</p>")

    def show_master(self, row):
        if row < 0 or row >= len(self.masters): return
        name = self.masters[row]["name"]; s = self.summary[name]
        if not s["n"]:
            self.rev_detail.setHtml(f"<h3>{esc(name)}</h3><p>Отзывов пока нет. Оставьте отзывы в приложении (страница мастера или выполненная заявка) "
                                    "или нажмите «Загрузить демо-отзывы».</p>"); return
        h = [f"<h3>{esc(name)} — {esc(s['verdict'])}</h3>",
             f"<p>Отзывов: <b>{s['n']}</b>, средняя оценка: <b>{s['avg']}</b>, положительных по тексту: <b>{s['pos_share']:.0%}</b>, тренд: <b>{esc(s['trend'])}</b>.</p>",
             f"<p><b>Что хвалят</b> (слова из отзывов, которые тянут к положительной тональности): {esc(', '.join(s['praise']) or '—')}<br>"
             f"<b>На что жалуются:</b> {esc(', '.join(s['complaints']) or '—')}</p>"]
        if s["note"]: h.append(f"<p style='color:#c4412b'>⚠ {esc(s['note'])}</p>")
        h.append("<table border=1 cellspacing=0 cellpadding=4><tr><th>Дата</th><th>Оценка</th><th>Тональность по тексту (ИИ)</th><th>Отзыв</th></tr>")
        for i in reversed(s["items"]):
            h.append(f"<tr><td>{esc(i['created_at'][:10])}</td><td>{'★' * i['rating']}</td><td>{esc(i['tone'])} ({i['p_pos']:.0%})</td><td>{esc(i['text'])}</td></tr>")
        h.append("</table><p><b>Ограничения.</b> Тональность определяет модель по словам: она может ошибаться на сарказме и очень коротких отзывах; "
                 "«тренд» считается, только если отзывов не меньше 4; вывод «мало отзывов» — при менее чем 3 отзывах.</p>")
        self.rev_detail.setHtml("".join(h))

    def check_tone(self):
        t = self.tone_in.text().strip()
        if not t: return
        r = self.sent.predict(t)
        if r["unknown"]: self.tone_out.setText("В тексте нет слов, которые знает модель — оценить тональность нельзя."); return
        self.tone_out.setText(f"<b>{esc(r['label'])}</b> (вероятность положительного: {r['p_pos']:.0%}). Слова, повлиявшие на вывод: {words_html(r['why'])}")

    def demo_load(self):
        try: n = aidb.load_demo_reviews(self.path)
        except sqlite3.Error as e: QMessageBox.warning(self, "ИИ-помощник", f"Ошибка: {e}"); return
        self.retrain(); self.data_changed.emit(); self.statusBar().showMessage(f"Добавлено демо-отзывов: {n}")

    def demo_remove(self):
        try: aidb.remove_demo_reviews(self.path)
        except sqlite3.Error as e: QMessageBox.warning(self, "ИИ-помощник", f"Ошибка: {e}"); return
        self.retrain(); self.data_changed.emit()

    # ------------------------------------------------------------------ вкладка: закономерности и сроки
    def _build_patterns(self):
        self.pat_out = QTextBrowser()
        refresh = QPushButton("Обновить"); refresh.clicked.connect(self.retrain)
        demo = QPushButton("Добавить демо-заявки (повторы)"); demo.clicked.connect(self.demo_requests_load)
        undemo = QPushButton("Удалить демо-заявки"); undemo.clicked.connect(self.demo_requests_remove)
        bar = QHBoxLayout(); [bar.addWidget(b) for b in (refresh, demo, undemo)]; bar.addStretch(1)
        w = QWidget(); l = QVBoxLayout(w); l.addLayout(bar); l.addWidget(self.pat_out); return w

    def _fill_patterns(self):
        pats = find_patterns(self.raw, self.history)
        h = ["<h2>🤖 Закономерности в заявках</h2><p>Правила прозрачны: ИИ ищет повторяющиеся проблемы по адресу, перегруженные дома и «медленные» категории.</p>"]
        for p in pats:
            h.append(f"<p>{'🔴' if p['level'] == 'high' else '🟡'} <b>{esc(p['title'])}</b><br>{esc(p['text'])}<br>"
                     f"<small>Заявки: {', '.join('№%04d' % i for i in p['ids'][:10])}</small></p>")
        if not pats: h.append("<p>Закономерностей не найдено: повторяющихся проблем и перегруженных домов сейчас нет. "
                              "Чтобы увидеть, как это работает, нажмите «Добавить демо-заявки».</p>")
        h.append("<h2>⏱ Сколько обычно занимает выполнение</h2>")
        cats = self.forecaster.categories()
        if cats:
            h.append("<table border=1 cellspacing=0 cellpadding=4><tr><th>Категория</th><th>Выполнено заявок</th><th>Типичный срок (медиана)</th></tr>" +
                     "".join(f"<tr><td>{esc(c)}</td><td>{n}</td><td>{human(m)}</td></tr>" for c, n, m in cats) + "</table>")
        else:
            h.append("<p>Выполненных заявок со временем закрытия пока нет.</p>")
        h.append(f"<p><b>Прогноз срока для новой заявки</b> строится по истории выполненных заявок категории (если их меньше трёх — по всем категориям). "
                 f"Всего в истории: {len(self.history)}. <i>Ограничения:</i> время выполнения зависит от материалов и погоды, которых в данных нет; "
                 f"в демонстрационной базе время закрытия старых заявок оценочное.</p>")
        overdue = [r for r in self.raw if r["status"] != "done" and r["prio"] in SLA and
                   datetime.now() > datetime.fromisoformat(r["created_at"]) + timedelta(hours=SLA[r["prio"]])]
        h.append(f"<h2>⏰ Просрочено сейчас: {len(overdue)}</h2>")
        if overdue:
            h.append("<ul>" + "".join(f"<li>№{r['id']:04d} {esc(r['title'])} — {esc(r['addr'])}</li>" for r in overdue[:15]) + "</ul>")
        h.append("<p class='mut'>Срок: высокий приоритет — 24 ч, средний — 72 ч, низкий — 7 суток.</p>")
        self.pat_out.setHtml("".join(h))

    def demo_requests_load(self):
        try: n = aidb.load_demo_requests(self.path)
        except sqlite3.Error as e: QMessageBox.warning(self, "ИИ-помощник", f"Ошибка: {e}"); return
        self.retrain(); self.data_changed.emit(); self.statusBar().showMessage(f"Добавлено демо-заявок: {n}")

    def demo_requests_remove(self):
        try: aidb.remove_demo_requests(self.path)
        except sqlite3.Error as e: QMessageBox.warning(self, "ИИ-помощник", f"Ошибка: {e}"); return
        self.retrain(); self.data_changed.emit()

    # ------------------------------------------------------------------ вкладка 3: проверка
    def _build_check(self):
        run = QPushButton("Запустить проверку на трёх наборах данных"); run.clicked.connect(self.run_check)
        self.check_out = QTextBrowser()
        self.check_out.setHtml("<h3>Проверка работы ИИ</h3><p>Нажмите кнопку: обе модели будут проверены на трёх разных наборах данных, "
                               "результаты и ошибки появятся здесь.</p><p><b>Алгоритм:</b> TF-IDF по основам слов + логистическая регрессия "
                               "(scikit-learn). «База» — точность простого угадывания самого частого класса, для сравнения.</p>")
        w = QWidget(); l = QVBoxLayout(w); l.addWidget(run); l.addWidget(self.check_out); return w

    def run_check(self):
        try:
            d_sets, d_notes = evaluation.dispatcher_report(self.path); s_sets, s_notes = evaluation.sentiment_report(self.path)
        except Exception as e:  # noqa: BLE001 — показываем любую ошибку пользователю, а не молча падаем
            QMessageBox.warning(self, "ИИ-помощник", f"Проверка не выполнена:\n{e}"); return
        pct = lambda v: "—" if v is None else f"{v:.0%}"  # noqa: E731
        h = ["<h2>Умный диспетчер заявок</h2><table border=1 cellspacing=0 cellpadding=5><tr><th>Набор данных</th><th>Заявок</th>"
             "<th>Точность категории</th><th>База</th><th>Точность приоритета</th><th>База</th></tr>"]
        for s in d_sets:
            h.append(f"<tr><td>{esc(s['name'])}</td><td>{s['n']}</td><td><b>{pct(s['cat_acc'])}</b></td><td>{pct(s['baseline'])}</td>"
                     f"<td><b>{pct(s['prio_acc'])}</b></td><td>{pct(s.get('prio_baseline'))}</td></tr>")
        h.append("</table>" + "".join(f"<p><i>{esc(n)}</i></p>" for n in d_notes))
        h.append("<h2>Анализ тональности отзывов</h2><table border=1 cellspacing=0 cellpadding=5><tr><th>Набор данных</th><th>Отзывов</th>"
                 "<th>Точность</th><th>База</th><th>Не уверен</th></tr>")
        for s in s_sets:
            h.append(f"<tr><td>{esc(s['name'])}</td><td>{s['n']}</td><td><b>{pct(s['acc'])}</b></td><td>{pct(s['baseline'])}</td><td>{s['unsure']}</td></tr>")
        h.append("</table>" + "".join(f"<p><i>{esc(n)}</i></p>" for n in s_notes))
        confs = [(s["name"], s["confusions"]) for s in d_sets if s.get("confusions")]
        if confs:
            h.append("<h3>Какие категории ИИ путает чаще всего</h3>")
            for name, cs in confs:
                h.append(f"<p><b>{esc(name)}</b></p><table border=1 cellspacing=0 cellpadding=3><tr><th>Должно быть</th><th>ИИ ответил</th><th>Раз</th></tr>" + "".join(
                    f"<tr><td>{esc(a)}</td><td>{esc(b)}</td><td>{k}</td></tr>" for a, b, k in cs) + "</table>")
        h.append("<h3>Ошибки модели (по наборам)</h3>")
        for s in d_sets + s_sets:
            h.append(f"<p><b>{esc(s['name'])}</b>: ошибок {len(s['errors'])}</p>")
            if s["errors"]:
                h.append("<table border=1 cellspacing=0 cellpadding=3><tr><th>Текст</th><th>Ожидалось</th><th>ИИ ответил</th></tr>" + "".join(
                    f"<tr><td>{esc(t)}</td><td>{esc(e)}</td><td>{esc(g)}</td></tr>" for t, e, g in s["errors"][:10]) + "</table>")
        h.append("<p><b>Вывод.</b> На типовых данных точность высокая; на трудных (опечатки, смесь тем, сарказм) она заметно ниже — "
                 "именно поэтому ИИ показывает уверенность и объяснение, а решение остаётся за человеком.</p>")
        self.check_out.setHtml("".join(h))


def main():
    app = QApplication(sys.argv)
    from dbviewer import default_path
    w = AiWindow(sys.argv[1] if len(sys.argv) > 1 else default_path()); w.show(); sys.exit(app.exec())


if __name__ == "__main__":
    main()
