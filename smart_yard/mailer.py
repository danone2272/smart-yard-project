"""Отправка кода восстановления. Если SMTP не настроен — работает демо-режим (код показывается на странице)."""
import os
import smtplib
import ssl
from email.message import EmailMessage


def configured():
    return bool(os.getenv("SMTP_HOST"))


def send_text(to, subject, body):
    """Отправляет простое письмо (уведомления). SMTP настраивается переменными SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS, SMTP_FROM."""
    user = os.getenv("SMTP_USER")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = os.getenv("SMTP_FROM") or user
    msg["To"] = to
    msg.set_content(body)
    with smtplib.SMTP(os.getenv("SMTP_HOST"), int(os.getenv("SMTP_PORT", "587")), timeout=10) as s:
        s.starttls(context=ssl.create_default_context())
        if user:
            s.login(user, os.getenv("SMTP_PASS", ""))
        s.send_message(msg)


def send_file(to, subject, body, filename, content):
    """Письмо с вложением (отчёт)."""
    user = os.getenv("SMTP_USER")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = os.getenv("SMTP_FROM") or user
    msg["To"] = to
    msg.set_content(body)
    msg.add_attachment(content, maintype="application", subtype="octet-stream", filename=filename)
    with smtplib.SMTP(os.getenv("SMTP_HOST"), int(os.getenv("SMTP_PORT", "587")), timeout=10) as s:
        s.starttls(context=ssl.create_default_context())
        if user:
            s.login(user, os.getenv("SMTP_PASS", ""))
        s.send_message(msg)


def send_code(to, code, minutes=15):
    """Шлёт письмо с кодом. Настройка через переменные: SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS, SMTP_FROM."""
    user = os.getenv("SMTP_USER")
    msg = EmailMessage()
    msg["Subject"] = "Код восстановления пароля — Умный двор"
    msg["From"] = os.getenv("SMTP_FROM") or user
    msg["To"] = to
    msg.set_content(f"Ваш код восстановления пароля: {code}\nКод действует {minutes} минут.\n"
                    "Если вы не запрашивали сброс — просто проигнорируйте это письмо.")
    with smtplib.SMTP(os.getenv("SMTP_HOST"), int(os.getenv("SMTP_PORT", "587")), timeout=10) as s:
        s.starttls(context=ssl.create_default_context())
        if user:
            s.login(user, os.getenv("SMTP_PASS", ""))
        s.send_message(msg)
