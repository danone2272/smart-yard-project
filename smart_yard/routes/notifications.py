"""Уведомления: колокольчик в шапке и страница со списком (для жителей, мастеров и администратора)."""
from flask import Blueprint, render_template, redirect, request, url_for, session
import data

bp = Blueprint("notifications", __name__, url_prefix="/notifications")


def owner():
    """id пользователя; None — уведомления администратора."""
    return session.get("uid") if session.get("uid") else None


@bp.route("/")
def index():
    uid = owner()
    kind = request.args.get("kind") or None
    items = data.list_notifications(uid, kind=kind)
    kinds = data.notification_kinds(uid)
    data.mark_notifications_read(uid)       # открытие страницы = прочитано (непрочитанные подсвечены в этом показе)
    return render_template("notifications.html", items=items, kinds=kinds, kind=kind, total=sum(k[3] for k in kinds))


@bp.route("/clear", methods=["POST"])
def clear():
    data.clear_notifications(owner())
    return redirect(url_for("notifications.index"))
