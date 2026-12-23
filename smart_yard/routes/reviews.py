"""Отзывы: о мастере и о выполненной работе по заявке."""
import sqlite3
from flask import Blueprint, request, redirect, url_for, session, flash, abort
import data
from routes.auth import user_required, safe_next

bp = Blueprint("reviews", __name__, url_prefix="/reviews")


def read_form():
    """Возвращает (оценка, текст) или (None, текст) с flash-сообщением об ошибке."""
    rating = request.form.get("rating", type=int)
    text = request.form.get("text", "").strip()
    if rating not in (1, 2, 3, 4, 5):
        flash("Поставьте оценку от 1 до 5.", "error")
    elif len(text) < 3:
        flash("Напишите текст отзыва (не короче 3 символов).", "error")
    elif len(text) > 1000:
        flash("Отзыв слишком длинный (максимум 1000 символов).", "error")
    else:
        return rating, text
    return None, text


@bp.route("/master/<int:mid>", methods=["POST"])
@user_required
def for_master(mid):
    m = data.get_master_by_id(mid) or abort(404)
    back = redirect(url_for("masters.detail", mid=mid))
    rating, text = read_form()
    if rating is None: return back
    try:
        data.add_review(session["uid"], m["name"], rating, text)
        flash("Спасибо! Отзыв о мастере сохранён.", "ok")
    except sqlite3.IntegrityError:
        flash("Вы уже оставляли отзыв этому мастеру. Удалите прежний, чтобы написать новый.", "error")
    return back


@bp.route("/request/<int:rid>", methods=["POST"])
@user_required
def for_request(rid):
    r = data.get_request(rid) or abort(404)
    back = redirect(url_for("requests.detail", rid=rid))
    if r["status"] != "done" or not r["master"]:
        flash("Отзыв о работе можно оставить только по выполненной заявке с назначенным мастером.", "error")
        return back
    rating, text = read_form()
    if rating is None: return back
    try:
        data.add_review(session["uid"], r["master"], rating, text, request_id=rid)
        flash("Спасибо! Отзыв о проделанной работе сохранён.", "ok")
    except sqlite3.IntegrityError:
        flash("Вы уже оставляли отзыв по этой заявке.", "error")
    return back


@bp.route("/<int:review_id>/delete", methods=["POST"])
def delete(review_id):
    if not (session.get("uid") or session.get("admin")): abort(403)
    ok = data.delete_review(review_id, None if session.get("admin") else session["uid"])
    flash("Отзыв удалён." if ok else "Нельзя удалить чужой отзыв.", "ok" if ok else "error")
    return redirect(safe_next(request.form.get("back"), url_for("masters.index")))
