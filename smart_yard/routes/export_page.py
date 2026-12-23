"""Экспорт отчётов (только администратор): просмотр, выбор формата, сохранение и отправка на почту."""
import io

from flask import Blueprint, render_template, request, redirect, url_for, flash, send_file

import export
import mailer
from routes.admin import login_required
from routes.auth import EMAIL_RE

bp = Blueprint("export", __name__, url_prefix="/export")


def _choice(values):
    kind, fmt = values.get("kind", "requests"), values.get("fmt", "xlsx")
    return (kind if kind in export.KINDS else "requests"), (fmt if fmt in export.FORMATS else "xlsx")


@bp.route("/")
@login_required
def index():
    kind, fmt = _choice(request.args)
    title, head, rows, note = export.build_table(kind)
    return render_template("export.html", kind=kind, fmt=fmt, title=title, head=head, rows=rows, note=note,
                           KINDS=export.KINDS, FORMATS=export.FORMATS, smtp=mailer.configured())


@bp.route("/download")
@login_required
def download():
    name, content = export.make_file(*_choice(request.args))
    return send_file(io.BytesIO(content), as_attachment=True, download_name=name, mimetype="application/octet-stream")


@bp.route("/send", methods=["POST"])
@login_required
def send():
    kind, fmt = _choice(request.form)
    email = request.form.get("email", "").strip()
    if not EMAIL_RE.match(email):
        flash("Введите корректную почту получателя.", "error")
    elif not mailer.configured():
        flash("Письмо не отправлено: почтовый сервер не настроен (переменные SMTP_HOST, SMTP_USER, SMTP_PASS).", "error")
    else:
        try:
            name, content = export.make_file(kind, fmt)
            mailer.send_file(email, f"Умный двор: {export.KINDS[kind]}", "Отчёт во вложении.", name, content)
            flash(f"Отчёт отправлен на {email}.", "ok")
        except Exception:   # noqa: BLE001 — ошибки почты показываем пользователю
            flash("Не удалось отправить письмо. Проверьте настройки почты и интернет.", "error")
    return redirect(url_for("export.index", kind=kind, fmt=fmt))
