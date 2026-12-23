"""Кабинет мастера: принять вызов, чаты с жителями, отправка отчётов о проделанной работе."""
from functools import wraps
from flask import Blueprint, render_template, request, redirect, url_for, session, flash, abort
import data

bp = Blueprint("cabinet", __name__, url_prefix="/cabinet")


def master_required(f):
    @wraps(f)
    def wrap(*a, **k):
        u = data.get_user(session.get("uid"))
        if not u or u["role"] != "master":
            flash("Раздел доступен только мастерам.", "error")
            return redirect(url_for("overview.index"))
        return f(u, *a, **k)
    return wrap


@bp.route("/")
@master_required
def index(u):
    name = u["master_name"]
    items = data.master_requests(name)
    return render_template("cabinet.html", u=u, items=items, threads=data.master_threads(name),
                           reports=data.list_reports(master=name), STATUS=data.STATUS,
                           visits={i["id"]: data.list_visits(i["id"]) for i in items if i.get("accepted_at") and i["status"] != "done"},
                           upcoming=data.upcoming_visits(name, 6))


@bp.route("/accept/<int:rid>", methods=["POST"])
@master_required
def accept(u, rid):
    if data.accept_request(rid, u["master_name"]):
        flash(f"Вызов по заявке №{rid:04d} принят. Чат с жителем открыт.", "ok")
    else:
        flash("Этот вызов принять нельзя (он назначен не вам, уже принят или выполнен).", "error")
    return redirect(url_for("cabinet.index"))


@bp.route("/report/<int:rid>", methods=["GET", "POST"])
@master_required
def report(u, rid):
    r = data.get_request(rid) or abort(404)
    if r["master"] != u["master_name"]: abort(403)
    if not r.get("accepted_at"):
        flash("Сначала примите вызов, потом можно отправить отчёт.", "error")
        return redirect(url_for("cabinet.index"))
    f, errs = request.form, {}
    if request.method == "POST":
        what, materials, result = f.get("what", "").strip(), f.get("materials", "").strip(), f.get("result", "")
        try: hours = float(f.get("hours", "").replace(",", "."))
        except ValueError: hours = None
        if len(what) < 10: errs["what"] = "Опишите, что сделано (не короче 10 символов)"
        elif len(what) > 2000: errs["what"] = "Слишком длинное описание (максимум 2000 символов)"
        if hours is None or not 0.25 <= hours <= 24: errs["hours"] = "Укажите часы работы от 0,25 до 24"
        if len(materials) > 500: errs["materials"] = "Не больше 500 символов"
        if result not in data.REPORT_RESULTS: errs["result"] = "Выберите результат"
        if not errs:
            nid = data.add_report(rid, u["master_name"], u["id"], what, hours, materials, result)
            flash(f"✅ Отчёт №{nid} по заявке №{rid:04d} успешно отправлен и доставлен администратору.", "ok")
            return redirect(url_for("cabinet.index"))
    return render_template("report_form.html", r=r, f=f, errs=errs, RESULTS=data.REPORT_RESULTS)
