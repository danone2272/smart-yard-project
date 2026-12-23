import hmac
import os
import secrets
import sys
from flask import Flask, request, session, redirect, url_for, abort, render_template, flash
import data
import extras
from data import (init_db, close_db, stats, get_user, unread_messages, unread_reports, unread_notifications, admin_uses_default,
                  maybe_check_overdue, proposed_news_count)
from routes import (overview, requests_page, houses, masters, analytics, admin, expert, auth, reviews, profile, chat, cabinet,
                    notifications, visits, news, smart, export_page)
from expert_system import store as expert_store

# Чтобы добавить страницу: создать routes/<имя>.py с переменной bp и
# вписать её сюда + в NAV.
BLUEPRINTS = [auth.bp, profile.bp, chat.bp, cabinet.bp, visits.bp, news.bp, smart.bp, reviews.bp, notifications.bp, overview.bp, requests_page.bp, houses.bp,
              masters.bp, analytics.bp, expert.bp, export_page.bp, admin.bp]
# страницы, доступные без входа (админка сама проверяет свой вход через login_required)
OPEN = {"static", "auth.login", "auth.register", "auth.forgot", "auth.master_login", "sw", "download", "download_windows", "auth.reset", "profile.theme"}
# пользователь с временным паролем может только сменить его (и выйти)
MUST_CHANGE_OK = {"profile.edit", "auth.logout", "profile.theme", "static"}
NAV = [  # (blueprint, подпись)
    ("overview", "Обзор двора"), ("news", "Новости"), ("smart", "Умный дом"), ("requests", "Заявки"), ("houses", "Дома"),
    ("masters", "Мастера"), ("analytics", "Аналитика"), ("expert", "Экспертная оценка"),
]


def load_secret_key():
    """Секретный ключ сессий: из SECRET_KEY или из файла .secret_key рядом с базой (создаётся случайным при первом запуске)."""
    env = os.environ.get("SECRET_KEY")
    if env: return env
    path = os.path.join(os.path.dirname(os.path.abspath(data.DB_PATH)), ".secret_key")
    try:
        with open(path, encoding="utf-8") as f:
            key = f.read().strip()
        if key: return key
    except OSError:
        pass
    key = secrets.token_hex(32)
    try:
        with open(path, "w", encoding="utf-8") as f: f.write(key)
    except OSError:
        pass   # нет прав на запись — ключ будет жить до закрытия программы
    return key


def create_app():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))  # _MEIPASS — при сборке в .exe
    app = Flask(__name__, template_folder=os.path.join(base, "templates"),
                static_folder=os.path.join(base, "static"))
    init_db()  # создаёт smart_yard.db и демо-данные при первом запуске
    app.secret_key = load_secret_key()
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", MAX_CONTENT_LENGTH=8 * 1024 * 1024,
                      CSRF_ENABLED=True)
    app.teardown_appcontext(close_db)
    with app.app_context():
        expert_store.init()  # таблицы экспертного модуля
    extras.init(app)
    for bp in BLUEPRINTS:
        app.register_blueprint(bp)
    app.jinja_env.filters["stars"] = lambda n: "★" * int(round(n or 0)) + "☆" * (5 - int(round(n or 0)))

    def csrf_token():
        if "csrf" not in session: session["csrf"] = secrets.token_urlsafe(24)
        return session["csrf"]

    @app.before_request
    def csrf_protect():
        """Защита от подделки запросов: каждый POST должен нести токен сессии (скрипт добавляет его во все формы)."""
        if request.method == "POST" and app.config.get("CSRF_ENABLED", True):
            sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token") or ""
            expected = session.get("csrf", "")
            if not sent or not expected or not hmac.compare_digest(sent.encode(), expected.encode()): abort(400)   # пустой токен никогда не допускается

    @app.route("/app/<name>")
    def app_tool(name):
        """В десктопном приложении эти ссылки перехватывает окно PySide6 (открывается отдельное окно). В браузере — подсказка."""
        if name not in ("ai", "db"): abort(404)
        return render_template("desktop_only.html", name="ИИ-помощник" if name == "ai" else "База данных")

    @app.before_request
    def require_login():
        """Без входа доступны только страницы регистрации/входа/восстановления."""
        if request.endpoint is None or request.endpoint in OPEN or request.blueprint == "admin":
            return
        uid = session.get("uid")
        if uid:
            u = get_user(uid)
            if not u or u["blocked"]:                      # пользователя удалили или заблокировали — выходим
                session.pop("uid", None)
                if u: flash("Ваш аккаунт заблокирован администратором.", "error")
            elif u["must_change"] and request.endpoint not in MUST_CHANGE_OK:
                flash("Для безопасности смените временный пароль на свой.", "error")
                return redirect(url_for("profile.edit"))
        if not (session.get("uid") or session.get("admin")):
            nxt = request.full_path.rstrip("?") if request.method == "GET" else None
            return redirect(url_for("auth.login", next=nxt))

    @app.context_processor
    def inject():
        try: maybe_check_overdue()   # уведомления о просроченных заявках (не чаще раза в 10 минут)
        except Exception: pass       # noqa: BLE001 — проверка срока не должна ронять страницу
        uid = session.get("uid")
        user = get_user(uid) if uid else None
        theme = user["theme"] if user else request.cookies.get("theme", "light")
        admin_on = bool(session.get("admin"))
        return dict(NAV=NAV, badge=stats()["total"], current_user=user, is_admin=admin_on, csrf_token=csrf_token(),
                    theme=theme if theme in ("light", "dark") else "light",
                    msg_unread=unread_messages(user), reports_unread=unread_reports() if admin_on else 0,
                    notif_unread=unread_notifications(user["id"] if user else None) if (user or admin_on) else 0,
                    admin_default_pw=admin_on and admin_uses_default(),
                    news_pending=proposed_news_count() if admin_on else 0)

    def error_page(code, title, text):
        return render_template("error.html", code=code, title=title, text=text), code

    @app.errorhandler(400)
    def e400(_): return error_page(400, "Запрос отклонён", "Сессия устарела или форма отправлена некорректно. Вернитесь назад и обновите страницу (F5).")

    @app.errorhandler(403)
    def e403(_): return error_page(403, "Доступ запрещён", "У вас нет прав для этой страницы.")

    @app.errorhandler(404)
    def e404(_): return error_page(404, "Страница не найдена", "Такой страницы нет. Проверьте адрес или вернитесь на главную.")

    @app.errorhandler(413)
    def e413(_): return error_page(413, "Файл слишком большой", "Максимальный размер загружаемого файла — 8 МБ.")

    @app.errorhandler(500)
    def e500(_): return error_page(500, "Что-то пошло не так", "На сервере произошла ошибка. Попробуйте ещё раз; если повторится — сообщите администратору.")
    return app

if __name__ == "__main__":
    create_app().run(debug=os.environ.get("FLASK_DEBUG") == "1")
