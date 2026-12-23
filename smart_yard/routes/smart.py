"""Раздел «Умный дом»: домофон, видеонаблюдение, шлагбаум, лифты, телеметрия, городские камеры.
Оборудование не подключено: всё работает в ДЕМОНСТРАЦИОННОМ режиме (см. smart_home.py), и страницы честно об этом сообщают."""
from datetime import datetime, timedelta
from functools import wraps
from flask import Blueprint, render_template, request, redirect, url_for, session, flash, jsonify, abort
import data
import smart_data as sd
from extras import current_house

bp = Blueprint("smart", __name__, url_prefix="/smart")
SMART_KINDS = {"intercom", "door", "elevator", "equipment", "utilities"}


def current_user():
    return data.get_user(session.get("uid"))


def fetch():
    return request.headers.get("X-Requested-With") == "fetch"


def resident_only(f):
    """Личные функции (домофон квартиры, автомобили, счётчики) — только для жителей."""
    @wraps(f)
    def wrap(*a, **k):
        u = current_user()
        if not u or u["role"] != "resident":
            if request.method == "POST":
                if fetch(): return jsonify(ok=False, error="Доступно только жителям"), 403
                flash("Эта функция доступна только жителям.", "error"); return redirect(url_for("smart.index"))
            return render_template("smart_denied.html")
        return f(u, *a, **k)
    return wrap


def admin_only(f):
    @wraps(f)
    def wrap(*a, **k):
        if not session.get("admin"):
            if fetch(): return jsonify(ok=False, error="Только администратор"), 403
            flash("Управление состоянием устройств доступно администратору.", "error"); return redirect(url_for("smart.index"))
        return f(*a, **k)
    return wrap


@bp.app_context_processor
def smart_ctx():
    def report_link(cat, title, text):
        """Ссылка «Сообщить о неисправности»: форма заявки, заполненная заранее. Заявка попадёт в обычную систему обработки обращений."""
        if session.get("admin") and not session.get("uid"): return url_for("admin.new")
        return url_for("requests.new", cat=cat, title=title, text=text)
    u = current_user()
    return dict(smart_adapter=sd.adapter, report_link=report_link, can_report=bool(session.get("admin") and not session.get("uid")) or bool(u and u["role"] == "resident"))


def actor():
    """Кто управляет устройством: (id пользователя или None, подпись) либо None, если нельзя (мастер)."""
    u = current_user()
    if u and u["role"] == "resident": return u["id"], "житель"
    if session.get("admin") and not u: return None, "администратор"
    return False


# ---------------------------------------------------------------- главная раздела
@bp.route("/")
def index():
    u = current_user(); uid = u["id"] if u and u["role"] == "resident" else None
    st = sd.hub_stats(uid); over = 0
    if uid:
        sd.ensure_demo_readings(uid); over = sum(1 for s in sd.summary(uid) if s["level"] != "ok")
    cards = [
        ("📞", "Умный домофон", "Входящие вызовы с камеры, открытие двери, история вызовов и открытий, гостевые коды.", "smart.intercom", f"Вызовов: {st['calls']}" if uid else "Для жителей"),
        ("📹", "Видеонаблюдение", "Камеры двора, подъездов, парковки и детской площадки: Live, архив, шкала времени, избранное.", "smart.cameras", f"Онлайн {st['cams_online']} из {st['cams_total']}"),
        ("🚧", "Умный шлагбаум", "Открытие и закрытие, автомобили жителей, гостевые пропуски, история въездов и выездов.", "smart.barrier", "Сейчас: " + ("открыт" if st["barrier"] == "open" else "закрыт")),
        ("🛗", "Умный лифт", "Состояние лифтов по домам, вызов лифта, уведомления о неисправностях, обслуживание.", "smart.elevators",
         "Все лифты работают" if not st["lifts_bad"] else f"Недоступно: {st['lifts_bad']} из {st['lifts_total']}"),
        ("📊", "Телеметрия", "Вода, электричество и отопление: показания, графики за неделю и месяц, лимиты и предупреждения.", "smart.telemetry",
         ("Превышений нет" if not over else f"Внимание: {over}") if uid else "Для жителей"),
        ("🏙️", "Городские камеры", "Камеры города по районам и улицам: карточки с местоположением и просмотр потока.", "smart.city", f"{st['city_total']} камер"),
    ]
    quick = [("📞", "Домофон", "Домофон", "Неисправность домофона", "Опишите, что именно не работает: не открывается дверь, нет звука или изображения."),
             ("🛗", "Лифт", "Лифты", "Неисправность лифта", "Укажите дом, номер лифта и что случилось."),
             ("📹", "Камеры", "Видеонаблюдение", "Проблема с камерой видеонаблюдения", "Укажите, какая камера не работает или что с изображением."),
             ("🚧", "Шлагбаум", "Шлагбаум и парковка", "Неисправность шлагбаума", "Опишите, что с шлагбаумом: не открывается, не закрывается, не распознаёт номер."),
             ("💡", "Освещение", "Освещение", "Проблема с освещением", "Где именно не горит свет."),
             ("🔧", "Другое оборудование", "Благоустройство", "Неисправность оборудования", "Опишите, какое оборудование и что с ним.")]
    notes = [n for n in data.list_notifications(u["id"] if u else None, 60) if n["kind"] in SMART_KINDS][:6]
    return render_template("smart_hub.html", cards=cards, quick=quick, notes=notes)


# ---------------------------------------------------------------- домофон
def call_json(c):
    return None if not c else dict(id=c["id"], visitor=c["visitor"], status=c["status"], seconds_left=c.get("seconds_left"))


@bp.route("/intercom")
@resident_only
def intercom(u):
    return render_template("smart_intercom.html", call=sd.current_call(u["id"]), calls=sd.list_calls(u["id"]), doors=sd.list_log("door", u["id"], 10),
                           guests=sd.list_guests(u["id"], "door"), CALL_TIMEOUT=sd.CALL_TIMEOUT_SEC)


@bp.route("/intercom/state")
@resident_only
def intercom_state(u):
    return jsonify(call=call_json(sd.current_call(u["id"])))


@bp.route("/intercom/simulate", methods=["POST"])
@resident_only
def intercom_simulate(u):
    cid = sd.simulate_call(u["id"], request.form.get("visitor"))
    if fetch(): return jsonify(ok=bool(cid), call=call_json(sd.current_call(u["id"])))
    flash("Имитация: звонит домофон." if cid else "Вызов уже идёт.", "ok" if cid else "error")
    return redirect(url_for("smart.intercom"))


@bp.route("/intercom/call/<int:cid>/<action>", methods=["POST"])
@resident_only
def intercom_action(u, cid, action):
    if action == "open":
        ok = sd.open_door(u["id"], "во время вызова", cid)
        msg = "Дверь открыта." if ok else "Не удалось открыть дверь."
    elif action in ("answer", "decline", "end"):
        ok = sd.call_action(u["id"], cid, action); msg = "Готово." if ok else "Вызов уже неактуален."
    else:
        abort(404)
    if fetch(): return jsonify(ok=ok, message=msg, call=call_json(sd.current_call(u["id"])))
    flash(msg, "ok" if ok else "error"); return redirect(url_for("smart.intercom"))


@bp.route("/intercom/open", methods=["POST"])
@resident_only
def intercom_open(u):
    ok = sd.open_door(u["id"], "кнопка в приложении")
    if fetch(): return jsonify(ok=ok, message="Дверь подъезда открыта" if ok else "Не удалось открыть дверь")
    flash("Дверь подъезда открыта (демо)." if ok else "Не удалось открыть дверь.", "ok" if ok else "error"); return redirect(url_for("smart.intercom"))


@bp.route("/intercom/guest", methods=["POST"])
@resident_only
def intercom_guest(u):
    try: hours = int(request.form.get("hours", 0))
    except ValueError: hours = 0
    code, err = sd.create_guest_door(u["id"], request.form.get("name", ""), hours)
    flash(err if err else f"Гостевой код для «{request.form['name'].strip()}»: {code} — действует {hours} ч.", "error" if err else "ok")
    return redirect(url_for("smart.intercom"))


@bp.route("/intercom/guest/<int:pid>/revoke", methods=["POST"])
@resident_only
def intercom_guest_revoke(u, pid):
    flash("Гостевой код отозван." if sd.revoke_guest(u["id"], pid) else "Код не найден.", "ok"); return redirect(url_for("smart.intercom"))


@bp.route("/intercom/guest/check", methods=["POST"])
@resident_only
def intercom_guest_check(u):
    ok, name = sd.use_guest_code(request.form.get("code", ""))
    flash(f"Демо у домофона: код принят, гость «{name}» — дверь открыта." if ok else "Демо у домофона: код неверный или истёк — дверь не открыта.", "ok" if ok else "error")
    return redirect(url_for("smart.intercom"))


# ---------------------------------------------------------------- шлагбаум
@bp.route("/barrier")
def barrier():
    u = current_user(); res = u if u and u["role"] == "resident" else None
    return render_template("smart_barrier.html", b=sd.barrier(), cars=sd.list_cars(res["id"] if res else None) if (res or session.get("admin")) else [],
                           guests=sd.list_guests(res["id"], "barrier") if res else [], history=sd.barrier_history(res["id"] if res else None, 15),
                           resident=res, can_control=actor() is not False, MAX_CARS=sd.MAX_CARS)


@bp.route("/barrier/state")
def barrier_state():
    return jsonify(state=sd.barrier()["state"])


@bp.route("/barrier/set", methods=["POST"])
def barrier_set():
    a = actor()
    if a is False:
        if fetch(): return jsonify(ok=False, error="Нет доступа"), 403
        flash("Управлять шлагбаумом могут жители и администратор.", "error"); return redirect(url_for("smart.barrier"))
    state = "open" if request.form.get("state") == "open" else "closed"
    ok = sd.barrier_set(a[0], state, a[1])
    if fetch(): return jsonify(ok=ok, state=sd.barrier()["state"])
    flash("Шлагбаум открыт (демо)." if state == "open" else "Шлагбаум закрыт (демо).", "ok"); return redirect(url_for("smart.barrier"))


@bp.route("/barrier/cars", methods=["POST"])
@resident_only
def barrier_car_add(u):
    plate, err = sd.add_car(u["id"], request.form.get("plate", ""), request.form.get("model", ""))
    flash(err if err else f"Автомобиль {plate} добавлен в список разрешённых.", "error" if err else "ok"); return redirect(url_for("smart.barrier"))


@bp.route("/barrier/cars/<int:cid>/remove", methods=["POST"])
def barrier_car_remove(cid):
    u = current_user()
    if not (session.get("admin") or (u and u["role"] == "resident")): abort(403)
    ok = sd.remove_car(u["id"] if u else 0, cid, admin=bool(session.get("admin")))
    flash("Автомобиль удалён из списка." if ok else "Автомобиль не найден.", "ok" if ok else "error"); return redirect(url_for("smart.barrier"))


@bp.route("/barrier/guest", methods=["POST"])
@resident_only
def barrier_guest(u):
    try: hours = int(request.form.get("hours", 0))
    except ValueError: hours = 0
    plate, err = sd.create_guest_car(u["id"], request.form.get("name", ""), request.form.get("plate", ""), hours)
    flash(err if err else f"Гостевой пропуск для {plate} действует {hours} ч.", "error" if err else "ok"); return redirect(url_for("smart.barrier"))


@bp.route("/barrier/guest/<int:pid>/revoke", methods=["POST"])
@resident_only
def barrier_guest_revoke(u, pid):
    flash("Гостевой пропуск отозван." if sd.revoke_guest(u["id"], pid) else "Пропуск не найден.", "ok"); return redirect(url_for("smart.barrier"))


@bp.route("/barrier/simulate", methods=["POST"])
def barrier_simulate():
    if actor() is False: abort(403)
    result, who, plate = sd.simulate_pass(request.form.get("plate", ""), request.form.get("direction", "in"))
    msg = {"allowed": f"Автомобиль {plate} ({who}) распознан — шлагбаум открыт на {sd.BARRIER_AUTO_CLOSE_SEC} с.", "guest": f"Автомобиль {plate} — {who}: гостевой пропуск, шлагбаум открыт.",
           "denied": f"Автомобиль {plate} не в списке разрешённых — въезд запрещён.", "invalid": "Введите номер в формате 123ABC01."}[result]
    flash("Демо: " + msg, "ok" if result in ("allowed", "guest") else "error"); return redirect(url_for("smart.barrier"))


# ---------------------------------------------------------------- лифты
@bp.route("/elevators")
def elevators():
    return render_template("smart_elevators.html", houses={h: l for h, l in sd.elevators().items() if h == current_house()}, log=sd.list_log("elevator", None, 8), states=sd.STATES_LIFT)


@bp.route("/elevators/<int:did>/call", methods=["POST"])
@resident_only
def elevator_call(u, did):
    try: floor = int(request.form.get("floor", 1))
    except ValueError: floor = 0
    eta, err = sd.call_elevator(u["id"], did, floor)
    if fetch(): return jsonify(ok=eta is not None, eta=eta, error=err), (200 if eta is not None else 409)
    flash(err or f"Демо: лифт вызван, прибудет примерно через {eta} с.", "error" if err else "ok"); return redirect(url_for("smart.elevators"))


@bp.route("/elevators/<int:did>/state", methods=["POST"])
@admin_only
def elevator_state(did):
    ok = sd.set_elevator_state(did, request.form.get("state", ""))
    if ok: data.audit("admin", "Изменено состояние лифта (демо)", f"устройство {did} → {request.form.get('state')}")
    flash("Состояние лифта изменено, жители уведомлены." if ok else "Состояние не изменилось.", "ok" if ok else "error"); return redirect(url_for("smart.elevators"))


# ---------------------------------------------------------------- камеры
@bp.route("/cameras")
def cameras():
    u = current_user(); uid = u["id"] if u else None
    return render_template("smart_cameras.html", groups=[(z, c) for z, c in ((z, [x for x in cs if x['house'] in (None, current_house())]) for z, cs in sd.camera_groups(uid)) if c], favs=sd.favorite_cameras(uid) if uid else [])


@bp.route("/camera/<int:did>")
def camera(did):
    d = sd.device(did)
    if not d or d["kind"] not in ("camera", "city_camera"): abort(404)
    u = current_user(); today = datetime.now().date()
    return render_template("smart_camera.html", d=d, fav=sd.is_fav(u["id"] if u else None, did), can_fav=bool(u),
                           today=today.isoformat(), min_day=(today - timedelta(days=14)).isoformat(), city=d["kind"] == "city_camera")


@bp.route("/camera/<int:did>/fav", methods=["POST"])
def camera_fav(did):
    u = current_user()
    if not u: return jsonify(ok=False, error="Войдите как пользователь, чтобы добавлять в избранное"), 403
    fav = sd.toggle_fav(u["id"], did)
    if fav is None: abort(404)
    if fetch(): return jsonify(ok=True, fav=fav)
    return redirect(url_for("smart.camera", did=did))


@bp.route("/camera/<int:did>/state", methods=["POST"])
@admin_only
def camera_state(did):
    ok = sd.set_camera_state(did, request.form.get("state", ""))
    flash("Состояние камеры изменено (демо), администратору отправлено уведомление." if ok else "Состояние не изменилось.", "ok" if ok else "error")
    return redirect(url_for("smart.camera", did=did))


@bp.route("/city")
def city():
    district, street = request.args.get("district", ""), request.args.get("street", "")
    filters = sd.city_filters()
    if district not in filters: district = ""
    if district and street not in filters[district]: street = ""
    u = current_user(); favs = {d["id"] for d in sd.favorite_cameras(u["id"])} if u else set()
    return render_template("smart_city.html", cams=sd.city_cameras(district or None, street or None), filters=filters, district=district, street=street, favs=favs)


# ---------------------------------------------------------------- телеметрия
@bp.route("/telemetry")
@resident_only
def telemetry(u):
    uid = u["id"]; sd.ensure_demo_readings(uid); sd.check_alerts(uid)
    kind = request.args.get("kind", "cold"); kind = kind if kind in sd.KINDS else "cold"
    period = "month" if request.args.get("period") == "month" else "week"; days = 30 if period == "month" else 7
    pts = sd.series(uid, kind, days); name, unit = sd.KINDS[kind][0], sd.KINDS[kind][1]
    daily = sd.limits(uid)[kind] / 30
    return render_template("smart_telemetry.html", summary=sd.summary(uid), kind=kind, period=period, name=name, unit=unit,
                           chart=sd.chart_svg(pts, unit, daily), table=list(reversed(sd.series(uid, kind, 14))), limit=sd.limits(uid)[kind],
                           total=round(sum(v for _, v in pts), 3), avg=round(sum(v for _, v in pts) / days, 3))


@bp.route("/telemetry/limit", methods=["POST"])
@resident_only
def telemetry_limit(u):
    try: value = float(request.form.get("monthly", "").replace(",", "."))
    except ValueError: value = 0
    err = sd.set_limit(u["id"], request.form.get("kind", ""), value)
    if not err: sd.check_alerts(u["id"])
    flash(err or "Лимит сохранён.", "error" if err else "ok"); return redirect(url_for("smart.telemetry", kind=request.form.get("kind", "cold")))


@bp.route("/telemetry/spike", methods=["POST"])
@resident_only
def telemetry_spike(u):
    kind = request.form.get("kind", "cold"); sd.ensure_demo_readings(u["id"])
    if sd.simulate_spike(u["id"], kind):
        fired = sd.check_alerts(u["id"]); flash("Демо: имитирован скачок потребления. " + (fired[0] if fired else "Пока в пределах нормы."), "ok" if not fired else "error")
    return redirect(url_for("smart.telemetry", kind=kind))
