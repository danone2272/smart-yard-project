"""Лента новостей двора: читают все, создают администраторы, жители предлагают новости (публикация после модерации)."""
from flask import Blueprint, render_template, request, redirect, url_for, session, flash
import data

bp = Blueprint("news", __name__, url_prefix="/news")


def check_news(f):
    title, body = f.get("title", "").strip(), f.get("body", "").strip()
    errs = {}
    if not 5 <= len(title) <= 120: errs["title"] = "Заголовок — от 5 до 120 символов"
    if not 20 <= len(body) <= 2000: errs["body"] = "Текст — от 20 до 2000 символов"
    return title, body, errs


@bp.route("/")
def index():
    uid = session.get("uid"); user = data.get_user(uid) if uid else None
    return render_template("news.html", items=data.list_news("approved"), mine=data.my_news(uid) if user and user["role"] == "resident" else [],
                           can_propose=bool(user) and user["role"] == "resident", pending=data.proposed_news_count() if session.get("admin") else 0)


@bp.route("/propose", methods=["GET", "POST"])
def propose():
    user = data.get_user(session.get("uid"))
    if not user or user["role"] != "resident":
        flash("Предлагать новости могут жители. Администратор публикует новости сам.", "error")
        return redirect(url_for("admin.news_admin") if session.get("admin") else url_for("news.index"))
    f, errs = request.form, {}
    if request.method == "POST":
        title, body, errs = check_news(f)
        if not errs and data.pending_news_of(user["id"]) >= data.NEWS_MAX_PENDING:
            errs["limit"] = f"У вас уже {data.NEWS_MAX_PENDING} предложения на модерации. Дождитесь решения администратора."
        if not errs:
            data.propose_news(user["id"], title, body)
            flash("Спасибо! Новость отправлена на модерацию. Мы уведомим вас о решении.", "ok")
            return redirect(url_for("news.index"))
    return render_template("news_propose.html", f=f, errs=errs)
