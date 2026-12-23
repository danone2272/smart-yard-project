"""Логика «Умного дома»: устройства, журналы, домофон, шлагбаум и автомобили, лифты, камеры, телеметрия.
Данные хранятся в SQLite проекта (таблицы devices, smart_log, intercom_calls, guest_passes, cars, fav_cameras, telemetry_*)."""
import json
import random
import re
import secrets
from datetime import datetime, timedelta

from data import db, notify, _now, fmt_dt, MONTHS
import smart_home
from extras import current_house

CALL_TIMEOUT_SEC = 30          # пропущенный вызов: никто не принял за 30 секунд
BARRIER_AUTO_CLOSE_SEC = 10    # при проезде разрешённой машины шлагбаум закрывается сам
MAX_GUESTS, MAX_CARS = 5, 3
VISITORS = ["Курьер", "Почтальон", "Гость", "Сосед", "Неизвестный посетитель", "Служба доставки еды"]
STATES_LIFT = {"ok": "Работает", "fault": "Неисправен", "maintenance": "Обслуживание"}
LIFT_NOTIF = {"fault": "неисправен", "maintenance": "на обслуживании", "ok": "снова работает"}
adapter = smart_home.get_adapter()


# ---------------------------------------------------------------- общее
def log(kind, event, details="", device_id=None, user_id=None):
    con = db(); con.execute("INSERT INTO smart_log(kind,device_id,user_id,event,details,at,house) VALUES(?,?,?,?,?,?,?)", (kind, device_id, user_id, event, details, _now(), current_house())); con.commit()

def list_log(kind, user_id=None, limit=15):
    w, p = ["l.kind=?"], [kind]
    if user_id: w.append("l.user_id=?"); p.append(user_id)
    out = []
    for r in db().execute("SELECT l.*, d.name AS device FROM smart_log l LEFT JOIN devices d ON d.id=l.device_id "
                          f"WHERE {' AND '.join(w)} ORDER BY l.id DESC LIMIT ?", (*p, limit)):
        d = dict(r); d["time"] = fmt_dt(d["at"]); out.append(d)
    return out

def _dev(r):
    d = dict(r); d["meta"] = json.loads(d["meta"] or "{}"); return d

def devices(kind, zone=None):
    q, p = "SELECT * FROM devices WHERE kind=?", [kind]
    if zone: q += " AND zone=?"; p.append(zone)
    return [_dev(r) for r in db().execute(q + " ORDER BY id", p)]

def device(did):
    r = db().execute("SELECT * FROM devices WHERE id=?", (did,)).fetchone()
    return _dev(r) if r else None

def residents():
    return [r[0] for r in db().execute("SELECT id FROM users WHERE role='resident' AND blocked=0")]

def hub_stats(uid=None):
    con = db(); n = lambda q, *p: con.execute(q, p).fetchone()[0]   # noqa: E731
    st = dict(lifts_total=n("SELECT COUNT(*) FROM devices WHERE kind='elevator'"), lifts_bad=n("SELECT COUNT(*) FROM devices WHERE kind='elevator' AND state!='ok'"),
              cams_total=n("SELECT COUNT(*) FROM devices WHERE kind='camera'"), cams_online=n("SELECT COUNT(*) FROM devices WHERE kind='camera' AND state='online'"),
              city_total=n("SELECT COUNT(*) FROM devices WHERE kind='city_camera'"), barrier=barrier()["state"])
    st.update(calls=n("SELECT COUNT(*) FROM intercom_calls WHERE user_id=?", uid) if uid else 0, cars=n("SELECT COUNT(*) FROM cars WHERE user_id=?", uid) if uid else 0)
    return st


# ---------------------------------------------------------------- домофон
def _expire_ringing(con, uid):
    since = (datetime.now() - timedelta(seconds=CALL_TIMEOUT_SEC)).isoformat(timespec="seconds")
    for c in con.execute("SELECT id, visitor FROM intercom_calls WHERE user_id=? AND status='ringing' AND started_at<?", (uid, since)).fetchall():
        con.execute("UPDATE intercom_calls SET status='missed', ended_at=? WHERE id=?", (_now(), c["id"]))
        notify(con, uid, f"Пропущенный вызов домофона: {c['visitor']}", "/smart/intercom", "intercom")
    con.commit()

def current_call(uid):
    con = db(); _expire_ringing(con, uid)
    r = con.execute("SELECT * FROM intercom_calls WHERE user_id=? AND status IN ('ringing','answered') ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
    if not r: return None
    d = dict(r); d["seconds_left"] = max(0, CALL_TIMEOUT_SEC - int((datetime.now() - datetime.fromisoformat(d["started_at"])).total_seconds())) if d["status"] == "ringing" else None
    return d

def simulate_call(uid, visitor=None):
    """ДЕМО: имитирует входящий вызов домофона. Если уже идёт вызов — новый не создаётся."""
    if current_call(uid): return None
    con = db(); visitor = visitor if visitor in VISITORS else random.choice(VISITORS)
    cur = con.execute("INSERT INTO intercom_calls(user_id,visitor,status,started_at) VALUES(?,?,'ringing',?)", (uid, visitor, _now()))
    notify(con, uid, f"Входящий вызов домофона: {visitor}", "/smart/intercom", "intercom"); con.commit(); return cur.lastrowid

def call_action(uid, cid, action):
    """answer | decline | end. Возвращает True, если действие применимо к текущему состоянию вызова."""
    con = db(); c = con.execute("SELECT * FROM intercom_calls WHERE id=? AND user_id=?", (cid, uid)).fetchone()
    if not c: return False
    if action == "answer" and c["status"] == "ringing": new = "answered"
    elif action == "decline" and c["status"] == "ringing": new = "declined"
    elif action == "end" and c["status"] == "answered": new = "finished"
    else: return False
    con.execute("UPDATE intercom_calls SET status=?, ended_at=? WHERE id=?", (new, None if new == "answered" else _now(), cid)); con.commit(); return True

def open_door(uid, method, call_id=None):
    """Открывает дверь подъезда (через адаптер), пишет в историю открытий и в центр уведомлений."""
    res = adapter.open_door()
    if not res.get("ok"): return False
    log("door", "open", method, user_id=uid)
    con = db(); notify(con, uid, f"Дверь подъезда открыта ({method})", "/smart/intercom", "door")
    if call_id:   # открытие во время вызова считается завершением вызова
        con.execute("UPDATE intercom_calls SET status='finished', ended_at=? WHERE id=? AND user_id=? AND status IN ('ringing','answered')", (_now(), call_id, uid))
    con.commit(); return True

def list_calls(uid, limit=12):
    names = {"ringing": "Звонит", "answered": "Разговор", "missed": "Пропущен", "declined": "Отклонён", "finished": "Завершён"}
    out = []
    for r in db().execute("SELECT * FROM intercom_calls WHERE user_id=? ORDER BY id DESC LIMIT ?", (uid, limit)):
        d = dict(r); d["time"] = fmt_dt(d["started_at"]); d["status_name"] = names.get(d["status"], d["status"]); out.append(d)
    return out

def _valid_hours(h):
    return h in (1, 4, 24, 72)

def _until(hours): return (datetime.now() + timedelta(hours=hours)).isoformat(timespec="seconds")

def _pass_row(r):
    d = dict(r); d["until"] = fmt_dt(d["valid_to"]); d["expired"] = datetime.fromisoformat(d["valid_to"]) < datetime.now(); return d

def create_guest_door(uid, name, hours):
    """Гостевой код для двери подъезда (6 цифр, действует N часов)."""
    name = name.strip()
    if not 2 <= len(name) <= 40: return None, "Укажите имя гостя (2–40 символов)"
    if not _valid_hours(hours): return None, "Выберите срок действия"
    con = db()
    if con.execute("SELECT COUNT(*) FROM guest_passes WHERE user_id=? AND kind='door' AND active=1 AND valid_to>?", (uid, _now())).fetchone()[0] >= MAX_GUESTS:
        return None, f"Не больше {MAX_GUESTS} действующих гостевых кодов — отзовите ненужные"
    while True:
        code = f"{secrets.randbelow(1_000_000):06d}"
        if not con.execute("SELECT 1 FROM guest_passes WHERE kind='door' AND code=? AND active=1 AND valid_to>?", (code, _now())).fetchone(): break
    con.execute("INSERT INTO guest_passes(user_id,kind,name,code,valid_to,created_at) VALUES(?,'door',?,?,?,?)", (uid, name, code, _until(hours), _now())); con.commit()
    return code, None

def list_guests(uid, kind):
    return [_pass_row(r) for r in db().execute("SELECT * FROM guest_passes WHERE user_id=? AND kind=? AND active=1 ORDER BY id DESC LIMIT 20", (uid, kind))]

def revoke_guest(uid, pid):
    con = db(); cur = con.execute("UPDATE guest_passes SET active=0 WHERE id=? AND user_id=? AND active=1", (pid, uid)); con.commit(); return cur.rowcount > 0

def use_guest_code(code):
    """ДЕМО: гость вводит код у домофона. Возвращает (успех, имя гостя)."""
    con = db(); r = con.execute("SELECT * FROM guest_passes WHERE kind='door' AND code=? AND active=1 AND valid_to>?", (code.strip(), _now())).fetchone()
    if not r:
        log("door", "denied", f"неверный или просроченный код {code.strip()[:6]}"); return False, None
    if not adapter.open_door().get("ok"): return False, None
    log("door", "open", f"гость «{r['name']}» по коду", user_id=r["user_id"])
    notify(con, r["user_id"], f"Гость «{r['name']}» вошёл по коду", "/smart/intercom", "door"); con.commit(); return True, r["name"]


# ---------------------------------------------------------------- шлагбаум и автомобили
CYR = str.maketrans("АВЕКМНОРСТХ", "ABEKMHOPCTX")
PLATE_RE = re.compile(r"^\d{3}[A-Z]{2,3}\d{2}$")

def normalize_plate(raw):
    return re.sub(r"[\s\-]", "", (raw or "").upper()).translate(CYR)

def barrier():
    """Шлагбаум с «ленивым» автозакрытием после проезда."""
    h = current_house()
    def own():
        return next((x for x in devices("barrier") if x["house"] == h), None)
    if not own():
        con = db(); con.execute("INSERT INTO devices(kind,name,zone,house,state,meta,updated_at) VALUES('barrier','Шлагбаум','парковка',?,'closed','{}',?)", (h, _now())); con.commit()
    d = own()
    until = d["meta"].get("auto_close_at")
    if d["state"] == "open" and until and datetime.fromisoformat(until) < datetime.now():
        con = db(); con.execute("UPDATE devices SET state='closed', meta=?, updated_at=? WHERE id=?", (json.dumps({}), _now(), d["id"])); con.commit()
        log("barrier", "auto_close", "закрылся автоматически после проезда", d["id"]); d = own()
    return d

def barrier_set(uid, state, actor="житель"):
    d = barrier(); res = adapter.set_barrier(state)
    if not res.get("ok") or state not in ("open", "closed"): return False
    con = db(); con.execute("UPDATE devices SET state=?, meta=?, updated_at=? WHERE id=?", (state, json.dumps({}), _now(), d["id"])); con.commit()
    log("barrier", "open" if state == "open" else "close", f"вручную ({actor})", d["id"], uid); return True

def add_car(uid, plate, model):
    plate = normalize_plate(plate); model = (model or "").strip()[:40]
    if not PLATE_RE.match(plate): return None, "Номер в формате 123ABC01 (3 цифры, 2–3 буквы, 2 цифры региона)"
    con = db()
    if con.execute("SELECT COUNT(*) FROM cars WHERE user_id=?", (uid,)).fetchone()[0] >= MAX_CARS: return None, f"Можно зарегистрировать не больше {MAX_CARS} автомобилей"
    if con.execute("SELECT 1 FROM cars WHERE plate=?", (plate,)).fetchone(): return None, "Автомобиль с таким номером уже зарегистрирован"
    con.execute("INSERT INTO cars(user_id,plate,model,created_at) VALUES(?,?,?,?)", (uid, plate, model or None, _now())); con.commit(); return plate, None

def remove_car(uid, cid, admin=False):
    con = db(); cur = con.execute("DELETE FROM cars WHERE id=?" + ("" if admin else " AND user_id=?"), (cid,) if admin else (cid, uid)); con.commit(); return cur.rowcount > 0

def list_cars(uid=None):
    q = "SELECT c.*, u.full_name AS owner FROM cars c JOIN users u ON u.id=c.user_id" + (" WHERE c.user_id=?" if uid else "") + " ORDER BY c.id DESC"
    return [dict(r) for r in db().execute(q, (uid,) if uid else ())]

def create_guest_car(uid, name, plate, hours):
    name = name.strip(); plate = normalize_plate(plate)
    if not 2 <= len(name) <= 40: return None, "Укажите имя гостя (2–40 символов)"
    if not PLATE_RE.match(plate): return None, "Номер в формате 123ABC01"
    if not _valid_hours(hours): return None, "Выберите срок действия"
    con = db()
    if con.execute("SELECT COUNT(*) FROM guest_passes WHERE user_id=? AND kind='barrier' AND active=1 AND valid_to>?", (uid, _now())).fetchone()[0] >= MAX_GUESTS:
        return None, f"Не больше {MAX_GUESTS} действующих гостевых пропусков"
    con.execute("INSERT INTO guest_passes(user_id,kind,name,plate,valid_to,created_at) VALUES(?,'barrier',?,?,?,?)", (uid, name, plate, _until(hours), _now())); con.commit(); return plate, None

def simulate_pass(plate, direction):
    """ДЕМО: имитирует подъезд автомобиля к шлагбауму. Возвращает (результат, владелец/гость, номер)."""
    plate = normalize_plate(plate); d = barrier(); con = db()
    if not PLATE_RE.match(plate): return "invalid", None, plate
    car = con.execute("SELECT c.*, u.full_name FROM cars c JOIN users u ON u.id=c.user_id WHERE c.plate=?", (plate,)).fetchone()
    guest = None if car else con.execute("SELECT * FROM guest_passes WHERE kind='barrier' AND plate=? AND active=1 AND valid_to>? ORDER BY id DESC LIMIT 1", (plate, _now())).fetchone()
    d_ = "in" if direction == "in" else "out"
    if car or guest:
        who = car["full_name"] if car else f"гость «{guest['name']}»"; uid = car["user_id"] if car else guest["user_id"]
        res = adapter.set_barrier("open")
        if res.get("ok"):
            con.execute("UPDATE devices SET state='open', meta=?, updated_at=? WHERE id=?",
                        (json.dumps({"auto_close_at": (datetime.now() + timedelta(seconds=BARRIER_AUTO_CLOSE_SEC)).isoformat(timespec="seconds")}), _now(), d["id"])); con.commit()
        log("barrier", f"{d_}:{'allowed' if car else 'guest'}", f"{plate} · {who}", d["id"], uid)
        notify(con, uid, f"Шлагбаум: {'въезд' if d_ == 'in' else 'выезд'} автомобиля {plate}" + ("" if car else f" (гость «{guest['name']}»)"), "/smart/barrier", "equipment"); con.commit()
        return ("allowed" if car else "guest"), who, plate
    log("barrier", f"{d_}:denied", plate, d["id"])
    notify(con, None, f"Шлагбаум: попытка {'въезда' if d_ == 'in' else 'выезда'} неизвестного автомобиля {plate}", "/smart/barrier", "equipment"); con.commit()
    return "denied", None, plate

def barrier_history(uid=None, limit=15):
    names = {"allowed": "Разрешён (житель)", "guest": "Разрешён (гость)", "denied": "Отказ"}
    out = []
    for r in list_log("barrier", None, 60):
        if r["event"] in ("open", "close", "auto_close"):
            r["title"] = {"open": "Открыт вручную", "close": "Закрыт вручную", "auto_close": "Закрылся автоматически"}[r["event"]]; r["plate"] = ""
        else:
            dirn, res = r["event"].split(":"); r["title"] = ("Въезд · " if dirn == "in" else "Выезд · ") + names[res]; r["plate"] = (r["details"] or "")
        if uid and r["user_id"] not in (uid, None): continue
        out.append(r)
    return out[:limit]


# ---------------------------------------------------------------- лифты
def elevators():
    """Лифты, сгруппированные по домам: {дом: [лифты]}."""
    out = {}
    for d in devices("elevator"):
        d["state_name"] = STATES_LIFT[d["state"]]; out.setdefault(d["house"], []).append(d)
    return out

def call_elevator(uid, did, floor):
    d = device(did)
    if not d or d["kind"] != "elevator": return None, "Лифт не найден"
    if d["state"] != "ok": return None, f"Лифт «{d['name']}» сейчас недоступен: {STATES_LIFT[d['state']].lower()}"
    if not 1 <= floor <= d["meta"].get("floors", 9): return None, f"Этаж от 1 до {d['meta'].get('floors', 9)}"
    res = adapter.call_elevator(d, floor)
    if not res.get("ok"): return None, "Лифт не ответил"
    log("elevator", "call", f"этаж {floor}, прибытие ~{res['eta']} с", did, uid); return res["eta"], None

def set_elevator_state(did, state, admin_label="администратор"):
    """Меняет состояние лифта (ДЕМО-управление администратора) и рассылает уведомления жителям."""
    d = device(did)
    if not d or d["kind"] != "elevator" or state not in STATES_LIFT or d["state"] == state: return False
    con = db(); con.execute("UPDATE devices SET state=?, updated_at=? WHERE id=?", (state, _now(), did))
    text = f"Лифт «{d['name']}» (дом {d['house']}) {LIFT_NOTIF[state]}"
    for uid in residents(): notify(con, uid, text, "/smart/elevators", "elevator")
    notify(con, None, text, "/smart/elevators", "equipment"); con.commit()
    log("elevator", {"fault": "fault", "maintenance": "maintenance", "ok": "restored"}[state], f"{STATES_LIFT[d['state']]} → {STATES_LIFT[state]} ({admin_label})", did); return True


# ---------------------------------------------------------------- камеры
ZONES = ["двор", "подъезд", "парковка", "детская площадка"]

def cameras(uid=None, zone=None):
    favs = {r[0] for r in db().execute("SELECT device_id FROM fav_cameras WHERE user_id=?", (uid,))} if uid else set()
    out = devices("camera", zone)
    for d in out: d["fav"] = d["id"] in favs
    return out

def camera_groups(uid=None):
    """Камеры по зонам: [(зона, [камеры])] в фиксированном порядке."""
    cams = cameras(uid)
    return [(z, [c for c in cams if c["zone"] == z]) for z in ZONES if any(c["zone"] == z for c in cams)]

def toggle_fav(uid, did):
    d = device(did)
    if not d or d["kind"] not in ("camera", "city_camera"): return None
    con = db()
    if con.execute("SELECT 1 FROM fav_cameras WHERE user_id=? AND device_id=?", (uid, did)).fetchone():
        con.execute("DELETE FROM fav_cameras WHERE user_id=? AND device_id=?", (uid, did)); fav = False
    else:
        con.execute("INSERT INTO fav_cameras(user_id,device_id) VALUES(?,?)", (uid, did)); fav = True
    con.commit(); return fav

def is_fav(uid, did):
    return bool(uid) and db().execute("SELECT 1 FROM fav_cameras WHERE user_id=? AND device_id=?", (uid, did)).fetchone() is not None

def favorite_cameras(uid):
    return [dict(_dev(r), fav=True) for r in db().execute("SELECT d.* FROM devices d JOIN fav_cameras f ON f.device_id=d.id WHERE f.user_id=? ORDER BY d.kind, d.id", (uid,))]

def set_camera_state(did, state):
    """ДЕМО-управление администратора: имитация отключения/включения камеры; администратор получает уведомление."""
    d = device(did)
    if not d or d["kind"] not in ("camera", "city_camera") or state not in ("online", "offline") or d["state"] == state: return False
    con = db(); con.execute("UPDATE devices SET state=?, updated_at=? WHERE id=?", (state, _now(), did))
    notify(con, None, f"Камера «{d['name']}» {'не в сети' if state == 'offline' else 'снова в сети'}", f"/smart/camera/{did}", "equipment"); con.commit()
    log("camera", state, d["name"], did); return True

def city_cameras(district=None, street=None):
    out = [d for d in devices("city_camera") if (not district or d["meta"].get("district") == district) and (not street or d["meta"].get("street") == street)]
    return out

def city_filters():
    """Районы и улицы для фильтров: {район: [улицы]}."""
    f = {}
    for d in devices("city_camera"): f.setdefault(d["meta"]["district"], [])
    for d in devices("city_camera"):
        if d["meta"]["street"] not in f[d["meta"]["district"]]: f[d["meta"]["district"]].append(d["meta"]["street"])
    return f


# ---------------------------------------------------------------- телеметрия (ДЕМО-данные)
KINDS = {"cold": ("Холодная вода", "м³", 0.15, 120.0, 6.0), "hot": ("Горячая вода", "м³", 0.10, 85.0, 4.0),
         "electric": ("Электроэнергия", "кВт·ч", 7.5, 15400.0, 280.0), "heat": ("Отопление", "Гкал", 0.035, 12.5, 1.3)}   # название, ед., сутки, начальное показание, лимит в месяц
ICONS = {"cold": "💧", "hot": "♨️", "electric": "⚡", "heat": "🔥"}

def _fmt(v, kind):
    return f"{v:,.0f}".replace(",", " ") if kind == "electric" else f"{v:.2f}" if kind != "heat" else f"{v:.3f}"

def ensure_demo_readings(uid):
    """ДЕМО: при первом открытии раздела создаёт для жителя историю потребления за 62 дня (счётчики не подключены)."""
    con = db()
    if con.execute("SELECT 1 FROM telemetry_readings WHERE user_id=?", (uid,)).fetchone(): return
    today = datetime.now().date()
    for back in range(61, -1, -1):
        day = today - timedelta(days=back); rnd = random.Random(uid * 100003 + day.toordinal())
        weekend = 1.15 if day.weekday() >= 5 else 1.0
        for kind, (_, _, base, _, _) in KINDS.items():
            winter = 1.0 if kind != "heat" else (1.4 if day.month in (11, 12, 1, 2, 3) else 0.4)
            con.execute("INSERT INTO telemetry_readings(user_id,kind,day,value) VALUES(?,?,?,?)", (uid, kind, day.isoformat(), round(max(0.0, base * winter * weekend * rnd.gauss(1, 0.18)), 3)))
    con.commit()

def limits(uid):
    lim = {k: v[4] for k, v in KINDS.items()}
    for r in db().execute("SELECT kind, monthly FROM telemetry_limits WHERE user_id=?", (uid,)): lim[r["kind"]] = r["monthly"]
    return lim

def set_limit(uid, kind, value):
    if kind not in KINDS: return "Неизвестный ресурс"
    if not 0 < value <= 100000: return "Лимит должен быть больше нуля"
    con = db(); con.execute("INSERT INTO telemetry_limits(user_id,kind,monthly) VALUES(?,?,?) ON CONFLICT(user_id,kind) DO UPDATE SET monthly=excluded.monthly", (uid, kind, value)); con.commit(); return None

def series(uid, kind, days):
    today = datetime.now().date(); rows = {r["day"]: r["value"] for r in db().execute("SELECT day, value FROM telemetry_readings WHERE user_id=? AND kind=? AND day>=?", (uid, kind, (today - timedelta(days=days - 1)).isoformat()))}
    return [((today - timedelta(days=i)).isoformat(), rows.get((today - timedelta(days=i)).isoformat(), 0.0)) for i in range(days - 1, -1, -1)]

def month_total(uid, kind):
    first = datetime.now().date().replace(day=1).isoformat()
    return db().execute("SELECT COALESCE(SUM(value),0) FROM telemetry_readings WHERE user_id=? AND kind=? AND day>=?", (uid, kind, first)).fetchone()[0]

def current_reading(uid, kind):
    return KINDS[kind][3] + db().execute("SELECT COALESCE(SUM(value),0) FROM telemetry_readings WHERE user_id=? AND kind=?", (uid, kind)).fetchone()[0]

def check_alerts(uid):
    """Предупреждение при 90% месячного лимита и уведомление о превышении (по одному разу в месяц на ресурс)."""
    con = db(); lim = limits(uid); month = datetime.now().strftime("%Y-%m"); fired = []
    for kind, (name, unit, *_r) in KINDS.items():
        total = month_total(uid, kind); share = total / lim[kind]
        for level, hit, text in (("over", share > 1, f"Превышен месячный лимит: {name.lower()} — {_fmt(total, kind)} из {_fmt(lim[kind], kind)} {unit}"),
                                 ("warn", 0.9 <= share <= 1, f"Приближаетесь к лимиту: {name.lower()} — {share:.0%} месячного лимита ({_fmt(total, kind)} из {_fmt(lim[kind], kind)} {unit})")):
            if hit and not con.execute("SELECT 1 FROM telemetry_alerts WHERE user_id=? AND kind=? AND month=?", (uid, kind, f"{month}:{level}")).fetchone():
                con.execute("INSERT INTO telemetry_alerts(user_id,kind,month) VALUES(?,?,?)", (uid, kind, f"{month}:{level}"))
                notify(con, uid, text, "/smart/telemetry", "utilities"); fired.append(text)
    con.commit(); return fired

def simulate_spike(uid, kind):
    """ДЕМО: имитирует скачок потребления сегодня (например, протечка). Первое нажатие доводит месяц до 95% лимита (предупреждение),
    следующее — до 110% (превышение)."""
    if kind not in KINDS: return False
    con = db(); today = datetime.now().date().isoformat(); lim = limits(uid)[kind]; total = month_total(uid, kind)
    add = round(max(0.01, (0.95 if total < lim * 0.9 else 1.1) * lim - total), 3)
    con.execute("INSERT INTO telemetry_readings(user_id,kind,day,value) VALUES(?,?,?,?) ON CONFLICT(user_id,kind,day) DO UPDATE SET value=value+excluded.value", (uid, kind, today, add)); con.commit(); return True

def summary(uid):
    lim = limits(uid); out = []
    for kind, (name, unit, *_r) in KINDS.items():
        total = month_total(uid, kind); share = total / lim[kind]
        out.append(dict(kind=kind, name=name, unit=unit, icon=ICONS[kind], reading=_fmt(current_reading(uid, kind), kind), today=_fmt(series(uid, kind, 1)[0][1], kind),
                        month=_fmt(total, kind), limit=lim[kind], limit_txt=_fmt(lim[kind], kind), share=round(share * 100),
                        level="over" if share > 1 else "warn" if share >= 0.9 else "ok"))
    return out

def chart_svg(points, unit, daily_limit=None, color="#2f7a57"):
    """Столбчатая диаграмма потребления (SVG). points — [(YYYY-MM-DD, значение)]."""
    w, h, pad_l, pad_b, pad_t = 640, 240, 44, 34, 14
    mx = max([v for _, v in points] + ([daily_limit] if daily_limit else []) + [1e-9]) * 1.1; n = len(points); bw = (w - pad_l - 8) / n
    parts = [f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="График потребления" style="width:100%;height:auto">']
    for i in range(5):
        y = pad_t + (h - pad_t - pad_b) * i / 4; val = mx * (1 - i / 4)
        parts.append(f'<line x1="{pad_l}" x2="{w - 4}" y1="{y:.1f}" y2="{y:.1f}" stroke="currentColor" stroke-opacity=".12"/><text x="{pad_l - 6}" y="{y + 4:.1f}" font-size="10" text-anchor="end" fill="currentColor" fill-opacity=".6">{val:.2f}</text>')
    for i, (day, v) in enumerate(points):
        bh = (h - pad_t - pad_b) * v / mx; x = pad_l + i * bw + bw * 0.15; over = daily_limit and v > daily_limit
        parts.append(f'<rect x="{x:.1f}" y="{h - pad_b - bh:.1f}" width="{bw * 0.7:.1f}" height="{bh:.1f}" rx="2" fill="{"#e5523c" if over else color}"><title>{day[8:]}.{day[5:7]}: {v:.2f} {unit}</title></rect>')
        if n <= 10 or i % 5 == 0 or i == n - 1:
            parts.append(f'<text x="{x + bw * 0.35:.1f}" y="{h - 14}" font-size="10" text-anchor="middle" fill="currentColor" fill-opacity=".7">{day[8:]}.{day[5:7]}</text>')
    if daily_limit:
        y = h - pad_b - (h - pad_t - pad_b) * daily_limit / mx
        parts.append(f'<line x1="{pad_l}" x2="{w - 4}" y1="{y:.1f}" y2="{y:.1f}" stroke="#e5523c" stroke-dasharray="5 4"/><text x="{w - 6}" y="{y - 4:.1f}" font-size="10" text-anchor="end" fill="#e5523c">норма в сутки</text>')
    parts.append("</svg>"); return "".join(parts)
