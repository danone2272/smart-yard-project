"""Выбор дома, журнал всех действий в БД, установка на телефон (PWA), страница скачивания."""
import os
from datetime import timedelta
from flask import g, request, session, redirect, url_for, render_template, send_file, abort
import data

ROOT = os.path.dirname(os.path.abspath(__file__))


def houses():
    return [r[0] for r in data.db().execute("SELECT address FROM houses ORDER BY id")]


def current_house():
    if "house" in g: return g.house
    uid, h = session.get("uid"), session.get("house")
    if uid:
        r = data.db().execute("SELECT smart_house FROM users WHERE id=?", (uid,)).fetchone()
        h = r[0] if r else None
    all_ = houses()
    g.house = h if h in all_ else (all_[0] if all_ else None)
    return g.house


def init(app):
    with app.app_context():
        con = data.db()
        con.execute("PRAGMA journal_mode=WAL")
        for table, col in (("users", "smart_house"), ("smart_log", "house")):
            if col not in {r[1] for r in con.execute(f"PRAGMA table_info({table})")}:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
        con.execute("CREATE TABLE IF NOT EXISTS action_log(id INTEGER PRIMARY KEY, user_id INTEGER, house TEXT, action TEXT, result INTEGER, at TEXT)")
        con.execute("CREATE INDEX IF NOT EXISTS ix_smart_log ON smart_log(kind, house, id)")
        con.commit()
    app.permanent_session_lifetime = timedelta(days=365)
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 3600

    @app.before_request
    def keep_login():
        session.permanent = True

    @app.after_request
    def save_action(resp):
        """Каждое действие (POST) сразу записывается в БД. Содержимое форм (пароли) не сохраняется."""
        if request.method == "POST" and resp.status_code < 400:
            con = data.db()
            con.execute("INSERT INTO action_log(user_id,house,action,result,at) VALUES(?,?,?,?,?)",
                        (session.get("uid"), current_house(), request.path, resp.status_code, data._now()))
            con.commit()
        return resp

    @app.context_processor
    def house_ctx():
        return dict(houses_list=houses(), house=current_house())

    @app.route("/house", methods=["POST"])
    def set_house():
        h = request.form.get("house")
        if h in houses():
            session["house"] = h
            if session.get("uid"):
                data.db().execute("UPDATE users SET smart_house=? WHERE id=?", (h, session["uid"]))
                data.db().commit()
        back = request.form.get("back", "")
        return redirect(back if back.startswith("/smart") else url_for("smart.index"))

    @app.route("/sw.js")
    def sw():
        return app.send_static_file("sw.js")

    @app.route("/download")
    def download():
        return render_template("download.html", has_exe=os.path.exists(os.path.join(ROOT, "dist", "SmartYard.zip")))

    @app.route("/download/windows")
    def download_windows():
        path = os.path.join(ROOT, "dist", "SmartYard.zip")
        if not os.path.exists(path): abort(404)
        return send_file(path, as_attachment=True)
