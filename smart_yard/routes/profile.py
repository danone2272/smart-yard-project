"""Профиль пользователя, редактирование, смена пароля, тема оформления."""
from functools import wraps
from flask import Blueprint, render_template, request, redirect, url_for, session, flash, make_response
import data
from routes.auth import EMAIL_RE, LOGIN_RE, password_error, safe_next

bp = Blueprint("profile", __name__)


def account_required(f):
    """Профиль есть у жителей и мастеров; администратор (без аккаунта) уходит в админ-панель."""
    @wraps(f)
    def wrap(*a, **k):
        if not session.get("uid"):
            return redirect(url_for("admin.index") if session.get("admin") else url_for("auth.login"))
        return f(*a, **k)
    return wrap


@bp.route("/profile")
@account_required
def index():
    u = data.get_user(session["uid"])
    threads = data.master_threads(u["master_name"]) if u["role"] == "master" else data.resident_threads(u["id"])
    mine = data.my_requests(u["id"]) if u["role"] == "resident" else []
    return render_template("profile.html", u=u, stats=data.profile_stats(u), threads=threads, mine=mine, STATUS=data.STATUS)


@bp.route("/profile/edit", methods=["GET", "POST"])
@account_required
def edit():
    uid = session["uid"]; u = data.get_user(uid); f = request.form
    perr, werr, form = {}, {}, dict(full_name=u["full_name"], email=u["email"], login=u["login"])
    if request.method == "POST" and f.get("action") == "profile":
        form = dict(full_name=f.get("full_name", "").strip(), email=f.get("email", "").strip().lower(), login=f.get("login", "").strip())
        if len(form["full_name"]) < 2: perr["full_name"] = "Укажите имя"
        if not EMAIL_RE.match(form["email"]): perr["email"] = "Введите корректную почту"
        elif data.email_taken(form["email"], uid): perr["email"] = "Эта почта уже используется другим пользователем"
        if not LOGIN_RE.match(form["login"]): perr["login"] = "Логин: 3–30 символов, латиница, цифры, _ . -"
        elif data.login_taken(form["login"], uid): perr["login"] = "Этот логин уже занят"
        if not perr:
            data.update_profile(uid, form["full_name"], form["email"], form["login"])
            flash("Профиль обновлён.", "ok")
            return redirect(url_for("profile.index"))
    if request.method == "POST" and f.get("action") == "prefs":
        data.set_email_notify(uid, f.get("email_notify") == "1")
        flash("Настройки уведомлений сохранены.", "ok")
        return redirect(url_for("profile.edit"))
    if request.method == "POST" and f.get("action") == "password":
        old, new, new2 = f.get("old_password", ""), f.get("password", ""), f.get("password2", "")
        row = data.get_user_full(uid)
        if not data.password_ok(row, old): werr["old_password"] = "Старый пароль введён неверно"
        elif password_error(new): werr["password"] = password_error(new)
        elif new == old: werr["password"] = "Новый пароль должен отличаться от старого"
        elif new != new2: werr["password2"] = "Пароли не совпадают"
        if not werr:
            data.set_password(uid, new)
            flash("Пароль изменён.", "ok")
            return redirect(url_for("profile.index"))
    return render_template("profile_edit.html", u=u, f=form, perr=perr, werr=werr)


@bp.route("/theme", methods=["POST"])
def theme():
    """Переключает светлую/тёмную тему: запоминается в cookie, а для вошедшего пользователя — в базе."""
    cur = request.cookies.get("theme", "light")
    uid = session.get("uid")
    if uid and data.get_user(uid): cur = data.get_user(uid)["theme"]
    new = "dark" if cur != "dark" else "light"
    if uid: data.set_theme(uid, new)
    resp = make_response(redirect(safe_next(request.form.get("next"), url_for("overview.index"))))
    resp.set_cookie("theme", new, max_age=365 * 24 * 3600, samesite="Lax")
    return resp
