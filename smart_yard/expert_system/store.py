"""Работа экспертного модуля с SQLite (использует соединение data.db()). Только здесь SQL модуля."""
import json
from datetime import datetime
from data import db, list_requests, list_masters
from . import demo
from .engine import CRITERIA, EXPERTS
from .rules import RULES

SCHEMA = """
CREATE TABLE IF NOT EXISTS ex_pairwise(expert INTEGER PRIMARY KEY, matrix TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ex_scores(request_id INTEGER NOT NULL REFERENCES requests(id) ON DELETE CASCADE,
  expert INTEGER NOT NULL, crit INTEGER NOT NULL, score REAL NOT NULL, PRIMARY KEY(request_id, expert, crit));
CREATE TABLE IF NOT EXISTS ex_rules(rule_id TEXT PRIMARY KEY, name TEXT, if_text TEXT, then_text TEXT);
CREATE TABLE IF NOT EXISTS ex_sessions(id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, method TEXT,
  conclusion TEXT, kendall_w REAL, agg_cr REAL, warnings TEXT, weights TEXT, expert_cr TEXT, n_requests INTEGER);
CREATE TABLE IF NOT EXISTS ex_session_criteria(session_id INTEGER REFERENCES ex_sessions(id) ON DELETE CASCADE,
  pos INTEGER, name TEXT, direction TEXT, weight REAL);
CREATE TABLE IF NOT EXISTS ex_session_scores(session_id INTEGER REFERENCES ex_sessions(id) ON DELETE CASCADE,
  request_id INTEGER, expert INTEGER, crit INTEGER, score REAL);
CREATE TABLE IF NOT EXISTS ex_results(session_id INTEGER REFERENCES ex_sessions(id) ON DELETE CASCADE,
  request_id INTEGER, title TEXT, cat TEXT, addr TEXT, master TEXT, db_prio TEXT, rank INTEGER, total REAL,
  percent REAL, priority TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS ex_fired_rules(session_id INTEGER REFERENCES ex_sessions(id) ON DELETE CASCADE,
  request_id INTEGER, rule_id TEXT, rule_name TEXT, if_text TEXT, then_text TEXT, detail TEXT, advice TEXT);
CREATE TABLE IF NOT EXISTS ex_recommendations(session_id INTEGER REFERENCES ex_sessions(id) ON DELETE CASCADE,
  request_id INTEGER, text TEXT);
"""


def init():
    """Создаёт таблицы модуля, каталог правил и матрицы экспертов по умолчанию."""
    con = db()
    con.executescript(SCHEMA)
    for r in RULES:
        con.execute("INSERT OR REPLACE INTO ex_rules VALUES(?,?,?,?)", (r.rule_id, r.name, r.if_text, r.then_text))
    if not con.execute("SELECT 1 FROM ex_pairwise").fetchone():
        for e, m in enumerate(demo.demo_pairwise()):
            con.execute("INSERT INTO ex_pairwise VALUES(?,?)", (e, json.dumps(m)))
    con.commit()


# ---------- веса ----------
def get_pairwise():
    rows = {r["expert"]: json.loads(r["matrix"]) for r in db().execute("SELECT * FROM ex_pairwise")}
    return [rows[e] for e in range(len(EXPERTS))]


def save_pairwise(e, matrix):
    db().execute("INSERT OR REPLACE INTO ex_pairwise VALUES(?,?)", (e, json.dumps(matrix)))
    db().commit()


# ---------- оценки ----------
def candidates(limit=10):
    """Альтернативы = активные заявки из таблицы requests (самые свежие)."""
    items, _ = list_requests(active=True, limit=limit)
    return items


def get_scores(reqs):
    """scores[e][a][c]; None, если оценка ещё не выставлена."""
    s = {(r["request_id"], r["expert"], r["crit"]): r["score"] for r in db().execute("SELECT * FROM ex_scores")}
    return [[[s.get((q["id"], e, c)) for c in range(len(CRITERIA))] for q in reqs] for e in range(len(EXPERTS))]


def save_scores(e, values):
    """values: {(request_id, crit): score}."""
    for (rid, c), v in values.items():
        db().execute("INSERT OR REPLACE INTO ex_scores VALUES(?,?,?,?)", (rid, e, c, v))
    db().commit()


def fill_demo(reqs):
    for q in reqs:
        for e in range(len(EXPERTS)):
            for c in range(len(CRITERIA)):
                db().execute("INSERT OR REPLACE INTO ex_scores VALUES(?,?,?,?)", (q["id"], e, c, demo.demo_score(q, e, c)))
    db().commit()


def context():
    """Контекст для правил: свободные мастера по категориям, нагрузка мастеров и домов."""
    free = {}
    for m in list_masters():
        if m["status"] == "Свободен":
            free.setdefault(m["cat"], []).append(m["name"])
    m_act = {r["master"]: r["n"] for r in db().execute(
        "SELECT master, COUNT(*) n FROM requests WHERE status!='done' AND master IS NOT NULL GROUP BY master")}
    h_act = {r["addr"]: r["n"] for r in db().execute(
        "SELECT addr, COUNT(*) n FROM requests WHERE status!='done' GROUP BY addr")}
    return dict(free_by_cat=free, master_active=m_act, house_active=h_act)


# ---------- сессии (история) ----------
def save_session(reqs, scores, res):
    con = db()
    cur = con.execute("INSERT INTO ex_sessions(created_at,method,conclusion,kendall_w,agg_cr,warnings,weights,expert_cr,n_requests) "
                      "VALUES(?,?,?,?,?,?,?,?,?)",
                      (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "AHP + балльная оценка + правила", res["conclusion"],
                       res["kendall_w"], res["agg_cr"], json.dumps(res["warnings"], ensure_ascii=False),
                       json.dumps(res["weights"]), json.dumps(res["expert_cr"]), len(reqs)))
    sid = cur.lastrowid
    for i, (key, name, d, _hint) in enumerate(CRITERIA):
        con.execute("INSERT INTO ex_session_criteria VALUES(?,?,?,?,?)", (sid, i, name, d, res["weights"][i]))
    for e, table in enumerate(scores):
        for a, row in enumerate(table):
            for c, v in enumerate(row):
                con.execute("INSERT INTO ex_session_scores VALUES(?,?,?,?,?)", (sid, reqs[a]["id"], e, c, v))
    for it in res["items"]:
        con.execute("INSERT INTO ex_results VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (sid, it["rid"], it["title"], it["cat"], it["addr"], it["master"], it["db_prio"], it["rank"],
                     it["total"], it["percent"], it["priority"],
                     json.dumps(dict(mean=it["mean"], std=it["std"], contrib=it["contrib"], expert_totals=it["expert_totals"]))))
        for f in it["fired"]:
            con.execute("INSERT INTO ex_fired_rules VALUES(?,?,?,?,?,?,?,?)",
                        (sid, it["rid"], f["rule_id"], f["name"], f["if_text"], f["then_text"], f["detail"], f["advice"]))
            con.execute("INSERT INTO ex_recommendations VALUES(?,?,?)", (sid, it["rid"], f["advice"]))
    con.execute("INSERT INTO ex_recommendations VALUES(?,?,?)", (sid, None, res["conclusion"]))
    con.commit()
    return sid


def list_sessions(q="", date_from="", date_to=""):
    """История расчётов: поиск по заключению и заявкам, фильтр по датам (ГГГГ-ММ-ДД)."""
    rows = db().execute("SELECT s.id,s.created_at,s.conclusion,s.kendall_w,s.n_requests,"
                        "(SELECT group_concat(title||' '||addr, ' ') FROM ex_results r WHERE r.session_id=s.id) AS found_in "
                        "FROM ex_sessions s ORDER BY s.id DESC")
    q = q.strip().lower()
    return [dict(r) for r in rows
            if (not q or q in f"{r['conclusion']} {r['found_in'] or ''}".lower())
            and (not date_from or r["created_at"][:10] >= date_from)
            and (not date_to or r["created_at"][:10] <= date_to)]


def last_session_id():
    r = db().execute("SELECT MAX(id) m FROM ex_sessions").fetchone()
    return r["m"]


def delete_session(sid):
    db().execute("DELETE FROM ex_sessions WHERE id=?", (sid,))
    db().commit()


def load_session(sid):
    """Собирает результат из БД в тот же формат, что возвращает engine.evaluate()."""
    s = db().execute("SELECT * FROM ex_sessions WHERE id=?", (sid,)).fetchone()
    if not s:
        return None
    items = []
    for r in db().execute("SELECT * FROM ex_results WHERE session_id=? ORDER BY rank, request_id", (sid,)):
        d = json.loads(r["detail"])
        fired = [dict(rule_id=f["rule_id"], name=f["rule_name"], if_text=f["if_text"], then_text=f["then_text"],
                      detail=f["detail"], advice=f["advice"]) for f in db().execute(
            "SELECT * FROM ex_fired_rules WHERE session_id=? AND request_id=? ORDER BY rowid", (sid, r["request_id"]))]
        items.append(dict(rid=r["request_id"], title=r["title"], cat=r["cat"], addr=r["addr"], master=r["master"],
                          db_prio=r["db_prio"], rank=r["rank"], total=r["total"], percent=r["percent"],
                          priority=r["priority"], fired=fired, **d))
    return dict(id=sid, created_at=s["created_at"], conclusion=s["conclusion"], kendall_w=s["kendall_w"],
                agg_cr=s["agg_cr"], warnings=json.loads(s["warnings"]), weights=json.loads(s["weights"]),
                expert_cr=json.loads(s["expert_cr"]), items=items)
