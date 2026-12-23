"""Слой данных (SQLite). Все запросы к БД — только здесь."""
import os
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta
from flask import g
from werkzeug.security import generate_password_hash, check_password_hash

DB_PATH = os.environ.get("SMART_YARD_DB") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "smart_yard.db")
STATUS = {"new": "Новая", "work": "В работе", "done": "Выполнена"}
PRIORITY = {"high": "Высокий", "mid": "Средний", "low": "Низкий"}
WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]
FIELDS = ("title", "cat", "addr", "master", "status", "prio", "due", "text")
CATEGORIES = ["Благоустройство", "Видеонаблюдение", "Детская площадка", "Домофон", "Дорожные работы", "Кровля", "Лифты", "Озеленение", "Освещение",
              "Подъезды", "Сантехника", "Уборка территории", "Шлагбаум и парковка"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS masters(name TEXT PRIMARY KEY, cat TEXT, phone TEXT,
  specialty TEXT, status TEXT NOT NULL DEFAULT 'Свободен', rating REAL);
CREATE TABLE IF NOT EXISTS houses(
  id INTEGER PRIMARY KEY AUTOINCREMENT, address TEXT NOT NULL UNIQUE, apartments INTEGER NOT NULL, entrances INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS requests(
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, cat TEXT, addr TEXT,
  master TEXT REFERENCES masters(name) ON UPDATE CASCADE ON DELETE SET NULL,
  status TEXT NOT NULL DEFAULT 'new', prio TEXT NOT NULL DEFAULT 'mid',
  created_at TEXT NOT NULL, due TEXT, author TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS history(
  id INTEGER PRIMARY KEY AUTOINCREMENT, request_id INTEGER NOT NULL REFERENCES requests(id) ON DELETE CASCADE,
  time TEXT NOT NULL, text TEXT NOT NULL);
"""

SCHEMA_AUTH = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT, full_name TEXT NOT NULL,
  email TEXT NOT NULL UNIQUE COLLATE NOCASE, login TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password_hash TEXT NOT NULL, created_at TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'resident',            -- 'resident' (житель) или 'master' (мастер)
  master_name TEXT REFERENCES masters(name) ON UPDATE CASCADE ON DELETE SET NULL,
  theme TEXT NOT NULL DEFAULT 'light',
  blocked INTEGER NOT NULL DEFAULT 0, must_change INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS password_resets(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  code_hash TEXT NOT NULL, expires_at TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, used INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS reviews(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  master TEXT NOT NULL REFERENCES masters(name) ON UPDATE CASCADE ON DELETE CASCADE,
  request_id INTEGER REFERENCES requests(id) ON DELETE CASCADE,   -- NULL = отзыв о мастере, иначе о работе по заявке
  rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5), text TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS ux_review_master ON reviews(user_id, master) WHERE request_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_review_request ON reviews(user_id, request_id) WHERE request_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS chat_messages(   -- чат жителя с мастером по заявке: ветка = (заявка, житель)
  id INTEGER PRIMARY KEY AUTOINCREMENT, request_id INTEGER NOT NULL REFERENCES requests(id) ON DELETE CASCADE,
  resident_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  text TEXT NOT NULL, created_at TEXT NOT NULL, read INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_chat_thread ON chat_messages(request_id, resident_id, id);
CREATE TABLE IF NOT EXISTS work_reports(    -- отчёты мастеров о проделанной работе
  id INTEGER PRIMARY KEY AUTOINCREMENT, request_id INTEGER NOT NULL REFERENCES requests(id) ON DELETE CASCADE,
  master TEXT NOT NULL, author_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  what TEXT NOT NULL, hours REAL NOT NULL, materials TEXT, result TEXT NOT NULL,
  created_at TEXT NOT NULL, admin_read INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS login_attempts(ident TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notifications(   -- user_id NULL — уведомление администратору
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  text TEXT NOT NULL, link TEXT, created_at TEXT NOT NULL, read INTEGER NOT NULL DEFAULT 0, kind TEXT NOT NULL DEFAULT 'system');
CREATE INDEX IF NOT EXISTS ix_notif_user ON notifications(user_id, read);
CREATE TABLE IF NOT EXISTS news(            -- лента новостей двора: создают админы, жители предлагают (модерация)
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, body TEXT NOT NULL,
  author_id INTEGER REFERENCES users(id) ON DELETE SET NULL,        -- NULL — написал администратор
  status TEXT NOT NULL DEFAULT 'proposed',                           -- proposed | approved | rejected
  created_at TEXT NOT NULL, published_at TEXT, reject_reason TEXT);
CREATE TABLE IF NOT EXISTS devices(         -- умные устройства (в демонстрационном режиме — имитация)
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,          -- barrier | elevator | camera | city_camera
  name TEXT NOT NULL, zone TEXT, house TEXT, state TEXT NOT NULL, meta TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS smart_log(       -- история событий устройств: двери, шлагбаум, лифты
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, device_id INTEGER REFERENCES devices(id) ON DELETE SET NULL,
  user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, event TEXT NOT NULL, details TEXT, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_smartlog ON smart_log(kind, id);
CREATE TABLE IF NOT EXISTS intercom_calls(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  visitor TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'ringing', started_at TEXT NOT NULL, ended_at TEXT);
CREATE TABLE IF NOT EXISTS guest_passes(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, name TEXT NOT NULL, code TEXT, plate TEXT,     -- kind: door (код) | barrier (номер авто)
  valid_to TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cars(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  plate TEXT NOT NULL UNIQUE, model TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fav_cameras(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, device_id INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
  PRIMARY KEY(user_id, device_id));
CREATE TABLE IF NOT EXISTS telemetry_readings(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, kind TEXT NOT NULL, day TEXT NOT NULL, value REAL NOT NULL,
  PRIMARY KEY(user_id, kind, day));
CREATE TABLE IF NOT EXISTS telemetry_limits(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, kind TEXT NOT NULL, monthly REAL NOT NULL, PRIMARY KEY(user_id, kind));
CREATE TABLE IF NOT EXISTS telemetry_alerts(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, kind TEXT NOT NULL, month TEXT NOT NULL, PRIMARY KEY(user_id, kind, month));
CREATE TABLE IF NOT EXISTS audit_log(       -- журнал действий администратора
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, details TEXT);
CREATE TABLE IF NOT EXISTS visits(          -- запись на визит мастера: предлагает мастер, подтверждает житель
  id INTEGER PRIMARY KEY AUTOINCREMENT, request_id INTEGER NOT NULL REFERENCES requests(id) ON DELETE CASCADE,
  starts_at TEXT NOT NULL, note TEXT, status TEXT NOT NULL DEFAULT 'proposed', created_at TEXT NOT NULL);
"""
REPORT_RESULTS = {"done": "Работа выполнена полностью", "partial": "Выполнена частично", "revisit": "Требуется повторный выезд"}
THEMES = ("light", "dark")
RESET_MINUTES, RESET_MAX_ATTEMPTS = 15, 5

# (имя, категория заявок, телефон, специальность, статус, рейтинг)
MASTERS_SEED = [
    ("Дмитрий Ким", "Дорожные работы", "+7 (700) 333-9876", "Дорожные работы / Ямы", "На выезде", 4.8),
    ("Серик Бейсенов", "Детская площадка", "+7 (708) 111-2233", "Плотник / детские площадки", "На выезде", 4.9),
    ("Алексей Иванов", "Сантехника", "+7 (701) 555-1234", "Сантехник / Общие работы", "Свободен", 4.9),
    ("Ербол Касымов", "Освещение", "+7 (702) 444-5678", "Электрик", "Свободен", 5.0),
]
HOUSES_SEED = [(f"Жиембет Жырау, {n}", 144, 4) for n in (2, 4, 6, 8)]  # (адрес, квартир, подъездов)

# ---------- соединение ----------
def _connect():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    # LIKE в SQLite не понимает регистр кириллицы - добавляем свою lower
    con.create_function("py_lower", 1, lambda s: s.lower() if isinstance(s, str) else s)
    return con

def db():
    if "db" not in g:
        g.db = _connect()
    return g.db

def close_db(e=None):
    con = g.pop("db", None)
    if con:
        con.close()

def init_db():
    con = _connect()
    con.executescript(SCHEMA)
    con.executescript(SCHEMA_AUTH)
    _migrate(con)
    _migrate_v3(con)
    if not con.execute("SELECT 1 FROM masters").fetchone():
        _seed(con)
        con.execute("UPDATE requests SET accepted_at=created_at WHERE master IS NOT NULL AND status IN ('work','done')")  # демо: вызовы приняты
    if not con.execute("SELECT 1 FROM houses").fetchone():
        con.executemany("INSERT INTO houses(address,apartments,entrances) VALUES(?,?,?)", HOUSES_SEED)
    _provision_masters(con)
    _backfill_done_at(con)
    _seed_news(con)
    _seed_devices(con)
    con.commit(); con.close()

def _migrate(con):
    """Старая smart_yard.db (без полей друга) дополняется на месте, заявки не трогаются."""
    cols = {r[1] for r in con.execute("PRAGMA table_info(masters)")}
    for col, ddl in (("specialty", "TEXT"), ("status", "TEXT NOT NULL DEFAULT 'Свободен'"), ("rating", "REAL")):
        if col not in cols:
            con.execute(f"ALTER TABLE masters ADD COLUMN {col} {ddl}")
    for name, _cat, phone, spec, st, rating in MASTERS_SEED:
        con.execute("UPDATE masters SET specialty=?, rating=?, phone=?, status=? WHERE name=? AND specialty IS NULL",
                    (spec, rating, phone, st, name))

def _add_column(con, table, col, ddl):
    """Добавляет столбец в старую базу. Возвращает True, если столбец только что создан."""
    if col in {r[1] for r in con.execute(f"PRAGMA table_info({table})")}: return False
    con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}"); return True

def _migrate_v3(con):
    """Профили, роли, чат: дополняем существующую базу на месте."""
    _add_column(con, "users", "role", "TEXT NOT NULL DEFAULT 'resident'")
    _add_column(con, "users", "master_name", "TEXT")
    _add_column(con, "users", "theme", "TEXT NOT NULL DEFAULT 'light'")
    _add_column(con, "users", "blocked", "INTEGER NOT NULL DEFAULT 0")
    _add_column(con, "users", "must_change", "INTEGER NOT NULL DEFAULT 0")
    _add_column(con, "notifications", "kind", "TEXT NOT NULL DEFAULT 'system'")
    _add_column(con, "requests", "photo", "TEXT")
    _add_column(con, "requests", "done_at", "TEXT")                         # когда заявка выполнена (для прогноза срока)
    _add_column(con, "requests", "overdue_notified", "INTEGER NOT NULL DEFAULT 0")
    _add_column(con, "users", "email_notify", "INTEGER NOT NULL DEFAULT 1")
    _add_column(con, "requests", "author_id", "INTEGER")          # кто из жителей подал заявку (NULL — создана администратором/демо)
    if _add_column(con, "requests", "accepted_at", "TEXT"):   # вызов принят мастером; для уже идущих заявок считаем принятым
        con.execute("UPDATE requests SET accepted_at=created_at WHERE master IS NOT NULL AND status IN ('work','done')")

# типичная длительность работ по категориям (часы) — только для заполнения ДЕМО-истории выполненных заявок, у которых нет времени закрытия
TYPICAL_HOURS = {"Сантехника": 6, "Освещение": 24, "Лифты": 12, "Домофон": 24, "Кровля": 72, "Подъезды": 48, "Благоустройство": 96,
                 "Детская площадка": 72, "Дорожные работы": 120, "Озеленение": 96, "Уборка территории": 12, "Видеонаблюдение": 36, "Шлагбаум и парковка": 24}

def _backfill_done_at(con):
    """Выполненным заявкам старой/демо-базы без времени закрытия ставим оценочное (демо-данные), чтобы прогноз срока работал.
    Все новые закрытия записывают настоящее время."""
    for r in con.execute("SELECT id,cat,created_at FROM requests WHERE status='done' AND done_at IS NULL").fetchall():
        hours = TYPICAL_HOURS.get(r["cat"], 48) * (1 + (r["id"] % 3) * 0.4)
        done = datetime.fromisoformat(r["created_at"]) + timedelta(hours=hours)
        con.execute("UPDATE requests SET done_at=? WHERE id=?", (min(done, datetime.now()).isoformat(timespec="seconds"), r["id"]))

MASTER_PASSWORD = os.environ.get("MASTER_DEFAULT_PASSWORD", "Master123")

def _provision_masters(con):
    """Каждому мастеру — учётная запись (логин master<номер>, пароль MASTER_DEFAULT_PASSWORD).
    При первом входе мастер обязан сменить этот пароль (must_change)."""
    for m in con.execute("SELECT rowid AS id, name FROM masters").fetchall():
        if con.execute("SELECT 1 FROM users WHERE master_name=?", (m["name"],)).fetchone(): continue
        try:
            con.execute("INSERT INTO users(full_name,email,login,password_hash,created_at,role,master_name,must_change) VALUES(?,?,?,?,?,'master',?,1)",
                        (m["name"], f"master{m['id']}@smartyard.local", f"master{m['id']}", generate_password_hash(MASTER_PASSWORD),
                         datetime.now().isoformat(timespec="seconds"), m["name"]))
        except sqlite3.IntegrityError:
            pass
    for u in con.execute("SELECT id, password_hash FROM users WHERE role='master' AND must_change=0").fetchall():
        if check_password_hash(u["password_hash"], MASTER_PASSWORD):          # старые аккаунты с известным паролем
            con.execute("UPDATE users SET must_change=1 WHERE id=?", (u["id"],))

# ---------- форматирование ----------
def fmt_dt(iso):
    d = datetime.fromisoformat(iso); t = d.strftime("%H:%M")
    diff = (datetime.now().date() - d.date()).days
    return f"Сегодня, {t}" if diff == 0 else f"Вчера, {t}" if diff == 1 else f"{d.day} {MONTHS[d.month - 1]}"

SLA_HOURS = {"high": 24, "mid": 72, "low": 168}   # срок по приоритету: после него незавершённая заявка считается просроченной

def is_overdue(status, prio, created_iso):
    if not status or status == "done" or prio not in SLA_HOURS or not created_iso: return False
    return datetime.now() > datetime.fromisoformat(created_iso) + timedelta(hours=SLA_HOURS[prio])

def _row(r):
    d = dict(r); raw = d.pop("created_at"); d["created"] = fmt_dt(raw)
    d["overdue"] = is_overdue(d.get("status"), d.get("prio"), raw); return d

def _log(con, rid, text):
    con.execute("INSERT INTO history(request_id,time,text) VALUES(?,?,?)", (rid, datetime.now().strftime("%H:%M"), text))

# ---------- чтение ----------
SORTS = {  # ключ -> (подпись, ORDER BY); в SQL попадают только значения из этого словаря
    "new": ("Сначала новые", "created_at DESC, id DESC"),
    "old": ("Сначала старые", "created_at ASC, id ASC"),
    "prio": ("По приоритету", "CASE prio WHEN 'high' THEN 0 WHEN 'mid' THEN 1 ELSE 2 END, created_at DESC"),
    "status": ("По статусу", "CASE status WHEN 'new' THEN 0 WHEN 'work' THEN 1 ELSE 2 END, created_at DESC"),
    "addr": ("По адресу", "addr, created_at DESC"),
}

def list_requests(status="", q="", page=None, per=6, active=False, limit=None, cat="", prio="", master="", sort="new"):
    """Возвращает (список заявок, всего найдено)."""
    w, p = ["1=1"], []
    if status in STATUS: w.append("status=?"); p.append(status)
    if active: w.append("status!='done'")
    if cat: w.append("cat=?"); p.append(cat)
    if prio in PRIORITY: w.append("prio=?"); p.append(prio)
    if master == "none": w.append("master IS NULL")
    elif master: w.append("master=?"); p.append(master)
    if q: w.append("py_lower(title||' '||addr||' '||id) LIKE ?"); p.append(f"%{q.lower()}%")
    where = " AND ".join(w)
    found = db().execute(f"SELECT COUNT(*) FROM requests WHERE {where}", p).fetchone()[0]
    sql = f"SELECT * FROM requests WHERE {where} ORDER BY {SORTS.get(sort, SORTS['new'])[1]}"
    if page: sql += " LIMIT ? OFFSET ?"; p += [per, (page - 1) * per]
    elif limit: sql += " LIMIT ?"; p.append(limit)
    return [_row(r) for r in db().execute(sql, p)], found

def get_request(rid):
    r = db().execute("SELECT * FROM requests WHERE id=?", (rid,)).fetchone()
    if not r: return None
    d = _row(r)
    d["history"] = [(h["time"], h["text"]) for h in db().execute("SELECT time,text FROM history WHERE request_id=? ORDER BY id", (rid,))]
    return d

def stats():
    c = lambda st: db().execute("SELECT COUNT(*) FROM requests WHERE status=?", (st,)).fetchone()[0]
    total = db().execute("SELECT COUNT(*) FROM requests").fetchone()[0]
    since = (datetime.now() - timedelta(days=7)).isoformat(timespec="seconds")
    week = db().execute("SELECT COUNT(*) FROM requests WHERE created_at>=?", (since,)).fetchone()[0]
    return dict(total=total, week=week, new=c("new"), work=c("work"), done=c("done"))

def master_names():
    return [m["name"] for m in db().execute("SELECT name FROM masters ORDER BY name")]

def get_master(name):
    m = db().execute("SELECT cat,phone FROM masters WHERE name=?", (name,)).fetchone() if name else None
    return (m["cat"], m["phone"]) if m else None

# ---------- дома, мастера, аналитика (страницы друга) ----------
def list_houses():
    """Дома + число активных заявок (считается из таблицы заявок, а не хранится)."""
    return [dict(r) for r in db().execute(
        "SELECT h.*, (SELECT COUNT(*) FROM requests r WHERE r.addr=h.address AND r.status!='done') AS active "
        "FROM houses h ORDER BY h.id")]

def add_house(address, apartments, entrances):
    con = db()
    con.execute("INSERT INTO houses(address,apartments,entrances) VALUES(?,?,?)", (address, apartments, entrances))
    con.commit()

def get_house(hid):
    r = db().execute("SELECT * FROM houses WHERE id=?", (hid,)).fetchone()
    return dict(r) if r else None

def update_house(hid, address, apartments, entrances):
    """Меняет дом; новый адрес переносится в заявки и устройства этого дома."""
    con = db(); old = get_house(hid)["address"]
    with con:
        con.execute("UPDATE houses SET address=?, apartments=?, entrances=? WHERE id=?", (address, apartments, entrances, hid))
        con.execute("UPDATE requests SET addr=? WHERE addr=?", (address, old))
        con.execute("UPDATE devices SET house=? WHERE house=?", (address, old))

def delete_house(hid):
    """Удаляет дом и его устройства. False — по дому есть незавершённые заявки."""
    con = db(); addr = get_house(hid)["address"]
    if con.execute("SELECT 1 FROM requests WHERE addr=? AND status!='done'", (addr,)).fetchone():
        return False
    with con:
        con.execute("DELETE FROM devices WHERE house=?", (addr,))
        con.execute("DELETE FROM houses WHERE id=?", (hid,))
    return True

def list_masters():
    """Мастера + число выполненных заявок (считается из таблицы заявок)."""
    return [dict(r) for r in db().execute(
        "SELECT m.*, m.rowid AS id, (SELECT COUNT(*) FROM requests r WHERE r.master=m.name AND r.status='done') AS completed, "
        "(SELECT COUNT(*) FROM reviews v WHERE v.master=m.name) AS reviews_n "
        "FROM masters m ORDER BY m.rowid")]

def get_master_by_id(mid):
    return next((m for m in list_masters() if m["id"] == mid), None)

def analytics_data():
    con = db(); st = stats()
    active = st["new"] + st["work"]
    by_cat = [(r["cat"] or "Без категории", r["n"]) for r in con.execute(
        "SELECT cat, COUNT(*) n FROM requests WHERE status!='done' GROUP BY cat ORDER BY n DESC, cat")]
    unassigned = con.execute("SELECT COUNT(*) FROM requests WHERE status!='done' AND master IS NULL").fetchone()[0]
    masters = list_masters()
    return dict(total=st["total"], active=active, done=st["done"], unassigned=unassigned,
                done_pct=round(100 * st["done"] / st["total"]) if st["total"] else 0,
                by_cat=by_cat, houses=list_houses(), masters=masters,
                free=[m for m in masters if m["status"] == "Свободен"])

# ---------- запись ----------
def create_request(f, author="Администратор", author_id=None):
    con = db()
    cur = con.execute("INSERT INTO requests(title,cat,addr,master,status,prio,due,text,created_at,author,author_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      (*[f[k] for k in FIELDS], datetime.now().isoformat(timespec="seconds"), author, author_id))
    rid = cur.lastrowid
    _log(con, rid, "Заявка создана")
    if f["master"]:
        _log(con, rid, "Назначен мастер · " + f["master"])
        notify_master(con, f["master"], f"Вам назначена заявка №{rid:04d}: {f['title']}", "/cabinet/")
    if author_id: notify(con, None, f"Новая заявка №{rid:04d} от жителя: {f['title']}", f"/requests/{rid}", "request")
    con.commit(); return rid

def _on_status(con, rid, status):
    """Единая точка смены статуса: пишет/сбрасывает время закрытия, при выполнении просит жителя оценить работу."""
    if status == "done":
        con.execute("UPDATE requests SET done_at=COALESCE(done_at,?) WHERE id=?", (_now(), rid))
        r = con.execute("SELECT master FROM requests WHERE id=?", (rid,)).fetchone()
        if r and r["master"]:
            notify_author(con, rid, f"Заявка №{rid:04d} выполнена. Оцените работу мастера {r['master']} — это поможет другим жителям.")
    else:
        con.execute("UPDATE requests SET done_at=NULL, overdue_notified=0 WHERE id=?", (rid,))

def update_request(rid, f):
    con = db(); old = con.execute("SELECT status,master FROM requests WHERE id=?", (rid,)).fetchone()
    con.execute("UPDATE requests SET " + ",".join(f"{k}=?" for k in FIELDS) + " WHERE id=?", (*[f[k] for k in FIELDS], rid))
    if f["status"] != old["status"]:
        _log(con, rid, "Статус: " + STATUS[f["status"]])
        notify_author(con, rid, f"Статус заявки №{rid:04d} изменён: {STATUS[f['status']]}"); _on_status(con, rid, f["status"])
    if f["master"] != old["master"]:
        _log(con, rid, "Назначен мастер · " + (f["master"] or "снят"))
        if f["master"]: notify_master(con, f["master"], f"Вам назначена заявка №{rid:04d}: {f['title']}", "/cabinet/")
        con.execute("UPDATE requests SET accepted_at=NULL WHERE id=?", (rid,))   # новый мастер должен принять вызов
    con.commit()

def set_status(rid, st):
    con = db(); old = con.execute("SELECT status FROM requests WHERE id=?", (rid,)).fetchone()
    if old and old["status"] != st:
        con.execute("UPDATE requests SET status=? WHERE id=?", (st, rid)); _log(con, rid, "Статус: " + STATUS[st])
        notify_author(con, rid, f"Статус заявки №{rid:04d} изменён: {STATUS[st]}"); _on_status(con, rid, st); con.commit()

def delete_request(rid):
    db().execute("DELETE FROM requests WHERE id=?", (rid,)); db().commit()

# ---------- пользователи ----------
def _now():
    return datetime.now().isoformat(timespec="seconds")

def get_user(uid):
    r = db().execute("SELECT id,full_name,email,login,created_at,role,master_name,theme,blocked,must_change,email_notify FROM users WHERE id=?", (uid,)).fetchone() if uid else None
    return dict(r) if r else None

def find_user_by_email(email):
    r = db().execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    return dict(r) if r else None

def find_user_for_login(ident):
    """Ищет пользователя по логину или по почте."""
    r = db().execute("SELECT * FROM users WHERE login=? OR email=?", (ident, ident)).fetchone()
    return dict(r) if r else None

def email_taken(email, exclude_id=None):
    return db().execute("SELECT 1 FROM users WHERE email=? AND id IS NOT ?", (email, exclude_id)).fetchone() is not None

def login_taken(login, exclude_id=None):
    return db().execute("SELECT 1 FROM users WHERE login=? AND id IS NOT ?", (login, exclude_id)).fetchone() is not None

def create_user(full_name, email, login, password):
    """Сохраняет нового пользователя (пароль — только в виде хеша). Возвращает id."""
    con = db()
    cur = con.execute("INSERT INTO users(full_name,email,login,password_hash,created_at) VALUES(?,?,?,?,?)",
                      (full_name, email, login, generate_password_hash(password), _now()))
    con.commit(); return cur.lastrowid

def password_ok(user, password):
    return check_password_hash(user["password_hash"], password)

def set_password(uid, password):
    con = db()
    con.execute("UPDATE users SET password_hash=?, must_change=0 WHERE id=?", (generate_password_hash(password), uid))
    con.commit()

# ---------- восстановление пароля ----------
def create_reset_code(uid):
    """Новый 6-значный код (в базе — только хеш). Старые неиспользованные коды аннулируются."""
    code = f"{secrets.randbelow(1_000_000):06d}"
    con = db()
    con.execute("DELETE FROM password_resets WHERE user_id=? AND used=0", (uid,))
    con.execute("INSERT INTO password_resets(user_id,code_hash,expires_at) VALUES(?,?,?)",
                (uid, generate_password_hash(code), (datetime.now() + timedelta(minutes=RESET_MINUTES)).isoformat(timespec="seconds")))
    con.commit(); return code

def use_reset_code(uid, code):
    """Проверяет код. Возвращает 'ok' | 'none' | 'expired' | 'locked' | 'wrong'. При 'ok' код сразу гасится."""
    con = db()
    r = con.execute("SELECT * FROM password_resets WHERE user_id=? AND used=0 ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
    if not r: return "none"
    if datetime.fromisoformat(r["expires_at"]) < datetime.now(): return "expired"
    if r["attempts"] >= RESET_MAX_ATTEMPTS: return "locked"
    if not check_password_hash(r["code_hash"], code.strip()):
        con.execute("UPDATE password_resets SET attempts=attempts+1 WHERE id=?", (r["id"],)); con.commit()
        return "wrong"
    con.execute("UPDATE password_resets SET used=1 WHERE id=?", (r["id"],)); con.commit()
    return "ok"

# ---------- отзывы ----------
def list_reviews(master=None, request_id=None):
    w, p = ["1=1"], []
    if master: w.append("v.master=?"); p.append(master)
    if request_id: w.append("v.request_id=?"); p.append(request_id)
    out = []
    for r in db().execute("SELECT v.*, u.full_name AS author FROM reviews v JOIN users u ON u.id=v.user_id "
                          f"WHERE {' AND '.join(w)} ORDER BY v.created_at DESC, v.id DESC", p):
        d = dict(r); d["created"] = fmt_dt(d.pop("created_at")); out.append(d)
    return out

def has_review(uid, master=None, request_id=None):
    if request_id:
        q, p = "SELECT 1 FROM reviews WHERE user_id=? AND request_id=?", (uid, request_id)
    else:
        q, p = "SELECT 1 FROM reviews WHERE user_id=? AND master=? AND request_id IS NULL", (uid, master)
    return db().execute(q, p).fetchone() is not None

def _refresh_rating(con, master):
    r = con.execute("SELECT AVG(rating) a, COUNT(*) n FROM reviews WHERE master=?", (master,)).fetchone()
    if r["n"]: con.execute("UPDATE masters SET rating=? WHERE name=?", (round(r["a"], 1), master))

def add_review(uid, master, rating, text, request_id=None):
    """Бросает sqlite3.IntegrityError, если такой отзыв от этого пользователя уже есть."""
    con = db()
    con.execute("INSERT INTO reviews(user_id,master,request_id,rating,text,created_at) VALUES(?,?,?,?,?,?)",
                (uid, master, request_id, rating, text, _now()))
    _refresh_rating(con, master); con.commit()

def delete_review(review_id, uid=None):
    """uid задан — удаляет только свой отзыв; None — любой (админ). Возвращает True, если удалён."""
    con = db()
    r = con.execute("SELECT master,user_id FROM reviews WHERE id=?", (review_id,)).fetchone()
    if not r or (uid is not None and r["user_id"] != uid): return False
    con.execute("DELETE FROM reviews WHERE id=?", (review_id,))
    _refresh_rating(con, r["master"]); con.commit(); return True

# ---------- профиль, тема ----------
def get_user_full(uid):
    r = db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    return dict(r) if r else None

def update_profile(uid, full_name, email, login):
    con = db()
    con.execute("UPDATE users SET full_name=?, email=?, login=? WHERE id=?", (full_name, email, login, uid)); con.commit()

def set_theme(uid, theme):
    if theme in THEMES:
        con = db(); con.execute("UPDATE users SET theme=? WHERE id=?", (theme, uid)); con.commit()

def is_resident(uid):
    u = get_user(uid)
    return bool(u) and u["role"] == "resident"

def profile_stats(u):
    con = db(); n = lambda q, *p: con.execute(q, p).fetchone()[0]  # noqa: E731
    if u["role"] == "master":
        name = u["master_name"]
        return dict(accepted=n("SELECT COUNT(*) FROM requests WHERE master=? AND accepted_at IS NOT NULL", name),
                    done=n("SELECT COUNT(*) FROM requests WHERE master=? AND status='done'", name),
                    reports=n("SELECT COUNT(*) FROM work_reports WHERE master=?", name),
                    reviews=n("SELECT COUNT(*) FROM reviews WHERE master=?", name))
    return dict(reviews=n("SELECT COUNT(*) FROM reviews WHERE user_id=?", u["id"]),
                chats=n("SELECT COUNT(DISTINCT request_id) FROM chat_messages WHERE resident_id=?", u["id"]))

# ---------- мастер принимает вызов ----------
def open_requests_at(addr):
    """Незавершённые заявки по адресу (для поиска дубликатов)."""
    return [dict(r) for r in db().execute("SELECT id,title,text,status FROM requests WHERE addr=? AND status!='done' ORDER BY id DESC", (addr,))]

def set_photo(rid, name):
    con = db(); con.execute("UPDATE requests SET photo=? WHERE id=?", (name, rid)); con.commit()

def update_own_request(rid, title, addr, text, cat, prio):
    con = db()
    con.execute("UPDATE requests SET title=?, addr=?, text=?, cat=?, prio=? WHERE id=?", (title, addr, text, cat, prio, rid))
    _log(con, rid, "Заявка отредактирована автором"); con.commit()

def my_requests(uid):
    return [_row(r) for r in db().execute("SELECT * FROM requests WHERE author_id=? ORDER BY id DESC", (uid,))]

def requests_for_training():
    return [dict(r) for r in db().execute("SELECT title,text,cat,prio FROM requests")]

def all_threads():
    """Все переписки жителей с мастерами (для администратора)."""
    out = []
    for r in db().execute(
            "SELECT m.request_id, m.resident_id, q.title, q.master, ru.full_name AS resident, COUNT(*) AS n, MAX(m.id) AS last_id "
            "FROM chat_messages m JOIN requests q ON q.id=m.request_id JOIN users ru ON ru.id=m.resident_id "
            "GROUP BY m.request_id, m.resident_id ORDER BY last_id DESC"):
        d = dict(r); last = db().execute("SELECT text,created_at FROM chat_messages WHERE id=?", (d.pop("last_id"),)).fetchone()
        d["last"], d["last_at"] = last["text"], fmt_dt(last["created_at"]); out.append(d)
    return out

def master_requests(name):
    rows = db().execute(
        "SELECT r.*, (SELECT COUNT(*) FROM work_reports w WHERE w.request_id=r.id) AS reports_n, "
        "(SELECT COUNT(*) FROM chat_messages c WHERE c.request_id=r.id AND c.read=0 AND c.sender_id=c.resident_id) AS unread "
        "FROM requests r WHERE r.master=? ORDER BY (r.status='done'), r.id DESC", (name,)).fetchall()
    return [_row(r) for r in rows]

def accept_request(rid, master):
    """Мастер принимает вызов: заявка «новая» → «в работе», открывается чат. False — принять нельзя."""
    con = db(); r = con.execute("SELECT master,status,accepted_at FROM requests WHERE id=?", (rid,)).fetchone()
    if not r or r["master"] != master or r["accepted_at"] or r["status"] == "done": return False
    con.execute("UPDATE requests SET accepted_at=?, status=CASE WHEN status='new' THEN 'work' ELSE status END WHERE id=?", (_now(), rid))
    _log(con, rid, f"Мастер принял вызов · {master}")
    notify_author(con, rid, f"Мастер {master} принял вызов по заявке №{rid:04d}. Можно написать ему в чат.")
    if r["status"] == "new": _log(con, rid, "Статус: " + STATUS["work"])
    con.commit(); return True

# ---------- чат жителя с мастером ----------
def chat_open(req):
    """Чат доступен, только если мастер назначен и принял вызов."""
    return bool(req and req.get("master") and req.get("accepted_at"))

def _msg(r):
    d = dict(r); d["time"] = d["created_at"][11:16]; d["date"] = d["created_at"][:10]; return d

def list_messages(rid, resident_id, after=0):
    return [_msg(r) for r in db().execute(
        "SELECT m.*, u.full_name AS author, u.role FROM chat_messages m JOIN users u ON u.id=m.sender_id "
        "WHERE m.request_id=? AND m.resident_id=? AND m.id>? ORDER BY m.id", (rid, resident_id, after))]

def add_message(rid, resident_id, sender_id, text):
    con = db()
    cur = con.execute("INSERT INTO chat_messages(request_id,resident_id,sender_id,text,created_at) VALUES(?,?,?,?,?)",
                      (rid, resident_id, sender_id, text, _now()))
    con.commit()
    return next(m for m in list_messages(rid, resident_id, cur.lastrowid - 1))

def mark_read(rid, resident_id, viewer_id):
    con = db(); con.execute("UPDATE chat_messages SET read=1 WHERE request_id=? AND resident_id=? AND sender_id!=? AND read=0",
                            (rid, resident_id, viewer_id)); con.commit()

def master_threads(name):
    """Ветки чата по заявкам мастера: [{request_id, title, resident_id, resident, last, unread}]."""
    out = []
    for r in db().execute(
            "SELECT m.request_id, m.resident_id, q.title, u.full_name AS resident, MAX(m.id) AS last_id, "
            "SUM(CASE WHEN m.read=0 AND m.sender_id=m.resident_id THEN 1 ELSE 0 END) AS unread "
            "FROM chat_messages m JOIN requests q ON q.id=m.request_id JOIN users u ON u.id=m.resident_id "
            "WHERE q.master=? GROUP BY m.request_id, m.resident_id ORDER BY last_id DESC", (name,)):
        d = dict(r); d["last"] = db().execute("SELECT text FROM chat_messages WHERE id=?", (d.pop("last_id"),)).fetchone()[0]; out.append(d)
    return out

def resident_threads(uid):
    return [dict(r) for r in db().execute(
        "SELECT m.request_id, q.title, q.master, MAX(m.id) AS last_id, "
        "SUM(CASE WHEN m.read=0 AND m.sender_id!=m.resident_id THEN 1 ELSE 0 END) AS unread "
        "FROM chat_messages m JOIN requests q ON q.id=m.request_id WHERE m.resident_id=? "
        "GROUP BY m.request_id ORDER BY last_id DESC", (uid,))]

def unread_messages(user):
    """Число непрочитанных сообщений для значка в шапке."""
    if not user: return 0
    con = db()
    if user["role"] == "master":
        return con.execute("SELECT COUNT(*) FROM chat_messages m JOIN requests q ON q.id=m.request_id "
                           "WHERE q.master=? AND m.read=0 AND m.sender_id=m.resident_id", (user["master_name"],)).fetchone()[0]
    return con.execute("SELECT COUNT(*) FROM chat_messages WHERE resident_id=? AND read=0 AND sender_id!=resident_id", (user["id"],)).fetchone()[0]

# ---------- отчёты мастеров о проделанной работе ----------
def add_report(rid, master, author_id, what, hours, materials, result):
    """Сохраняет (доставляет) отчёт. Результат «выполнена полностью» закрывает заявку. Возвращает номер отчёта."""
    con = db()
    cur = con.execute("INSERT INTO work_reports(request_id,master,author_id,what,hours,materials,result,created_at) VALUES(?,?,?,?,?,?,?,?)",
                      (rid, master, author_id, what, hours, materials or None, result, _now()))
    _log(con, rid, f"Мастер отправил отчёт: {REPORT_RESULTS[result].lower()}")
    notify(con, None, f"Мастер {master} отправил отчёт по заявке №{rid:04d}: {REPORT_RESULTS[result].lower()}", "/admin/reports", "request")
    notify_author(con, rid, f"Мастер {master} отправил отчёт по заявке №{rid:04d}: {REPORT_RESULTS[result].lower()}")
    if result == "done":
        old = con.execute("SELECT status FROM requests WHERE id=?", (rid,)).fetchone()
        if old and old["status"] != "done":
            con.execute("UPDATE requests SET status='done' WHERE id=?", (rid,)); _log(con, rid, "Статус: " + STATUS["done"])
            notify_author(con, rid, f"Статус заявки №{rid:04d} изменён: {STATUS['done']}"); _on_status(con, rid, "done")
    con.commit(); return cur.lastrowid

def list_reports(request_id=None, master=None):
    w, p = ["1=1"], []
    if request_id: w.append("w.request_id=?"); p.append(request_id)
    if master: w.append("w.master=?"); p.append(master)
    out = []
    for r in db().execute("SELECT w.*, q.title, q.addr FROM work_reports w JOIN requests q ON q.id=w.request_id "
                          f"WHERE {' AND '.join(w)} ORDER BY w.id DESC", p):
        d = dict(r); d["created"] = fmt_dt(d.pop("created_at")); d["result_name"] = REPORT_RESULTS.get(d["result"], d["result"]); out.append(d)
    return out

def unread_reports():
    return db().execute("SELECT COUNT(*) FROM work_reports WHERE admin_read=0").fetchone()[0]

def mark_reports_read():
    con = db(); con.execute("UPDATE work_reports SET admin_read=1 WHERE admin_read=0"); con.commit()

# ---------- уведомления ----------
EMAIL_ASYNC = True   # письма уходят в фоне, чтобы не тормозить страницы (в тестах выключается)

def _email(con, user_id, text):
    """Дублирует уведомление письмом, если настроен SMTP (см. mailer.py) и у пользователя включены письма.
    Администратору — на адрес из переменной ADMIN_EMAIL. Учебные адреса (@smartyard.local, @demo.local) пропускаются."""
    try:
        import mailer
        if not mailer.configured(): return
        if user_id is None: to = os.environ.get("ADMIN_EMAIL")
        else:
            u = con.execute("SELECT email,email_notify FROM users WHERE id=?", (user_id,)).fetchone()
            to = u["email"] if u and u["email_notify"] else None
        if not to or to.endswith(("@smartyard.local", "@demo.local")): return
    except Exception:   # noqa: BLE001 — письмо не должно ломать основную операцию
        return
    def send():
        try: mailer.send_text(to, "Умный двор: уведомление", text)
        except Exception: pass   # noqa: BLE001
    if EMAIL_ASYNC: threading.Thread(target=send, daemon=True).start()
    else: send()

NOTIF_KINDS = {"request": ("📋", "Заявки"), "intercom": ("📞", "Домофон"), "door": ("🚪", "Дверь"), "elevator": ("🛗", "Лифт"),
               "equipment": ("🔧", "Оборудование"), "utilities": ("💧", "Ресурсы"), "news": ("📰", "Новости"), "system": ("🔔", "Система")}

def notify(con, user_id, text, link=None, kind="system"):
    """Добавляет уведомление (user_id=None — администратору). kind — тип события для центра уведомлений.
    Работает в транзакции вызывающего кода."""
    con.execute("INSERT INTO notifications(user_id,text,link,created_at,kind) VALUES(?,?,?,?,?)", (user_id, text, link, _now(), kind))
    _email(con, user_id, text)

def notify_author(con, rid, text):
    r = con.execute("SELECT author_id FROM requests WHERE id=?", (rid,)).fetchone()
    if r and r["author_id"]: notify(con, r["author_id"], text, f"/requests/{rid}", "request")

def notify_master(con, master_name, text, link="/cabinet/"):
    u = con.execute("SELECT id FROM users WHERE master_name=?", (master_name,)).fetchone()
    if u: notify(con, u["id"], text, link, "request")

def list_notifications(user_id=None, limit=60, kind=None):
    out = []
    for r in db().execute("SELECT * FROM notifications WHERE user_id IS ? AND (? IS NULL OR kind=?) ORDER BY id DESC LIMIT ?", (user_id, kind, kind, limit)):
        d = dict(r); d["created"] = fmt_dt(d.pop("created_at")); d["icon"] = NOTIF_KINDS.get(d["kind"], ("🔔", ""))[0]; out.append(d)
    return out

def notification_kinds(user_id=None):
    """Типы событий с числом уведомлений — для фильтров центра уведомлений."""
    return [(k, NOTIF_KINDS.get(k, ("🔔", k))[0], NOTIF_KINDS.get(k, ("🔔", k))[1], n) for k, n in db().execute(
        "SELECT kind, COUNT(*) FROM notifications WHERE user_id IS ? GROUP BY kind ORDER BY COUNT(*) DESC", (user_id,))]

def unread_notifications(user_id=None):
    return db().execute("SELECT COUNT(*) FROM notifications WHERE user_id IS ? AND read=0", (user_id,)).fetchone()[0]

def mark_notifications_read(user_id=None):
    con = db(); con.execute("UPDATE notifications SET read=1 WHERE user_id IS ? AND read=0", (user_id,)); con.commit()

def clear_notifications(user_id=None):
    con = db(); con.execute("DELETE FROM notifications WHERE user_id IS ?", (user_id,)); con.commit()

# ---------- безопасность: пароль администратора, попытки входа ----------
ADMIN_DEFAULT_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_DEFAULT_PASS = os.environ.get("ADMIN_PASS", "admin123")
LOGIN_LIMIT, LOGIN_WINDOW_MIN = 5, 15

def _setting(key):
    r = db().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r["value"] if r else None

def admin_password_ok(pw):
    """Пароль администратора: после смены — хеш в базе; до смены — значение по умолчанию (admin123 или ADMIN_PASS)."""
    h = _setting("admin_password_hash")
    if h: return check_password_hash(h, pw)
    return secrets.compare_digest(pw.encode(), ADMIN_DEFAULT_PASS.encode())

def admin_uses_default():
    return _setting("admin_password_hash") is None

def set_admin_password(pw):
    con = db()
    con.execute("INSERT INTO settings(key,value) VALUES('admin_password_hash',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (generate_password_hash(pw),)); con.commit()

def login_locked(ident):
    """True, если по этому логину слишком много неудачных попыток за последние минуты."""
    since = (datetime.now() - timedelta(minutes=LOGIN_WINDOW_MIN)).isoformat(timespec="seconds")
    return db().execute("SELECT COUNT(*) FROM login_attempts WHERE ident=? AND at>?", (ident.lower(), since)).fetchone()[0] >= LOGIN_LIMIT

def login_failed(ident):
    con = db(); con.execute("INSERT INTO login_attempts(ident,at) VALUES(?,?)", (ident.lower(), _now())); con.commit()

def login_clear(ident):
    con = db(); con.execute("DELETE FROM login_attempts WHERE ident=?", (ident.lower(),)); con.commit()

# ---------- администратор: пользователи и мастера ----------
def list_users():
    return [dict(r) for r in db().execute(
        "SELECT id,full_name,email,login,role,master_name,created_at,blocked,must_change FROM users ORDER BY role, id")]

def set_blocked(uid, flag):
    con = db(); con.execute("UPDATE users SET blocked=? WHERE id=? AND role='resident'", (1 if flag else 0, uid)); con.commit()

def temp_password():
    """Временный пароль: буквы + цифры (удовлетворяет правилам сложности)."""
    letters, digits = "abcdefghjkmnpqrstuvwxyz", "23456789"
    chars = [secrets.choice(letters.upper()), secrets.choice(letters), secrets.choice(digits)] + \
            [secrets.choice(letters + digits) for _ in range(7)]
    secrets.SystemRandom().shuffle(chars); return "".join(chars)

def admin_reset_password(uid):
    """Выдаёт временный пароль; пользователь обязан сменить его при входе. Возвращает пароль (показывается администратору один раз)."""
    pw = temp_password(); con = db()
    con.execute("UPDATE users SET password_hash=?, must_change=1 WHERE id=?", (generate_password_hash(pw), uid)); con.commit(); return pw

def add_master(name, cat, specialty, phone):
    """Создаёт мастера и его аккаунт. Возвращает (логин, временный пароль)."""
    con = db()
    con.execute("INSERT INTO masters(name,cat,phone,specialty,status,rating) VALUES(?,?,?,?,'Свободен',0)", (name, cat, phone, specialty))
    rowid = con.execute("SELECT rowid FROM masters WHERE name=?", (name,)).fetchone()[0]
    login, pw = f"master{rowid}", temp_password()
    con.execute("INSERT INTO users(full_name,email,login,password_hash,created_at,role,master_name,must_change) VALUES(?,?,?,?,?,'master',?,1)",
                (name, f"master{rowid}@smartyard.local", login, generate_password_hash(pw), _now(), name))
    con.commit(); return login, pw

# ---------- сроки и просрочка ----------
def _set_setting(key, value):
    con = db(); con.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value)); con.commit()

def check_overdue():
    """Один раз по каждой просроченной заявке уведомляет администратора и назначенного мастера. Возвращает число новых просрочек."""
    con = db(); n = 0
    for r in con.execute("SELECT id,title,prio,status,master,created_at FROM requests WHERE status!='done' AND overdue_notified=0").fetchall():
        if not is_overdue(r["status"], r["prio"], r["created_at"]): continue
        text = f"⏰ Заявка №{r['id']:04d} «{r['title']}» просрочена (срок для приоритета «{PRIORITY[r['prio']]}» — {SLA_HOURS[r['prio']]} ч)"
        notify(con, None, text, f"/requests/{r['id']}", "request")
        if r["master"]: notify_master(con, r["master"], text, "/cabinet/")
        con.execute("UPDATE requests SET overdue_notified=1 WHERE id=?", (r["id"],)); n += 1
    if n: con.commit()
    return n

def maybe_check_overdue(every_min=10):
    """Проверка просрочек не чаще раза в несколько минут (вызывается при открытии страниц)."""
    last = _setting("last_overdue_check")
    if last and datetime.now() - datetime.fromisoformat(last) < timedelta(minutes=every_min): return 0
    n = check_overdue(); _set_setting("last_overdue_check", _now()); return n

def history_hours():
    """Длительность выполненных заявок (часы) — данные для прогноза срока: [{cat, prio, hours}]."""
    out = []
    for r in db().execute("SELECT cat,prio,created_at,done_at FROM requests WHERE status='done' AND done_at IS NOT NULL"):
        h = (datetime.fromisoformat(r["done_at"]) - datetime.fromisoformat(r["created_at"])).total_seconds() / 3600
        if h > 0: out.append(dict(cat=r["cat"], prio=r["prio"], hours=h))
    return out

def requests_for_analysis():
    return [dict(r) for r in db().execute("SELECT id,title,cat,addr,status,prio,master,created_at,done_at FROM requests ORDER BY id")]

def set_email_notify(uid, flag):
    con = db(); con.execute("UPDATE users SET email_notify=? WHERE id=?", (1 if flag else 0, uid)); con.commit()

# ---------- журнал действий администратора ----------
def audit(actor, action, details=""):
    con = db(); con.execute("INSERT INTO audit_log(at,actor,action,details) VALUES(?,?,?,?)", (_now(), actor, action, details)); con.commit()

def list_audit(limit=300):
    out = []
    for r in db().execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)):
        d = dict(r); d["when"] = f"{d['at'][8:10]}.{d['at'][5:7]}.{d['at'][:4]} {d['at'][11:16]}"; out.append(d)
    return out

# ---------- запись на визит мастера ----------
def _visit_row(r):
    d = dict(r); iso = d["starts_at"]; dt = datetime.fromisoformat(iso)
    d["when"] = f"{dt.day} {MONTHS[dt.month - 1]}, {dt:%H:%M}"; return d

def propose_visit(rid, starts_at, note):
    """Мастер предлагает время визита; прежнее непринятое предложение отменяется. Житель получает уведомление."""
    con = db()
    con.execute("UPDATE visits SET status='cancelled' WHERE request_id=? AND status='proposed'", (rid,))
    cur = con.execute("INSERT INTO visits(request_id,starts_at,note,status,created_at) VALUES(?,?,?,'proposed',?)", (rid, starts_at, note or None, _now()))
    v = _visit_row(con.execute("SELECT * FROM visits WHERE id=?", (cur.lastrowid,)).fetchone())
    _log(con, rid, f"Мастер предложил визит: {v['when']}")
    notify_author(con, rid, f"Мастер предлагает визит по заявке №{rid:04d}: {v['when']}. Подтвердите или предложите другое время в карточке заявки.")
    con.commit(); return v["id"]

def list_visits(rid):
    return [_visit_row(r) for r in db().execute("SELECT * FROM visits WHERE request_id=? AND status!='cancelled' ORDER BY id DESC", (rid,))]

def respond_visit(vid, rid, accept):
    """Житель подтверждает или отклоняет предложенный визит. Мастер получает уведомление."""
    con = db(); r = con.execute("SELECT * FROM visits WHERE id=? AND request_id=? AND status='proposed'", (vid, rid)).fetchone()
    if not r: return False
    con.execute("UPDATE visits SET status=? WHERE id=?", ("confirmed" if accept else "declined", vid))
    v = _visit_row(r); q = con.execute("SELECT master FROM requests WHERE id=?", (rid,)).fetchone()
    _log(con, rid, ("Житель подтвердил визит: " if accept else "Житель отклонил визит: ") + v["when"])
    if q and q["master"]:
        notify_master(con, q["master"], f"Житель {'подтвердил' if accept else 'отклонил'} визит по заявке №{rid:04d} ({v['when']})" +
                      ("" if accept else ". Предложите другое время."), "/cabinet/")
    con.commit(); return True

# ---------- рекомендации ИИ и график визитов ----------
def masters_with_load():
    """Мастера с числом активных заявок — вход для рекомендации ИИ-диспетчера."""
    return [dict(r) for r in db().execute(
        "SELECT m.name,m.cat,m.specialty,m.status,m.rating,"
        "(SELECT COUNT(*) FROM requests q WHERE q.master=m.name AND q.status!='done') AS load FROM masters m ORDER BY m.rowid")]

def reviews_for_ai():
    return [dict(r) for r in db().execute("SELECT v.master,v.rating,v.text,v.created_at FROM reviews v ORDER BY v.created_at")]

def upcoming_visits(master=None, limit=60):
    """Предстоящие визиты (предложенные и подтверждённые), по времени. Для графика администратора и кабинета мастера."""
    w, p = ["v.status IN ('proposed','confirmed')", "v.starts_at>=?"], [datetime.now().strftime("%Y-%m-%dT%H:%M")]
    if master: w.append("q.master=?"); p.append(master)
    out = []
    for r in db().execute("SELECT v.*, q.title, q.addr, q.master FROM visits v JOIN requests q ON q.id=v.request_id "
                          f"WHERE {' AND '.join(w)} ORDER BY v.starts_at LIMIT ?", (*p, limit)):
        d = _visit_row(r); d["title"], d["addr"], d["master"] = r["title"], r["addr"], r["master"]
        dt = datetime.fromisoformat(r["starts_at"]); d["day"] = f"{WEEKDAYS[dt.weekday()].capitalize()}, {dt.day} {MONTHS[dt.month - 1]}"; d["time"] = f"{dt:%H:%M}"
        out.append(d)
    return out

def get_visit(vid):
    r = db().execute("SELECT v.*, q.title, q.addr, q.master, q.author_id FROM visits v JOIN requests q ON q.id=v.request_id WHERE v.id=?", (vid,)).fetchone()
    return dict(r) if r else None

def kpi():
    """Показатели эффективности для аналитики: выполнение в срок, среднее время, просрочки, оценки."""
    rows = requests_for_analysis(); total = len(rows)
    done = [r for r in rows if r["status"] == "done" and r["done_at"]]
    ontime = [r for r in done if (datetime.fromisoformat(r["done_at"]) - datetime.fromisoformat(r["created_at"])).total_seconds() / 3600 <= SLA_HOURS.get(r["prio"], 72)]
    hours = sorted((datetime.fromisoformat(r["done_at"]) - datetime.fromisoformat(r["created_at"])).total_seconds() / 3600 for r in done)
    rat = db().execute("SELECT AVG(rating), COUNT(*) FROM reviews").fetchone()
    return dict(total=total, done=len(done), done_pct=round(len(done) / total * 100) if total else 0,
                ontime_pct=round(len(ontime) / len(done) * 100) if done else None,
                median_hours=hours[len(hours) // 2] if hours else None,
                overdue=sum(is_overdue(r["status"], r["prio"], r["created_at"]) for r in rows),
                avg_rating=round(rat[0], 1) if rat[1] else None, reviews_n=rat[1])

# ---------- новости ----------
NEWS_MAX_PENDING = 3   # сколько непроверенных предложений может быть у одного жителя

def _news_row(r):
    d = dict(r); d["created"] = fmt_dt(d["created_at"]); d["published"] = fmt_dt(d["published_at"]) if d.get("published_at") else ""
    d["status_name"] = {"proposed": "На модерации", "approved": "Опубликована", "rejected": "Отклонена"}.get(d["status"], d["status"]); return d

def list_news(status="approved", limit=50, author_id=None):
    w, p = ["n.status=?"], [status]
    if author_id: w.append("n.author_id=?"); p.append(author_id)
    order = "n.published_at DESC, n.id DESC" if status == "approved" else "n.id DESC"
    return [_news_row(r) for r in db().execute(
        "SELECT n.*, u.full_name AS author FROM news n LEFT JOIN users u ON u.id=n.author_id "
        f"WHERE {' AND '.join(w)} ORDER BY {order} LIMIT ?", (*p, limit))]

def my_news(uid):
    return [_news_row(r) for r in db().execute("SELECT n.*, NULL AS author FROM news n WHERE n.author_id=? ORDER BY n.id DESC", (uid,))]

def get_news(nid):
    r = db().execute("SELECT n.*, u.full_name AS author FROM news n LEFT JOIN users u ON u.id=n.author_id WHERE n.id=?", (nid,)).fetchone()
    return _news_row(r) if r else None

def proposed_news_count():
    return db().execute("SELECT COUNT(*) FROM news WHERE status='proposed'").fetchone()[0]

def pending_news_of(uid):
    return db().execute("SELECT COUNT(*) FROM news WHERE author_id=? AND status='proposed'", (uid,)).fetchone()[0]

def add_news_admin(title, body):
    """Новость от администратора — публикуется сразу; жители получают уведомление."""
    con = db(); cur = con.execute("INSERT INTO news(title,body,author_id,status,created_at,published_at) VALUES(?,?,NULL,'approved',?,?)", (title, body, _now(), _now()))
    for u in con.execute("SELECT id FROM users").fetchall(): notify(con, u["id"], f"Новость: {title}", "/news/", "news")
    con.commit(); return cur.lastrowid

def propose_news(uid, title, body):
    """Житель предлагает новость: она попадает на модерацию, администратор получает уведомление."""
    con = db(); cur = con.execute("INSERT INTO news(title,body,author_id,status,created_at) VALUES(?,?,?,'proposed',?)", (title, body, uid, _now()))
    u = con.execute("SELECT full_name FROM users WHERE id=?", (uid,)).fetchone()
    notify(con, None, f"Предложена новость «{title}» от {u['full_name'] if u else 'жителя'} — ждёт модерации", "/admin/news", "news")
    con.commit(); return cur.lastrowid

def moderate_news(nid, approve, reason=""):
    """Одобрение (публикация) или отклонение предложенной новости; автор получает уведомление. False — новость уже обработана."""
    con = db(); n = con.execute("SELECT * FROM news WHERE id=? AND status='proposed'", (nid,)).fetchone()
    if not n: return False
    if approve:
        con.execute("UPDATE news SET status='approved', published_at=?, reject_reason=NULL WHERE id=?", (_now(), nid))
        if n["author_id"]: notify(con, n["author_id"], f"Ваша новость «{n['title']}» одобрена и опубликована в ленте", "/news/", "news")
    else:
        con.execute("UPDATE news SET status='rejected', reject_reason=? WHERE id=?", (reason or None, nid))
        if n["author_id"]: notify(con, n["author_id"], f"Ваша новость «{n['title']}» отклонена" + (f": {reason}" if reason else ""), "/news/", "news")
    con.commit(); return True

def update_news(nid, title, body):
    con = db(); con.execute("UPDATE news SET title=?, body=? WHERE id=?", (title, body, nid)); con.commit()

def delete_news(nid):
    con = db(); con.execute("DELETE FROM news WHERE id=?", (nid,)); con.commit()

def _seed_news(con):
    if con.execute("SELECT 1 FROM news").fetchone(): return
    now = datetime.now()
    for days, title, body in ((6, "Запущена система «Умный двор»", "Теперь подавать заявки, общаться с мастерами и следить за их статусом можно в одном приложении. Если что-то не работает — напишите заявку, мы ответим."),
                              (3, "Субботник во дворе", "Приглашаем жителей на совместную уборку двора и высадку цветов. Инвентарь и перчатки выдаём на месте."),
                              (1, "Плановые работы на лифтах", "Мастера проведут профилактический осмотр лифтов. Во время осмотра лифт может быть недоступен до часа — спасибо за понимание.")):
        t = (now - timedelta(days=days)).isoformat(timespec="seconds")
        con.execute("INSERT INTO news(title,body,author_id,status,created_at,published_at) VALUES(?,?,NULL,'approved',?,?)", (title, body, t, t))

def _seed_devices(con):
    """Демонстрационные устройства (оборудование не подключено — все состояния имитируются)."""
    if con.execute("SELECT 1 FROM devices").fetchone(): return
    import json
    houses = [r[0] for r in con.execute("SELECT address FROM houses ORDER BY id")]
    def add(kind, name, zone=None, house=None, state="ok", meta=None):
        con.execute("INSERT INTO devices(kind,name,zone,house,state,meta,updated_at) VALUES(?,?,?,?,?,?,?)", (kind, name, zone, house, state, json.dumps(meta or {}, ensure_ascii=False), _now()))
    add("barrier", "Шлагбаум — въезд во двор", "парковка", None, "closed")
    for i, h in enumerate(houses):
        for n in (1, 2):
            add("elevator", f"Лифт №{n}", None, h, "maintenance" if (i == len(houses) - 1 and n == 2) else "ok",
                dict(floors=9, last_service="15.11.2026", next_service="15.02.2027", company="сервисная организация (демо)"))
    for n, nm in enumerate(("Въезд во двор", "Центр двора", "Задний двор"), 1): add("camera", f"Камера {n} — {nm}", "двор", None, "online")
    for h in houses: add("camera", f"Подъезд дома {h.split(',')[-1].strip()}", "подъезд", h, "online")
    add("camera", "Парковка — север", "парковка", None, "online"); add("camera", "Парковка — юг", "парковка", None, "offline")
    add("camera", "Площадка — игровая зона", "детская площадка", None, "online"); add("camera", "Площадка — спортивная зона", "детская площадка", None, "online")
    for dist, street, nm in (("Есиль", "пр. Мангилик Ел", "Мангилик Ел, 25"), ("Есиль", "ул. Туран", "Туран, 18"), ("Сарыарка", "пр. Республики", "Республики, 12"),
                             ("Сарыарка", "ул. Бейбитшилик", "Бейбитшилик, 40"), ("Алматы", "пр. Абылай хана", "Абылай хана, 8"), ("Алматы", "ул. Богенбай батыра", "Богенбай батыра, 30"),
                             ("Байконур", "ул. Кошкарбаева", "Кошкарбаева, 5"), ("Байконур", "пр. Кабанбай батыра", "Кабанбай батыра, 15")):
        add("city_camera", f"Камера «{nm}»", None, None, "online", dict(district=dist, street=street))

# ---------- демо-данные (как в макете: 24 заявки = 6 новых + 8 в работе + 10 выполнено) ----------
def _seed(con):
    now = datetime.now()
    con.executemany("INSERT INTO masters(name,cat,phone,specialty,status,rating) VALUES(?,?,?,?,?,?)", MASTERS_SEED)
    def add(rid, title, cat, addr, master, st, prio, ago, due, author, text, hist):
        con.execute("INSERT INTO requests(id,title,cat,addr,master,status,prio,created_at,due,author,text) VALUES(?,?,?,?,?,?,?,?,?,?,?)", (rid, title, cat, addr, master, st, prio,
                    (now - ago).isoformat(timespec="seconds"), due, author, text))
        for t, e in hist: con.execute("INSERT INTO history(request_id,time,text) VALUES(?,?,?)", (rid, t, e))
    h = timedelta
    add(24, "Яма на въезде во двор", "Дорожные работы", "Жиембет Жырау, 2", "Дмитрий Ким", "work", "high", h(hours=2), "До 6 ноября", "Анна · житель дома 2",
        "Яма на дороге возле университета, у въезда во двор. После дождя заполняется водой, автомобилям сложно проехать. Просьба восстановить покрытие и сделать въезд безопасным.",
        [("09:40", "Заявка создана"), ("10:15", "Назначен мастер · Дмитрий Ким")])
    add(23, "Не горит фонарь у подъезда", "Освещение", "Жиембет Жырау, 2", None, "new", "mid", h(hours=3), "До 8 ноября", "Жилец дома 2", "Фонарь у подъезда не работает.", [("08:15", "Заявка создана")])
    add(22, "Переполнены контейнеры", "Уборка территории", "Жиембет Жырау, 4", None, "new", "mid", h(hours=20), "До 8 ноября", "Жилец дома 4", "Контейнеры переполнены.", [("18:30", "Заявка создана")])
    add(21, "Ремонт качелей", "Детская площадка", "Жиембет Жырау, 6", "Серик Бейсенов", "work", "high", h(hours=26), "До 9 ноября", "Жилец дома 6", "Сломаны качели.", [("15:20", "Заявка создана")])
    add(20, "Протечка в подвале", "Сантехника", "Жиембет Жырау, 4", "Алексей Иванов", "work", "high", h(days=2), "До 7 ноября", "Жилец дома 4", "Протечка в подвале.", [("12:00", "Заявка создана")])
    add(19, "Замена лампы в подъезде", "Освещение", "Жиембет Жырау, 2", "Ербол Касымов", "done", "low", h(days=3), "Выполнено", "Жилец дома 2", "Лампа перегорела.", [("10:00", "Заявка создана")])
    extra = [("Сломана скамейка", "Благоустройство"), ("Разбито стекло в подъезде", "Подъезды"), ("Не работает домофон", "Домофон"),
             ("Граффити на стене", "Уборка территории"), ("Засор канализации", "Сантехника"), ("Упало дерево", "Озеленение"),
             ("Не убран снег", "Уборка территории"), ("Шумит лифт", "Лифты"), ("Течёт крыша", "Кровля")]
    masters = ["Дмитрий Ким", "Серик Бейсенов", "Алексей Иванов", "Ербол Касымов"]
    for i, st in enumerate(["new"] * 4 + ["work"] * 5 + ["done"] * 9):
        title, cat = extra[i % 9]
        add(i + 1, title, cat, f"Жиембет Жырау, {2 + 2 * (i % 4)}", None if st == "new" else masters[i % 4], st, ["high", "mid", "low"][i % 3],
            h(days=4 + i), "Выполнено" if st == "done" else "До 12 ноября", "Житель", title + ".", [("10:00", "Заявка создана")])
