"""Тесты регистрации, входа, доступа, восстановления пароля и отзывов.  python -m unittest tests.test_auth -v"""
import os
import re
import tempfile
import unittest

import data
from app import create_app

PW = "Passw0rd1"


class AuthTests(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db"); os.close(fd)
        data.DB_PATH = self.path
        app = create_app(); app.config["TESTING"] = True; app.config["CSRF_ENABLED"] = False
        self.c = app.test_client()

    def tearDown(self):
        try: os.remove(self.path)
        except OSError: pass

    def register(self, client=None, **kw):
        f = dict(full_name="Анна Иванова", email="anna@mail.ru", login="anna", password=PW, password2=PW); f.update(kw)
        return (client or self.c).post("/register", data=f, follow_redirects=True)

    def text(self, r): return r.get_data(as_text=True)

    # --- доступ
    def test_pages_require_login(self):
        for url in ["/", "/requests/", "/masters/", "/houses/", "/analytics/", "/expert/", "/requests/24", "/masters/1"]:
            r = self.c.get(url)
            self.assertEqual(r.status_code, 302, url); self.assertIn("/login", r.headers["Location"])
        for url in ["/login", "/register", "/forgot", "/reset", "/static/style.css", "/admin/login"]:
            self.assertEqual(self.c.get(url).status_code, 200, url)

    def test_post_without_login_blocked(self):
        r = self.c.post("/reviews/master/1", data=dict(rating=5, text="отлично"))
        self.assertEqual(r.status_code, 302); self.assertIn("/login", r.headers["Location"])

    # --- регистрация
    def test_register_saves_user_with_hashed_password(self):
        r = self.register(); self.assertIn("Регистрация прошла успешно", self.text(r))
        with data._connect() as con:
            u = con.execute("SELECT * FROM users WHERE email=?", ("anna@mail.ru",)).fetchone()
        self.assertEqual(u["email"], "anna@mail.ru"); self.assertNotIn(PW, u["password_hash"])
        self.assertEqual(self.c.get("/").status_code, 200)  # после регистрации вход выполнен

    def test_register_duplicate_email_and_login(self):
        self.register()
        other = self.c.application.test_client()
        self.assertIn("Эта почта уже зарегистрирована", self.text(self.register(other, login="anna2", email="ANNA@mail.ru")))
        self.assertIn("Этот логин уже занят", self.text(self.register(other, email="new@mail.ru", login="Anna")))

    def test_register_validation(self):
        o = self.c.application.test_client()
        self.assertIn("корректную почту", self.text(self.register(o, email="плохая")))
        self.assertIn("не короче 8", self.text(self.register(o, password="a1", password2="a1")))
        self.assertIn("буквы и цифры", self.text(self.register(o, password="onlyletters", password2="onlyletters")))
        self.assertIn("не совпадают", self.text(self.register(o, password2="Other1234")))
        self.assertIn("Логин", self.text(self.register(o, login="a b")))

    # --- вход
    def test_login_checks(self):
        self.register(); o = self.c.application.test_client()
        self.assertIn("Пользователь не найден", self.text(o.post("/login", data=dict(ident="nobody", password=PW))))
        self.assertIn("Неверный пароль", self.text(o.post("/login", data=dict(ident="anna", password="wrong123"))))
        self.assertEqual(o.post("/login", data=dict(ident="anna@mail.ru", password=PW)).status_code, 302)  # по почте
        self.assertEqual(o.get("/").status_code, 200)
        o.get("/logout"); self.assertEqual(o.get("/").status_code, 302)

    def test_login_next_is_safe(self):
        self.register(); o = self.c.application.test_client()
        r = o.post("/login?next=//evil.com", data=dict(ident="anna", password=PW))
        self.assertNotIn("evil.com", r.headers["Location"])

    # --- восстановление
    def test_password_reset_flow(self):
        self.register(); o = self.c.application.test_client()
        self.assertIn("не зарегистрирован", self.text(o.post("/forgot", data=dict(email="no@mail.ru"))))
        r = o.post("/forgot", data=dict(email="anna@mail.ru"), follow_redirects=True)
        code = re.search(r"код восстановления: (\d{6})", self.text(r)).group(1)
        base = dict(email="anna@mail.ru", password="NewPass12", password2="NewPass12")
        wrong = "000000" if code != "000000" else "111111"
        self.assertIn("Неверный код", self.text(o.post("/reset", data=dict(base, code=wrong))))
        self.assertIn("Пароль изменён", self.text(o.post("/reset", data=dict(base, code=code), follow_redirects=True)))
        self.assertIn("Неверный пароль", self.text(o.post("/login", data=dict(ident="anna", password=PW))))
        self.assertEqual(o.post("/login", data=dict(ident="anna", password="NewPass12")).status_code, 302)
        self.assertIn("Код не запрашивался", self.text(o.post("/reset", data=dict(base, code=code))))  # код одноразовый

    def test_reset_code_lockout_and_expiry(self):
        self.register(); o = self.c.application.test_client()
        r = o.post("/forgot", data=dict(email="anna@mail.ru"), follow_redirects=True)
        code = re.search(r"код восстановления: (\d{6})", self.text(r)).group(1)
        base = dict(email="anna@mail.ru", password="NewPass12", password2="NewPass12")
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5): o.post("/reset", data=dict(base, code=wrong))
        self.assertIn("Слишком много", self.text(o.post("/reset", data=dict(base, code=code))))
        r = o.post("/forgot", data=dict(email="anna@mail.ru"), follow_redirects=True)
        code = re.search(r"код восстановления: (\d{6})", self.text(r)).group(1)
        with data._connect() as con:
            con.execute("UPDATE password_resets SET expires_at='2000-01-01T00:00:00' WHERE used=0")
        self.assertIn("истёк", self.text(o.post("/reset", data=dict(base, code=code))))

    # --- отзывы
    def test_master_review_and_rating(self):
        self.register()
        r = self.c.post("/reviews/master/1", data=dict(rating=3, text="Нормально"), follow_redirects=True)
        self.assertIn("Отзыв о мастере сохранён", self.text(r)); self.assertIn("Нормально", self.text(r))
        self.assertIn("уже оставляли", self.text(self.c.post("/reviews/master/1", data=dict(rating=5, text="ещё"), follow_redirects=True)))
        with data._connect() as con:
            self.assertEqual(con.execute("SELECT rating FROM masters WHERE rowid=1").fetchone()[0], 3.0)
        self.assertIn("Поставьте оценку", self.text(self.c.post("/reviews/master/2", data=dict(rating=9, text="x yz"), follow_redirects=True)))

    def test_work_review_only_for_done_requests(self):
        self.register()
        self.assertIn("только по выполненной", self.text(self.c.post("/reviews/request/24", data=dict(rating=5, text="Супер"), follow_redirects=True)))
        r = self.c.post("/reviews/request/19", data=dict(rating=5, text="Быстро заменили"), follow_redirects=True)
        self.assertIn("о проделанной работе сохранён", self.text(r)); self.assertIn("Быстро заменили", self.text(r))
        self.assertIn("Быстро заменили", self.text(self.c.get("/masters/4")))  # виден и в профиле мастера

    def test_delete_review_own_only(self):
        self.register(); self.c.post("/reviews/master/1", data=dict(rating=4, text="Хорошо"))
        o = self.c.application.test_client(); self.register(o, email="b@mail.ru", login="boris", full_name="Борис")
        self.assertIn("Нельзя удалить чужой", self.text(o.post("/reviews/1/delete", data=dict(back="/masters/1"), follow_redirects=True)))
        self.assertIn("Отзыв удалён", self.text(self.c.post("/reviews/1/delete", data=dict(back="/masters/1"), follow_redirects=True)))

    def test_admin_still_works_and_can_view_but_not_review(self):
        o = self.c.application.test_client()
        self.assertEqual(o.get("/admin/").status_code, 302)
        o.post("/admin/login", data=dict(user="admin", password="admin123"))
        self.assertEqual(o.get("/admin/").status_code, 200); self.assertEqual(o.get("/masters/").status_code, 200)
        self.assertIn("/login", o.post("/reviews/master/1", data=dict(rating=5, text="abc")).headers["Location"])


if __name__ == "__main__":
    unittest.main()
