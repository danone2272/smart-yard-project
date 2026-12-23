import io
import os
import sqlite3
import tempfile
from datetime import datetime
from functools import wraps
from flask import Blueprint, render_template, request, redirect, url_for, session, abort, flash, send_file
import data
from routes.auth import password_error
from data import (list_requests, get_request, create_request, update_request, set_status as db_set_status,
                  delete_request, master_names, list_reports, mark_reports_read, all_threads, list_messages, get_user, STATUS, PRIORITY)

bp = Blueprint("admin", __name__, url_prefix="/admin")
USER = os.getenv("ADMIN_USER", "admin")        # смените через переменные окружения
PASSWORD = os.getenv("ADMIN_PASS", "admin123")

def login_required(f):
    @wraps(f)
    def wrap(*a, **k):
        if not session.get("admin"):
            nxt = request.path if request.method == "GET" else None   # после входа возвращаем только на GET-страницу
            return redirect(url_for("admin.login", next=nxt))
        return f(*a, **k)
    return wrap

def parse():
    """Берёт поля из формы и проверяет их."""
    f = request.form
    master = f.get("master") or None
    if f.get("status") not in STATUS or f.get("prio") not in PRIORITY or not f.get("title", "").strip() \
            or (master and master not in master_names()):
        abort(400)
    return dict(title=f["title"].strip(), cat=f.get("cat", "").strip(), addr=f.get("addr", "").strip(), master=master,
                status=f["status"], prio=f["prio"], due=f.get("due", "").strip() or "—", text=f.get("text", "").strip())

def form_ctx(r):
    return dict(r=r, MASTERS=master_names(), STATUS=STATUS, PRIORITY=PRIORITY)

@bp.route("/login", methods=["GET", "POST"])
def login():
    err = None
    if request.method == "POST":
        if data.login_locked("admin:" + USER):
            return render_template("admin_login.html", err=f"Слишком много неудачных попыток. Подождите {data.LOGIN_WINDOW_MIN} минут")
        if request.form.get("user") == USER and data.admin_password_ok(request.form.get("password", "")):
            data.login_clear("admin:" + USER)
            session["admin"] = True
            data.audit("admin", "Вход администратора")
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("admin.index"))
        data.login_failed("admin:" + USER)
        data.audit("система", "Неудачная попытка входа администратора", f"логин «{request.form.get('user', '')[:30]}»")
        err = "Неверный логин или пароль"
    return render_template("admin_login.html", err=err)

@bp.route("/logout")
def logout():
    session.pop("admin", None)
    return redirect(url_for("overview.index"))

@bp.route("/")
@login_required
def index():
    items, _ = list_requests()
    return render_template("admin.html", items=items, STATUS=STATUS, PRIORITY=PRIORITY)

@bp.route("/new", methods=["GET", "POST"])
@login_required
def new():
    if request.method == "POST":
        f = parse(); rid = create_request(f)
        data.audit("admin", "Создана заявка", f"№{rid:04d} «{f['title']}»" + (f", мастер: {f['master']}" if f["master"] else ""))
        return redirect(url_for("admin.index"))
    return render_template("admin_form.html", **form_ctx(None))

@bp.route("/<int:rid>/edit", methods=["GET", "POST"])
@login_required
def edit(rid):
    r = get_request(rid) or abort(404)
    if request.method == "POST":
        f = parse(); old = r
        update_request(rid, f)
        changes = [f"{n}: {old[k] or '—'} → {f[k] or '—'}" for k, n in (("status", "статус"), ("master", "мастер"), ("prio", "приоритет"), ("cat", "категория")) if old[k] != f[k]]
        data.audit("admin", "Изменена заявка", f"№{rid:04d}" + (" · " + "; ".join(changes) if changes else ""))
        return redirect(url_for("admin.index"))
    return render_template("admin_form.html", **form_ctx(r))

@bp.route("/<int:rid>/status", methods=["POST"])
@login_required
def set_status(rid):
    st = request.form.get("status")
    if st not in STATUS or not get_request(rid): abort(400)
    db_set_status(rid, st)
    data.audit("admin", "Изменён статус заявки", f"№{rid:04d} → {STATUS[st]}")
    return redirect(url_for("requests.detail", rid=rid))

@bp.route("/<int:rid>/delete", methods=["POST"])
@login_required
def delete(rid):
    r = get_request(rid)
    delete_request(rid)
    data.audit("admin", "Удалена заявка", f"№{rid:04d}" + (f" «{r['title']}»" if r else ""))
    return redirect(url_for("admin.index"))


@bp.route("/reports")
@login_required
def reports():
    """Отчёты мастеров. Открытие страницы отмечает новые отчёты прочитанными (мастер видит «Прочитан администратором»)."""
    items = list_reports()
    mark_reports_read()
    return render_template("admin_reports.html", items=items)


@bp.route("/chats")
@login_required
def chats():
    """Все переписки жителей с мастерами (только просмотр)."""
    return render_template("admin_chats.html", items=all_threads())


@bp.route("/chats/<int:rid>/<int:uid>")
@login_required
def chat_view(rid, uid):
    r = get_request(rid) or abort(404)
    resident = get_user(uid)
    if not resident or resident["role"] != "resident": abort(404)
    return render_template("admin_chat.html", r=r, resident=resident, messages=list_messages(rid, uid))


@bp.route("/<int:rid>/assign", methods=["POST"])
@login_required
def assign(rid):
    """Назначение мастера одним кликом (из карточки рекомендации ИИ). Новая заявка переходит в «В работе»."""
    r = get_request(rid) or abort(404); name = request.form.get("master", "")
    if name not in master_names():
        flash("Такого мастера нет.", "error")
    elif r["status"] == "done":
        flash("Заявка уже выполнена.", "error")
    else:
        f = {k: r[k] for k in ("title", "cat", "addr", "prio", "due", "text")}
        f.update(master=name, status="work" if r["status"] == "new" else r["status"])
        update_request(rid, f)
        data.audit("admin", "Назначен мастер по рекомендации ИИ", f"заявка №{rid:04d} → {name}")
        flash(f"Мастер «{name}» назначен на заявку №{rid:04d}. Ему отправлено уведомление.", "ok")
    return redirect(url_for("requests.detail", rid=rid))


@bp.route("/visits")
@login_required
def visits():
    """График визитов мастеров: предстоящие, по дням."""
    master = request.args.get("master", "")
    items = data.upcoming_visits(master or None)
    days = {}
    for v in items: days.setdefault(v["day"], []).append(v)
    return render_template("admin_visits.html", days=days, masters=master_names(), master=master, total=len(items))


@bp.route("/password", methods=["GET", "POST"])
@login_required
def password():
    """Смена пароля администратора (с проверкой старого)."""
    err = None
    if request.method == "POST":
        old, new, new2 = request.form.get("old_password", ""), request.form.get("password", ""), request.form.get("password2", "")
        if not data.admin_password_ok(old): err = "Старый пароль введён неверно"
        elif password_error(new): err = password_error(new)
        elif new == old: err = "Новый пароль должен отличаться от старого"
        elif new != new2: err = "Пароли не совпадают"
        else:
            data.set_admin_password(new)
            data.audit("admin", "Изменён пароль администратора")
            flash("Пароль администратора изменён.", "ok")
            return redirect(url_for("admin.index"))
    return render_template("admin_password.html", err=err)


@bp.route("/users")
@login_required
def users():
    return render_template("admin_users.html", users=data.list_users(), cats=data.CATEGORIES)


@bp.route("/users/<int:uid>/block", methods=["POST"])
@login_required
def user_block(uid):
    flag = request.form.get("flag") == "1"
    data.set_blocked(uid, flag)
    u = data.get_user(uid)
    data.audit("admin", "Пользователь заблокирован" if flag else "Пользователь разблокирован", u["login"] if u else f"id {uid}")
    flash("Пользователь заблокирован." if flag else "Пользователь разблокирован.", "ok")
    return redirect(url_for("admin.users"))


@bp.route("/users/<int:uid>/reset", methods=["POST"])
@login_required
def user_reset(uid):
    u = data.get_user(uid) or abort(404)
    pw = data.admin_reset_password(uid)
    data.audit("admin", "Выдан временный пароль", u["login"])   # сам пароль в журнал не пишется
    flash(f"Временный пароль для «{u['login']}»: {pw} — передайте его пользователю (показывается один раз, при входе потребуется смена).", "ok")
    return redirect(url_for("admin.users"))


@bp.route("/users/master", methods=["POST"])
@login_required
def master_add():
    f = request.form; name, cat, spec, phone = (f.get(k, "").strip() for k in ("name", "cat", "specialty", "phone"))
    if len(name) < 3 or cat not in data.CATEGORIES or not spec or len(phone) < 5:
        flash("Заполните имя, специальность, категорию и телефон мастера.", "error")
    elif name in master_names():
        flash("Мастер с таким именем уже есть.", "error")
    else:
        login, pw = data.add_master(name, cat, spec, phone)
        data.audit("admin", "Добавлен мастер", f"{name} ({cat}), логин {login}")
        flash(f"Мастер «{name}» добавлен. Логин: {login}, временный пароль: {pw} (показывается один раз).", "ok")
    return redirect(url_for("admin.users"))


@bp.route("/backup")
@login_required
def backup():
    """Резервная копия базы данных (скачивается файлом)."""
    data.audit("admin", "Скачана резервная копия базы")
    fd, tmp = tempfile.mkstemp(suffix=".db"); os.close(fd)
    try:
        src = sqlite3.connect(data.DB_PATH); dst = sqlite3.connect(tmp)
        src.backup(dst); src.close(); dst.close()
        with open(tmp, "rb") as f: buf = io.BytesIO(f.read())
    finally:
        os.remove(tmp)
    return send_file(buf, as_attachment=True, download_name=f"smart_yard_backup_{datetime.now():%Y%m%d_%H%M}.db", mimetype="application/octet-stream")


@bp.route("/audit")
@login_required
def audit_log():
    """Журнал действий администратора (только просмотр)."""
    return render_template("admin_audit.html", items=data.list_audit())


# ---------- новости: создание и модерация (только администратор) ----------
@bp.route("/news", methods=["GET", "POST"])
@login_required
def news_admin():
    from routes.news import check_news
    f, errs = request.form, {}
    if request.method == "POST":
        title, body, errs = check_news(f)
        if not errs:
            nid = data.add_news_admin(title, body)
            data.audit("admin", "Опубликована новость", f"№{nid} «{title}»")
            flash("Новость опубликована в ленте.", "ok")
            return redirect(url_for("admin.news_admin"))
    return render_template("admin_news.html", proposed=data.list_news("proposed"), approved=data.list_news("approved"),
                           rejected=data.list_news("rejected", 20), f=f, errs=errs)


@bp.route("/news/<int:nid>/<action>", methods=["POST"])
@login_required
def news_action(nid, action):
    n = data.get_news(nid) or abort(404)
    if action in ("approve", "reject"):
        reason = request.form.get("reason", "").strip()[:300]
        if data.moderate_news(nid, action == "approve", reason):
            data.audit("admin", "Новость одобрена" if action == "approve" else "Новость отклонена", f"№{nid} «{n['title']}»" + (f", причина: {reason}" if reason else ""))
            flash("Новость опубликована." if action == "approve" else "Новость отклонена, автор уведомлён.", "ok")
        else:
            flash("Эта новость уже обработана.", "error")
    elif action == "delete":
        data.delete_news(nid); data.audit("admin", "Удалена новость", f"№{nid} «{n['title']}»"); flash("Новость удалена.", "ok")
    elif action == "edit":
        from routes.news import check_news
        title, body, errs = check_news(request.form)
        if errs: flash("; ".join(errs.values()), "error")
        else: data.update_news(nid, title, body); data.audit("admin", "Изменена новость", f"№{nid}"); flash("Новость обновлена.", "ok")
    else:
        abort(404)
    return redirect(url_for("admin.news_admin"))
