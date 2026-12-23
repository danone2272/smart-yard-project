"""Запись на визит: мастер предлагает время, житель подтверждает или отклоняет."""
from datetime import datetime, timedelta
from flask import Blueprint, request, redirect, url_for, session, flash, abort, Response
import data
from routes.cabinet import master_required

bp = Blueprint("visits", __name__, url_prefix="/visits")


@bp.route("/propose/<int:rid>", methods=["POST"])
@master_required
def propose(u, rid):
    r = data.get_request(rid) or abort(404)
    if r["master"] != u["master_name"]: abort(403)
    back = redirect(url_for("cabinet.index"))
    if not r.get("accepted_at") or r["status"] == "done":
        flash("Предложить визит можно по принятому вызову, пока заявка не выполнена.", "error"); return back
    try: starts = datetime.strptime(request.form.get("starts_at", ""), "%Y-%m-%dT%H:%M")
    except ValueError:
        flash("Укажите дату и время визита.", "error"); return back
    note = request.form.get("note", "").strip()
    if starts <= datetime.now() or starts > datetime.now() + timedelta(days=30):
        flash("Время визита должно быть в будущем и не позже чем через 30 дней.", "error")
    elif len(note) > 200:
        flash("Комментарий не длиннее 200 символов.", "error")
    else:
        data.propose_visit(rid, starts.isoformat(timespec="minutes"), note)
        flash(f"Время визита предложено жителю по заявке №{rid:04d}.", "ok")
    return back


@bp.route("/<int:vid>/respond/<int:rid>", methods=["POST"])
def respond(vid, rid):
    user = data.get_user(session.get("uid"))
    r = data.get_request(rid) or abort(404)
    if not user or user["role"] != "resident" or r.get("author_id") not in (None, user["id"]): abort(403)
    accept = request.form.get("action") == "accept"
    if data.respond_visit(vid, rid, accept):
        flash("Визит подтверждён. Мастер получил уведомление." if accept else "Визит отклонён. Мастер предложит другое время.", "ok")
    else:
        flash("Это предложение уже неактуально.", "error")
    return redirect(url_for("requests.detail", rid=rid))


def _ics_escape(t):
    return (t or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


@bp.route("/<int:vid>.ics")
def ics(vid):
    """Файл календаря (.ics) для подтверждённого визита: доступен автору заявки, назначенному мастеру и администратору."""
    v = data.get_visit(vid) or abort(404)
    user = data.get_user(session.get("uid"))
    allowed = session.get("admin") or (user and ((user["role"] == "master" and user["master_name"] == v["master"]) or
                                                 (user["role"] == "resident" and v["author_id"] in (None, user["id"]))))
    if not allowed: abort(403)
    if v["status"] != "confirmed":
        flash("В календарь можно добавить только подтверждённый визит.", "error")
        return redirect(url_for("requests.detail", rid=v["request_id"]))
    start = datetime.fromisoformat(v["starts_at"]); end = start + timedelta(hours=1)
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Smart Yard//RU", "CALSCALE:GREGORIAN", "BEGIN:VEVENT",
             f"UID:visit-{vid}@smartyard.local", f"DTSTAMP:{datetime.now():%Y%m%dT%H%M%S}", f"DTSTART:{start:%Y%m%dT%H%M%S}", f"DTEND:{end:%Y%m%dT%H%M%S}",
             f"SUMMARY:{_ics_escape('Визит мастера: ' + v['title'])}", f"LOCATION:{_ics_escape(v['addr'])}",
             f"DESCRIPTION:{_ics_escape('Мастер: ' + (v['master'] or '') + ('. ' + v['note'] if v['note'] else ''))}", "END:VEVENT", "END:VCALENDAR"]
    return Response("\r\n".join(lines) + "\r\n", mimetype="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=visit_{vid}.ics"})
