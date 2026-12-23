"""Профиль, пароль, тема, кабинет мастера, чат, отчёты.  python -m unittest tests.test_profile_chat -v"""
import os
import tempfile
import unittest

import data
from app import create_app

PW = "Passw0rd1"
MASTER = "Алексей Иванов"


class Base(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db"); os.close(fd)
        data.DB_PATH = self.path
        self.app = create_app(); self.app.config["TESTING"] = True; self.app.config["CSRF_ENABLED"] = False
        with data._connect() as con:
            self.rid = con.execute("SELECT id FROM requests WHERE status='new' ORDER BY id LIMIT 1").fetchone()[0]
            self.login = con.execute("SELECT login FROM users WHERE master_name=?", (MASTER,)).fetchone()[0]
            self.other_login = con.execute("SELECT login FROM users WHERE master_name!=? AND role='master' LIMIT 1", (MASTER,)).fetchone()[0]

    def tearDown(self):
        try: os.remove(self.path)
        except OSError: pass

    def txt(self, r): return r.get_data(as_text=True)

    def resident(self, name="Анна Иванова", email="anna@mail.ru", login="anna"):
        c = self.app.test_client()
        c.post("/register", data=dict(full_name=name, email=email, login=login, password=PW, password2=PW))
        return c

    def master(self, login=None):
        with data._connect() as con: con.execute("UPDATE users SET must_change=0")   # в тестах временный пароль уже сменён
        c = self.app.test_client()
        c.post("/login", data=dict(ident=login or self.login, password="Master123"))
        return c

    def assign(self, accepted=False):
        with data._connect() as con:
            con.execute("UPDATE requests SET master=?, accepted_at=? WHERE id=?", (MASTER, "2026-11-20T10:00:00" if accepted else None, self.rid))

    def uid(self, login):
        with data._connect() as con: return con.execute("SELECT id FROM users WHERE login=?", (login,)).fetchone()[0]


class ProfileTests(Base):
    def test_profile_requires_login_and_shows_data(self):
        self.assertIn("/login", self.app.test_client().get("/profile").headers["Location"])
        c = self.resident(); t = self.txt(c.get("/profile"))
        self.assertIn("Анна Иванова", t); self.assertIn("anna@mail.ru", t); self.assertIn("Житель", t)

    def test_edit_profile(self):
        c = self.resident()
        r = c.post("/profile/edit", data=dict(action="profile", full_name="Анна Петрова", email="NEW@mail.ru", login="anna_p"), follow_redirects=True)
        self.assertIn("Профиль обновлён", self.txt(r)); self.assertIn("Анна Петрова", self.txt(r)); self.assertIn("new@mail.ru", self.txt(r))
        c2 = self.app.test_client()                                          # входит уже под новым логином
        self.assertEqual(c2.post("/login", data=dict(ident="anna_p", password=PW)).status_code, 302)

    def test_edit_profile_validation_and_uniqueness(self):
        self.resident(); c = self.resident("Борис", "boris@mail.ru", "boris")
        def edit(**kw): return self.txt(c.post("/profile/edit", data=dict(dict(action="profile", full_name="Борис", email="boris@mail.ru", login="boris"), **kw)))
        self.assertIn("уже используется", edit(email="anna@mail.ru")); self.assertIn("уже занят", edit(login="Anna"))
        self.assertIn("корректную почту", edit(email="плохая")); self.assertIn("Укажите имя", edit(full_name=" "))
        self.assertNotIn("уже используется", edit())                         # свои же данные — не конфликт

    def test_change_password_checks_old_password(self):
        c = self.resident()
        def pw(**kw): return self.txt(c.post("/profile/edit", data=dict(dict(action="password", old_password=PW, password="NewPass12", password2="NewPass12"), **kw), follow_redirects=True))
        self.assertIn("Старый пароль введён неверно", pw(old_password="wrong123"))
        self.assertIn("не короче 8", pw(password="a1", password2="a1")); self.assertIn("буквы и цифры", pw(password="onlyletters", password2="onlyletters"))
        self.assertIn("должен отличаться", pw(password=PW, password2=PW)); self.assertIn("не совпадают", pw(password2="Other1234"))
        self.assertIn("Пароль изменён", pw())
        o = self.app.test_client()
        self.assertIn("Неверный пароль", self.txt(o.post("/login", data=dict(ident="anna", password=PW))))
        self.assertEqual(o.post("/login", data=dict(ident="anna", password="NewPass12")).status_code, 302)

    def test_theme_toggle_persists(self):
        c = self.app.test_client(); self.assertIn('data-theme="light"', self.txt(c.get("/login")))
        r = c.post("/theme", data=dict(next="/login")); self.assertIn("theme=dark", r.headers["Set-Cookie"])
        self.assertIn('data-theme="dark"', self.txt(c.get("/login")))
        u = self.resident(); u.post("/theme", data=dict(next="/profile"))
        self.assertIn('data-theme="dark"', self.txt(u.get("/profile")))
        again = self.app.test_client(); again.post("/login", data=dict(ident="anna", password=PW))   # новая сессия без cookie
        self.assertIn('data-theme="dark"', self.txt(again.get("/profile")))                         # тема хранится в базе
        u.post("/theme", data=dict(next="/profile")); self.assertIn('data-theme="light"', self.txt(u.get("/profile")))


class MasterFlowTests(Base):
    def test_master_account_and_cabinet_access(self):
        m = self.master(); r = m.post("/login", data=dict(ident=self.login, password="Master123"))
        self.assertTrue(r.headers["Location"].endswith("/cabinet/"))
        self.assertIn("Кабинет мастера", self.txt(m.get("/cabinet/")))
        self.assertIn("Мастер", self.txt(m.get("/profile")))
        res = self.resident(); self.assertEqual(res.get("/cabinet/").status_code, 302)                 # жителю нельзя
        self.assertIn("/login", self.app.test_client().get("/cabinet/").headers["Location"])
        self.assertIn("мастера отзывы не пишут", self.txt(m.post("/reviews/master/1", data=dict(rating=5, text="abc"), follow_redirects=True)))

    def test_accept_call_opens_chat(self):
        self.assign(); res, m = self.resident(), self.master()
        self.assertIn("Чат откроется, когда мастер примет вызов", self.txt(res.get(f"/requests/{self.rid}")))
        self.assertIn("Чат откроется", self.txt(res.get(f"/chat/{self.rid}")))
        self.assertEqual(res.post(f"/chat/{self.rid}/send", data=dict(text="Здравствуйте"), headers={"X-Requested-With": "fetch"}).status_code, 409)
        self.assertEqual(self.master(self.other_login).post(f"/cabinet/accept/{self.rid}").status_code, 302)          # чужой вызов
        self.assertIsNone(data._connect().execute("SELECT accepted_at FROM requests WHERE id=?", (self.rid,)).fetchone()[0])
        self.assertIn("принят", self.txt(m.post(f"/cabinet/accept/{self.rid}", follow_redirects=True)))
        with data._connect() as con:
            st = con.execute("SELECT status,accepted_at FROM requests WHERE id=?", (self.rid,)).fetchone()
            hist = [h[0] for h in con.execute("SELECT text FROM history WHERE request_id=?", (self.rid,))]
        self.assertEqual(st["status"], "work"); self.assertTrue(st["accepted_at"]); self.assertTrue(any("принял вызов" in h for h in hist))
        self.assertIn("Мастер принял вызов", self.txt(res.get(f"/requests/{self.rid}"))); self.assertIn("Чат с мастером", self.txt(res.get(f"/requests/{self.rid}")))
        self.assertIn("нельзя", self.txt(m.post(f"/cabinet/accept/{self.rid}", follow_redirects=True)))          # повторно нельзя

    def test_reassign_requires_new_acceptance(self):
        self.assign(accepted=True)
        with data._connect() as con:
            con.execute("UPDATE requests SET master=NULL WHERE id=?", (self.rid,))
        a = self.app.test_client(); a.post("/admin/login", data=dict(user="admin", password="admin123"))
        f = dict(title="Тест", cat="Сантехника", addr="Адрес", master=MASTER, status="work", prio="mid", due="—", text="x")
        a.post(f"/admin/{self.rid}/edit", data=f)
        self.assertIsNone(data._connect().execute("SELECT accepted_at FROM requests WHERE id=?", (self.rid,)).fetchone()[0])

    def test_chat_conversation_and_permissions(self):
        self.assign(accepted=True); res, m = self.resident(), self.master(); rid = self.rid; ruid = self.uid("anna")
        r = res.post(f"/chat/{rid}/send", data=dict(text="Здравствуйте, когда приедете?"), headers={"X-Requested-With": "fetch"})
        self.assertTrue(r.get_json()["ok"]); self.assertTrue(r.get_json()["message"]["mine"])
        self.assertEqual(res.post(f"/chat/{rid}/send", data=dict(text="  "), headers={"X-Requested-With": "fetch"}).status_code, 400)
        self.assertIn("1", self.txt(m.get("/cabinet/")))                                                      # у мастера есть непрочитанное
        j = m.get(f"/chat/{rid}/poll?with={ruid}&after=0").get_json()
        self.assertEqual([x["text"] for x in j["messages"]], ["Здравствуйте, когда приедете?"]); self.assertFalse(j["messages"][0]["mine"])
        m.post(f"/chat/{rid}/send", data={"text": "Буду через час", "with": ruid}, headers={"X-Requested-With": "fetch"})
        j = res.get(f"/chat/{rid}/poll?after=0").get_json(); self.assertEqual(len(j["messages"]), 2)
        self.assertEqual(res.get(f"/chat/{rid}/poll?after={j['messages'][0]['id']}").get_json()["messages"][0]["text"], "Буду через час")
        self.assertIn("Напишите сообщение", self.txt(res.get(f"/chat/{rid}")))                                 # страница чата открыта (сообщения подгружает JS)
        self.assertEqual(data._connect().execute("SELECT COUNT(*) FROM chat_messages WHERE read=0").fetchone()[0], 0)   # всё прочитано
        # права
        other = self.app.test_client(); other.post("/register", data=dict(full_name="Борис", email="b@mail.ru", login="boris", password=PW, password2=PW))
        self.assertEqual(other.get(f"/chat/{rid}/poll").get_json()["messages"], [])                           # у другого жителя своя пустая ветка
        self.assertEqual(self.master(self.other_login).get(f"/chat/{rid}/poll?with={ruid}").status_code, 403)
        a = self.app.test_client(); a.post("/admin/login", data=dict(user="admin", password="admin123"))
        self.assertEqual(a.get(f"/chat/{rid}/poll").status_code, 403)
        self.assertEqual(self.app.test_client().get(f"/chat/{rid}/poll").status_code, 302)
        self.assertEqual(res.get("/chat/99999").status_code, 404)

    def test_work_report_flow(self):
        self.assign(); m = self.master()
        self.assertIn("Сначала примите вызов", self.txt(m.get(f"/cabinet/report/{self.rid}", follow_redirects=True)))
        m.post(f"/cabinet/accept/{self.rid}")
        url = f"/cabinet/report/{self.rid}"
        ok = dict(what="Заменил участок трубы и проверил давление", hours="2,5", materials="Труба 20 мм", result="done")
        def send(**kw): return self.txt(m.post(url, data=dict(ok, **kw), follow_redirects=True))
        self.assertIn("не короче 10", send(what="коротко")); self.assertIn("от 0,25 до 24", send(hours="abc")); self.assertIn("от 0,25 до 24", send(hours="30"))
        self.assertIn("Выберите результат", send(result="zzz"))
        t = send()
        self.assertIn("успешно отправлен и доставлен", t); self.assertIn("Отчёт №1", t)
        with data._connect() as con:
            self.assertEqual(con.execute("SELECT status FROM requests WHERE id=?", (self.rid,)).fetchone()[0], "done")      # «выполнена полностью» закрывает заявку
            self.assertEqual(con.execute("SELECT hours,admin_read FROM work_reports").fetchone()[:], (2.5, 0))
        self.assertIn("успешно отправлен", send(result="partial"))                                                 # второй отчёт по той же заявке допустим
        # чужой мастер, житель
        self.assertEqual(self.master(self.other_login).get(url).status_code, 403)
        self.assertEqual(self.resident().get(url).status_code, 302)
        # админ получает отчёт и видит «Новый»; после просмотра — прочитан
        a = self.app.test_client(); a.post("/admin/login", data=dict(user="admin", password="admin123"))
        self.assertIn("📋 Отчёты", self.txt(a.get("/")))
        t = self.txt(a.get("/admin/reports")); self.assertIn("Заменил участок трубы", t); self.assertIn("Новый", t)
        self.assertNotIn("Новый", self.txt(a.get("/admin/reports")))
        self.assertIn("прочитан", self.txt(m.get("/cabinet/")))
        self.assertIn("Заменил участок трубы", self.txt(self.resident("Вера", "v@mail.ru", "vera").get(f"/requests/{self.rid}")))   # житель видит отчёт в заявке
        self.assertIn("/admin/login", self.app.test_client().get("/admin/reports").headers["Location"])


if __name__ == "__main__":
    unittest.main()
