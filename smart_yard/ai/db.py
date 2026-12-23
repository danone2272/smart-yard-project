"""Работа ИИ с базой данных приложения (чтение; запись — только назначение мастера и демо-отзывы)."""
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from werkzeug.security import generate_password_hash

from ai import datasets

DEMO_DOMAIN = "@demo.local"


def connect(path, readonly=True):
    if readonly:
        con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    else:
        con = sqlite3.connect(path); con.execute("PRAGMA foreign_keys=ON")
    con.row_factory = sqlite3.Row
    return con


def load_requests(con):
    return [dict(r) for r in con.execute("SELECT id,title,cat,addr,master,status,prio,text FROM requests ORDER BY id DESC")]


def load_masters(con):
    return [dict(r) for r in con.execute(
        "SELECT m.name,m.cat,m.specialty,m.status,m.rating,m.phone, "
        "(SELECT COUNT(*) FROM requests r WHERE r.master=m.name AND r.status!='done') AS load FROM masters m ORDER BY m.rowid")]


def load_reviews(con):
    return [dict(r) for r in con.execute(
        "SELECT v.id,v.master,v.rating,v.text,v.request_id,v.created_at,u.full_name AS author "
        "FROM reviews v JOIN users u ON u.id=v.user_id ORDER BY v.created_at")]


def load_requests_raw(con):
    """Заявки с исходными датами — для поиска закономерностей и прогноза срока."""
    return [dict(r) for r in con.execute("SELECT id,title,cat,addr,status,prio,master,created_at,done_at FROM requests ORDER BY id")]


def history_hours(rows):
    out = []
    for r in rows:
        if r["status"] == "done" and r["done_at"]:
            h = (datetime.fromisoformat(r["done_at"]) - datetime.fromisoformat(r["created_at"])).total_seconds() / 3600
            if h > 0: out.append(dict(cat=r["cat"], prio=r["prio"], hours=h))
    return out


DEMO_AUTHOR = "Демо-данные"


def load_demo_requests(path):
    """Демо для показа закономерностей: повторяющаяся проблема «Освещение» по одному адресу + выполненные заявки для прогноза срока."""
    con = connect(path, readonly=False)
    try:
        if con.execute("SELECT 1 FROM requests WHERE author=?", (DEMO_AUTHOR,)).fetchone(): return 0
        addr = con.execute("SELECT address FROM houses ORDER BY id LIMIT 1").fetchone()[0]
        now = datetime.now(); n = 0
        # (дней назад создана, статус, часов до выполнения или None, приоритет)
        for days, st, hours, prio in ((3, "new", None, "mid"), (9, "work", None, "mid"), (16, "work", None, "high"), (24, "done", 22, "mid"),
                                      (33, "done", 30, "low"), (41, "done", 26, "mid"), (50, "done", 20, "low")):
            created = now - timedelta(days=days); done = (created + timedelta(hours=hours)).isoformat(timespec="seconds") if hours else None
            cur = con.execute("INSERT INTO requests(title,cat,addr,master,status,prio,due,text,created_at,author,done_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                              ("Не горит свет в подъезде", "Освещение", addr, None, st, prio, "—", "Опять не горит свет на лестнице (демо)",
                               created.isoformat(timespec="seconds"), DEMO_AUTHOR, done))
            con.execute("INSERT INTO history(request_id,time,text) VALUES(?,?,?)", (cur.lastrowid, created.strftime("%H:%M"), "Заявка создана (демо)")); n += 1
        con.commit(); return n
    finally:
        con.close()


def remove_demo_requests(path):
    con = connect(path, readonly=False)
    try:
        con.execute("DELETE FROM requests WHERE author=?", (DEMO_AUTHOR,)); con.commit()
    finally:
        con.close()


def assign_master(path, rid, name):
    """Назначает мастера на заявку (как в админке): статус «новая» → «в работе», запись в историю."""
    con = connect(path, readonly=False)
    try:
        old = con.execute("SELECT status FROM requests WHERE id=?", (rid,)).fetchone()
        if not old: raise ValueError("Заявка не найдена")
        con.execute("UPDATE requests SET master=?, accepted_at=CASE WHEN master IS ? THEN accepted_at ELSE NULL END, "
                    "status=CASE WHEN status='new' THEN 'work' ELSE status END WHERE id=?", (name, name, rid))
        now = datetime.now().strftime("%H:%M")
        con.execute("INSERT INTO history(request_id,time,text) VALUES(?,?,?)", (rid, now, f"Назначен мастер · {name} (рекомендация ИИ)"))
        if old["status"] == "new":
            con.execute("INSERT INTO history(request_id,time,text) VALUES(?,?,?)", (rid, now, "Статус: В работе"))
        try:
            con.execute("INSERT INTO audit_log(at,actor,action,details) VALUES(?,?,?,?)",
                        (datetime.now().isoformat(timespec="seconds"), "admin (ИИ-помощник)", "Назначен мастер по рекомендации ИИ", f"заявка №{rid:04d} → {name}"))
            u = con.execute("SELECT id FROM users WHERE master_name=?", (name,)).fetchone()
            if u: con.execute("INSERT INTO notifications(user_id,text,link,created_at,kind) VALUES(?,?,?,?,?)",
                              (u["id"], f"Вам назначена заявка №{rid:04d} (рекомендация ИИ-диспетчера)", "/cabinet/", datetime.now().isoformat(timespec="seconds"), "request"))
        except sqlite3.OperationalError:
            pass   # старая база без журнала/уведомлений — назначение всё равно выполнено
        con.commit()
    finally:
        con.close()


def load_demo_reviews(path):
    """Добавляет демо-отзывы от демо-жителей (@demo.local). Рейтинги мастеров не меняются. Возвращает число добавленных."""
    con = connect(path, readonly=False); n = 0
    try:
        ids = []
        for i in range(1, 7):
            email = f"demo{i}{DEMO_DOMAIN}"
            r = con.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
            if not r:
                cur = con.execute("INSERT INTO users(full_name,email,login,password_hash,created_at) VALUES(?,?,?,?,?)",
                                  (f"Демо-житель {i}", email, f"demo{i}", generate_password_hash(email + str(datetime.now())),
                                   datetime.now().isoformat(timespec="seconds")))
                ids.append(cur.lastrowid)
            else:
                ids.append(r["id"])
        for master, items in datasets.DEMO_REVIEWS.items():
            if not con.execute("SELECT 1 FROM masters WHERE name=?", (master,)).fetchone(): continue
            for uid, (days, rating, text) in zip(ids, items):
                if con.execute("SELECT 1 FROM reviews WHERE user_id=? AND master=? AND request_id IS NULL", (uid, master)).fetchone(): continue
                con.execute("INSERT INTO reviews(user_id,master,request_id,rating,text,created_at) VALUES(?,?,NULL,?,?,?)",
                            (uid, master, rating, text, (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")))
                n += 1
        con.commit()
    finally:
        con.close()
    return n


def remove_demo_reviews(path):
    con = connect(path, readonly=False)
    try:
        con.execute(f"DELETE FROM users WHERE email LIKE '%{DEMO_DOMAIN}'")  # отзывы удаляются каскадом
        con.commit()
    finally:
        con.close()
