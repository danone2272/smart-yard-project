"""Безопасность, управление пользователями, уведомления, страницы ошибок.  python -m unittest tests.test_security -v"""
import os
import re
import tempfile
import unittest

import app as appmod
import data
from app import create_app

PW = "Passw0rd1"


class Base(unittest.TestCase):
    csrf = False

    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db"); os.close(fd)
        data.DB_PATH = self.path
        self.app = create_app(); self.app.config["TESTING"] = True; self.app.config["CSRF_ENABLED"] = self.csrf
        with data._connect() as con:
            self.mlogin = con.execute("SELECT login FROM users WHERE role='master' ORDER BY id LIMIT 1").fetchone()[0]
            self.addr = con.execute("SELECT address FROM houses LIMIT 1").fetchone()[0]

    def tearDown(self):
        for p in (self.path, os.path.join(os.path.dirname(self.path), ".secret_key")):
            try: os.remove(p)
            except OSError: pass

    def txt(self, r): return r.get_data(as_text=True)

    def resident(self, name="Анна Иванова", email="anna@mail.ru", login="anna"):
        c = self.app.test_client(); c.post("/register", data=dict(full_name=name, email=email, login=login, password=PW, password2=PW)); return c

    def admin(self):
        c = self.app.test_client(); c.post("/admin/login", data=dict(user="admin", password="admin123")); return c

    def uid(self, login):
        with data._connect() as con: return con.execute("SELECT id FROM users WHERE login=?", (login,)).fetchone()[0]


class CsrfAndSecretTests(Base):
    csrf = True

    def token(self, c, url="/login"):
        return re.search(r'name="csrf-token" content="([^"]+)"', self.txt(c.get(url))).group(1)

    def test_post_without_token_is_rejected(self):
        c = self.app.test_client()
        r = c.post("/login", data=dict(ident="x", password="y")); self.assertEqual(r.status_code, 400); self.assertIn("Запрос отклонён", self.txt(r))
        c.get("/login")
        self.assertEqual(c.post("/login", data=dict(ident="x", password="y", csrf_token="поддельный")).status_code, 400)

    def test_post_with_token_works_and_token_is_per_session(self):
        c = self.app.test_client(); t = self.token(c)
        self.assertIn("Пользователь не найден", self.txt(c.post("/login", data=dict(ident="x", password="y", csrf_token=t))))
        other = self.app.test_client(); self.assertEqual(other.post("/login", data=dict(ident="x", password="y", csrf_token=t)).status_code, 400)
        self.assertIn("csrf.js", self.txt(c.get("/login")))
        self.assertEqual(c.post("/register", data=dict(full_name="Анна", email="a@a.ru", login="anna", password=PW, password2=PW, csrf_token=t)).status_code, 302)
        r = c.post("/chat/1/send", data=dict(text="x"), headers={"X-CSRF-Token": t, "X-Requested-With": "fetch"}); self.assertNotEqual(r.status_code, 400)

    def test_secret_key_is_random_and_persistent(self):
        k1 = appmod.load_secret_key(); k2 = appmod.load_secret_key()
        self.assertEqual(k1, k2); self.assertEqual(len(k1), 64); self.assertNotEqual(k1, "change-me-in-production")
        self.assertTrue(os.path.exists(os.path.join(os.path.dirname(self.path), ".secret_key")))
        os.environ["SECRET_KEY"] = "from-env"
        try: self.assertEqual(appmod.load_secret_key(), "from-env")
        finally: del os.environ["SECRET_KEY"]


class LoginProtectionTests(Base):
    def test_login_throttling(self):
        self.resident(); c = self.app.test_client()
        for _ in range(5): self.assertIn("Неверный пароль", self.txt(c.post("/login", data=dict(ident="anna", password="bad12345"))))
        self.assertIn("Слишком много", self.txt(c.post("/login", data=dict(ident="anna", password=PW))))     # даже верный пароль не пускает
        self.assertEqual(self.app.test_client().post("/login", data=dict(ident="boris", password="x")).status_code, 200)   # другой логин не затронут
        with data._connect() as con: con.execute("DELETE FROM login_attempts")
        self.assertEqual(c.post("/login", data=dict(ident="anna", password=PW)).status_code, 302)

    def test_admin_login_throttling_and_password_change(self):
        c = self.app.test_client()
        for _ in range(5): c.post("/admin/login", data=dict(user="admin", password="wrong"))
        self.assertIn("Слишком много", self.txt(c.post("/admin/login", data=dict(user="admin", password="admin123"))))
        with data._connect() as con: con.execute("DELETE FROM login_attempts")
        a = self.admin(); self.assertIn("Пароль администратора не менялся", self.txt(a.get("/")))
        def change(**kw): return self.txt(a.post("/admin/password", data=dict(dict(old_password="admin123", password="NewAdmin12", password2="NewAdmin12"), **kw), follow_redirects=True))
        self.assertIn("введён неверно", change(old_password="nope")); self.assertIn("не короче 8", change(password="a1", password2="a1"))
        self.assertIn("не совпадают", change(password2="Other1234")); self.assertIn("должен отличаться", change(password="admin123", password2="admin123"))
        self.assertIn("Пароль администратора изменён", change())
        self.assertNotIn("Пароль администратора не менялся", self.txt(a.get("/")))
        b = self.app.test_client()
        b.post("/admin/login", data=dict(user="admin", password="admin123")); self.assertEqual(b.get("/admin/").status_code, 302)       # старый не работает
        b.post("/admin/login", data=dict(user="admin", password="NewAdmin12")); self.assertEqual(b.get("/admin/").status_code, 200)

    def test_temporary_password_must_be_changed(self):
        m = self.app.test_client(); m.post("/login", data=dict(ident=self.mlogin, password="Master123"))
        r = m.get("/cabinet/"); self.assertIn("/profile/edit", r.headers["Location"])
        self.assertIn("смените временный пароль", self.txt(m.get("/cabinet/", follow_redirects=True)))
        self.assertEqual(m.get("/requests/").status_code, 302); self.assertEqual(m.get("/profile/edit").status_code, 200)
        r = m.post("/profile/edit", data=dict(action="password", old_password="Master123", password="MyOwnPass1", password2="MyOwnPass1"))
        self.assertEqual(r.status_code, 302); self.assertEqual(m.get("/cabinet/").status_code, 200)

    def test_blocked_user(self):
        c = self.resident(); adm = self.admin(); uid = self.uid("anna")
        self.assertEqual(c.get("/profile").status_code, 200)
        adm.post(f"/admin/users/{uid}/block", data=dict(flag=1))
        self.assertEqual(c.get("/profile").status_code, 302)                                                   # сессия сброшена
        self.assertIn("заблокирован", self.txt(self.app.test_client().post("/login", data=dict(ident="anna", password=PW))))
        adm.post(f"/admin/users/{uid}/block", data=dict(flag=0))
        self.assertEqual(self.app.test_client().post("/login", data=dict(ident="anna", password=PW)).status_code, 302)


class UserManagementTests(Base):
    def test_access_control(self):
        res = self.resident()
        for url in ("/admin/users", "/admin/backup", "/admin/password"):
            self.assertIn("/admin/login", res.get(url).headers["Location"]); self.assertIn("/admin/login", self.app.test_client().get(url).headers["Location"])
        self.assertEqual(res.post("/admin/users/1/reset").status_code, 302)

    def test_reset_password_and_add_master(self):
        res = self.resident(); adm = self.admin(); uid = self.uid("anna")
        t = self.txt(adm.post(f"/admin/users/{uid}/reset", follow_redirects=True)); pw = re.search(r"Временный пароль для «anna»: (\S+)", t).group(1)
        self.assertEqual(len(pw), 10); c = self.app.test_client()
        self.assertEqual(c.post("/login", data=dict(ident="anna", password=PW)).headers.get("Location"), None)       # старый пароль не подходит
        self.assertEqual(c.post("/login", data=dict(ident="anna", password=pw)).status_code, 302)
        self.assertIn("/profile/edit", c.get("/requests/").headers["Location"])
        f = dict(name="Нурлан Сериков", specialty="Кровельщик", cat="Кровля", phone="+7 700 111 22 33")
        t = self.txt(adm.post("/admin/users/master", data=f, follow_redirects=True)); self.assertIn("Мастер «Нурлан Сериков» добавлен", t)
        login, mpw = re.search(r"Логин: (\S+), временный пароль: (\S+) ", t).groups()
        m = self.app.test_client(); self.assertEqual(m.post("/login", data=dict(ident=login, password=mpw)).status_code, 302)
        self.assertIn("Нурлан Сериков", self.txt(adm.get("/masters/")))
        self.assertIn("уже есть", self.txt(adm.post("/admin/users/master", data=f, follow_redirects=True)))
        self.assertIn("Заполните", self.txt(adm.post("/admin/users/master", data=dict(f, cat="Космос", name="Другой Мастер"), follow_redirects=True)))
        self.assertIn("Нурлан Сериков", self.txt(adm.get("/admin/users")))

    def test_backup_download(self):
        r = self.admin().get("/admin/backup")
        self.assertEqual(r.status_code, 200); self.assertTrue(r.data.startswith(b"SQLite format 3")); self.assertIn("attachment", r.headers["Content-Disposition"])


class NotificationTests(Base):
    def form(self): return dict(title="Мигает лампа на лестнице", addr=self.addr, text="Лампа на третьем этаже мигает и гудит уже неделю", cat="Освещение", prio="mid")

    def test_notification_flow(self):
        res, adm = self.resident(), self.admin(); ruid = self.uid("anna")
        res.post("/requests/new", data=self.form())
        with data._connect() as con: rid = con.execute("SELECT MAX(id) FROM requests").fetchone()[0]
        t = self.txt(adm.get("/")); self.assertIn("🔔", t); self.assertIn('class="badge2"', t.split("🔔")[1][:80])        # у админа новое уведомление
        self.assertIn("Новая заявка", self.txt(adm.get("/notifications/")))
        self.assertNotIn('class="badge2"', self.txt(adm.get("/")).split("🔔")[1][:80])                                  # открыл — прочитано
        mname = data._connect().execute("SELECT name FROM masters LIMIT 1").fetchone()[0]
        adm.post(f"/admin/{rid}/edit", data=dict(title="Мигает лампа на лестнице", cat="Освещение", addr=self.addr, master=mname, status="work", prio="mid", due="—", text="x"))
        t = self.txt(res.get("/notifications/")); self.assertIn("Статус заявки", t); self.assertIn("В работе", t); self.assertIn("Новое", t)
        self.assertNotIn("Новое", self.txt(res.get("/notifications/")))
        mlogin = data._connect().execute("SELECT login FROM users WHERE master_name=?", (mname,)).fetchone()[0]
        with data._connect() as con: con.execute("UPDATE users SET must_change=0")
        m = self.app.test_client(); m.post("/login", data=dict(ident=mlogin, password="Master123"))
        self.assertIn("Вам назначена заявка", self.txt(m.get("/notifications/")))
        m.post(f"/cabinet/accept/{rid}"); self.assertIn("принял вызов", self.txt(res.get("/notifications/")))
        m.post(f"/cabinet/report/{rid}", data=dict(what="Заменил лампу и проверил освещение", hours="1", materials="", result="done"))
        self.assertIn("отправил отчёт", self.txt(res.get("/notifications/"))); self.assertIn("отправил отчёт", self.txt(adm.get("/notifications/")))
        self.assertIn("изменён: Выполнена", self.txt(res.get("/notifications/")))
        res.post("/notifications/clear"); self.assertIn("Уведомлений пока нет", self.txt(res.get("/notifications/")))
        self.assertIn("отправил отчёт", self.txt(adm.get("/notifications/")))                                          # у админа свои

    def test_notifications_require_login(self):
        self.assertIn("/login", self.app.test_client().get("/notifications/").headers["Location"])


class ErrorPageTests(Base):
    def test_error_pages(self):
        c = self.resident(); r = c.get("/no/such/page")
        self.assertEqual(r.status_code, 404); self.assertIn("Страница не найдена", self.txt(r)); self.assertIn("На главную", self.txt(r))
        self.assertEqual(c.get("/chat/99999").status_code, 404)


if __name__ == "__main__":
    unittest.main()
