"""Регистрация, вход, выход, восстановление пароля пользователей."""
import re
import sqlite3
from functools import wraps
from flask import Blueprint, render_template, request, redirect, url_for, session, flash
import data
import mailer

bp = Blueprint("auth", __name__)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
LOGIN_RE = re.compile(r"^[A-Za-z0-9_.-]{3,30}$")


def safe_next(nxt, default):
    """Разрешаем только переходы внутри приложения."""
    return nxt if nxt and nxt.startswith("/") and not nxt.startswith("//") else default


def user_required(f):
    """Для действий, доступных только зарегистрированному пользователю (отзывы)."""
    @wraps(f)
    def wrap(*a, **k):
        if not session.get("uid"):
            flash("Чтобы оставить отзыв, войдите как пользователь.", "error")
            return redirect(url_for("auth.login", next=request.path if request.method == "GET" else None))
        if not data.is_resident(session["uid"]):
            flash("Отзывы оставляют жители; мастера отзывы не пишут.", "error")
            return redirect(url_for("overview.index"))
        return f(*a, **k)
    return wrap


def password_error(p):
    if len(p) < 8: return "Пароль должен быть не короче 8 символов"
    if not re.search(r"[A-Za-zА-Яа-яЁё]", p) or not re.search(r"\d", p): return "Пароль должен содержать буквы и цифры"
    return None


@bp.route("/register", methods=["GET", "POST"])
def register():
    if session.get("uid"): return redirect(url_for("overview.index"))
    f, errs = request.form, {}
    if request.method == "POST":
        name, email, login = f.get("full_name", "").strip(), f.get("email", "").strip().lower(), f.get("login", "").strip()
        pw, pw2 = f.get("password", ""), f.get("password2", "")
        if len(name) < 2: errs["full_name"] = "Укажите имя"
        if not EMAIL_RE.match(email): errs["email"] = "Введите корректную почту"
        elif data.email_taken(email): errs["email"] = "Эта почта уже зарегистрирована"
        if not LOGIN_RE.match(login): errs["login"] = "Логин: 3–30 символов, латиница, цифры, _ . -"
        elif data.login_taken(login): errs["login"] = "Этот логин уже занят"
        if password_error(pw): errs["password"] = password_error(pw)
        elif pw != pw2: errs["password2"] = "Пароли не совпадают"
        if not errs:
            try:
                uid = data.create_user(name, email, login, pw)
            except sqlite3.IntegrityError:  # гонка: кто-то успел занять почту/логин
                errs["email"] = "Почта или логин уже зарегистрированы"
            else:
                session["uid"] = uid
                flash("Регистрация прошла успешно. Добро пожаловать!", "ok")
                return redirect(url_for("overview.index"))
    return render_template("register.html", errs=errs, f=f)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if session.get("uid"):
        u = data.get_user(session["uid"])
        return redirect(url_for("cabinet.index") if u and u["role"] == "master" else url_for("overview.index"))
    err = None
    if request.method == "POST":
        ident, pw = request.form.get("ident", "").strip(), request.form.get("password", "")
        user = data.find_user_for_login(ident)
        if data.login_locked(ident):
            err = f"Слишком много неудачных попыток входа. Подождите {data.LOGIN_WINDOW_MIN} минут и попробуйте снова"
        elif not user:
            data.login_failed(ident)
            err = "Пользователь не найден. Проверьте логин или почту либо зарегистрируйтесь"
        elif not data.password_ok(user, pw):
            data.login_failed(ident)
            err = "Неверный пароль"
        elif user["blocked"]:
            err = "Аккаунт заблокирован администратором"
        else:
            data.login_clear(ident)
            session["uid"] = user["id"]
            home = url_for("cabinet.index") if user["role"] == "master" else url_for("overview.index")
            return redirect(safe_next(request.args.get("next"), home))
    return render_template("login.html", err=err, ident=request.form.get("ident", ""))


@bp.route("/master/login", methods=["GET", "POST"])
def master_login():
    """Отдельный вход для мастеров."""
    err, ident = None, request.form.get("ident", "").strip()
    if request.method == "POST":
        user = data.find_user_for_login(ident)
        if data.login_locked(ident):
            err = "Слишком много попыток. Подождите и попробуйте снова"
        elif not user or user["role"] != "master" or not data.password_ok(user, request.form.get("password", "")):
            data.login_failed(ident); err = "Неверный логин или пароль мастера"
        elif user["blocked"]:
            err = "Аккаунт заблокирован администратором"
        else:
            data.login_clear(ident); session.pop("admin", None); session["uid"] = user["id"]
            return redirect(url_for("cabinet.index"))
    return render_template("master_login.html", err=err, ident=ident)


@bp.route("/logout")
def logout():
    session.pop("uid", None)
    session.pop("admin", None)
    return redirect(url_for("auth.login"))


@bp.route("/forgot", methods=["GET", "POST"])
def forgot():
    err, email = None, request.form.get("email", "").strip().lower()
    if request.method == "POST":
        user = data.find_user_by_email(email) if EMAIL_RE.match(email) else None
        if not EMAIL_RE.match(email):
            err = "Введите корректную почту"
        elif not user:
            err = "Пользователь с такой почтой не зарегистрирован"
        else:
            code = data.create_reset_code(user["id"])
            if mailer.configured():
                try:
                    mailer.send_code(email, code, data.RESET_MINUTES)
                    flash(f"Код отправлен на {email}. Он действует {data.RESET_MINUTES} минут.", "ok")
                except Exception:
                    return render_template("forgot.html", err="Не удалось отправить письмо. Попробуйте позже", email=email)
            else:  # демо-режим: почтового сервера нет, код показываем на экране
                flash(f"Демо-режим (SMTP не настроен). Ваш код восстановления: {code}", "ok")
            return redirect(url_for("auth.reset", email=email))
    return render_template("forgot.html", err=err, email=email)


RESET_ERRORS = {
    "none": "Код не запрашивался. Запросите новый",
    "expired": "Срок действия кода истёк. Запросите новый",
    "locked": "Слишком много неверных попыток. Запросите новый код",
    "wrong": "Неверный код",
}


@bp.route("/reset", methods=["GET", "POST"])
def reset():
    f = request.form if request.method == "POST" else request.args
    email, err = f.get("email", "").strip().lower(), None
    if request.method == "POST":
        code, pw, pw2 = f.get("code", "").strip(), f.get("password", ""), f.get("password2", "")
        user = data.find_user_by_email(email)
        if not user:
            err = "Пользователь с такой почтой не зарегистрирован"
        elif not re.fullmatch(r"\d{6}", code):
            err = "Код — это 6 цифр"
        elif password_error(pw):
            err = password_error(pw)
        elif pw != pw2:
            err = "Пароли не совпадают"
        else:  # пароль проверен заранее, чтобы опечатка не сжигала попытки ввода кода
            status = data.use_reset_code(user["id"], code)
            if status == "ok":
                data.set_password(user["id"], pw)
                flash("Пароль изменён. Теперь войдите с новым паролем.", "ok")
                return redirect(url_for("auth.login"))
            err = RESET_ERRORS[status]
    return render_template("reset.html", err=err, email=email)
