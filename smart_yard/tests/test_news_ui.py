"""Показ пароля, лента новостей с модерацией, фильтры уведомлений.  python -m unittest tests.test_news_ui -v"""
import os
import subprocess
import tempfile
import unittest

import data
from app import create_app

PW = "Passw0rd1"
BODY = "Приглашаем всех жителей на субботник во дворе в эту субботу."


class Base(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db"); os.close(fd)
        data.DB_PATH = self.path; data.EMAIL_ASYNC = False
        self.app = create_app(); self.app.config["TESTING"] = True; self.app.config["CSRF_ENABLED"] = False
        with data._connect() as con: con.execute("UPDATE users SET must_change=0")

    def tearDown(self):
        for p in (self.path, os.path.join(os.path.dirname(self.path), ".secret_key")):
            try: os.remove(p)
            except OSError: pass

    def txt(self, r): return r.get_data(as_text=True)

    def resident(self, name="Анна Иванова", email="anna@mail.ru", login="anna"):
        c = self.app.test_client(); c.post("/register", data=dict(full_name=name, email=email, login=login, password=PW, password2=PW)); return c

    def admin(self):
        c = self.app.test_client(); c.post("/admin/login", data=dict(user="admin", password="admin123")); return c

    def sql(self, q, *p):
        with data._connect() as con: return con.execute(q, p).fetchall()

    def propose(self, c, title="Субботник во дворе", body=BODY):
        return c.post("/news/propose", data=dict(title=title, body=body), follow_redirects=True)


class PasswordToggleTests(Base):
    def test_toggle_script_on_all_password_pages(self):
        res = self.resident(); adm = self.admin()
        pages = [(self.app.test_client(), "/login"), (self.app.test_client(), "/register"), (self.app.test_client(), "/reset"),
                 (self.app.test_client(), "/admin/login"), (res, "/profile/edit"), (adm, "/admin/password")]
        for c, url in pages:
            t = self.txt(c.get(url)); self.assertIn('type="password"', t, url); self.assertIn("ui.js", t, url)

    def test_script_is_valid_and_served(self):
        r = self.app.test_client().get("/static/ui.js"); self.assertEqual(r.status_code, 200)
        js = r.get_data(as_text=True); self.assertIn("input[type=password]", js); self.assertIn("Показать пароль", js); self.assertIn("Скрыть пароль", js)
        open("/tmp/_ui.js", "w", encoding="utf-8").write(js)
        self.assertEqual(subprocess.run(["node", "--check", "/tmp/_ui.js"], capture_output=True).returncode, 0)


class NewsTests(Base):
    def test_seed_and_feed_access(self):
        self.assertEqual(self.sql("SELECT COUNT(*) FROM news WHERE status='approved'")[0][0], 3)
        self.assertIn("/login", self.app.test_client().get("/news/").headers["Location"])
        t = self.txt(self.resident().get("/news/")); self.assertIn("Новости двора", t); self.assertIn("Субботник во дворе", t); self.assertIn("Предложить новость", t)
        a = self.txt(self.admin().get("/news/")); self.assertIn("Создать новость", a); self.assertNotIn("Предложить новость", a)

    def test_resident_proposal_flow(self):
        res, adm = self.resident(), self.admin()
        self.assertIn("отправлена на модерацию", self.txt(self.propose(res)))
        t = self.txt(res.get("/news/")); self.assertIn("Мои предложенные новости", t); self.assertIn("На модерации", t)
        self.assertEqual(len([n for n in self.sql("SELECT title FROM news WHERE status='approved'") if n[0] == "Субботник во дворе"]), 1)   # в ленте только демо-новость
        self.assertNotIn("Предложил(а): Анна", t)                                                           # до одобрения в ленте не показывается
        self.assertIn("Предложена новость", self.txt(adm.get("/notifications/")))
        q = self.txt(adm.get("/admin/news")); self.assertIn("Ждут модерации (1)", q); self.assertIn("Анна Иванова", q)
        nid = self.sql("SELECT id FROM news WHERE status='proposed'")[0][0]
        self.assertIn("Новость опубликована", self.txt(adm.post(f"/admin/news/{nid}/approve", follow_redirects=True)))
        self.assertIn("Предложил(а): Анна Иванова", self.txt(res.get("/news/")))
        n = self.txt(res.get("/notifications/?kind=news")); self.assertIn("одобрена и опубликована", n)
        self.assertIn("Новость одобрена", self.txt(adm.get("/admin/audit")))
        self.assertIn("уже обработана", self.txt(adm.post(f"/admin/news/{nid}/reject", follow_redirects=True)))      # повторно нельзя

    def test_rejection_with_reason(self):
        res, adm = self.resident(), self.admin(); self.propose(res, "Реклама моего магазина", "Скидки на всё только у нас, приходите покупать у меня!")
        nid = self.sql("SELECT id FROM news WHERE status='proposed'")[0][0]
        adm.post(f"/admin/news/{nid}/reject", data=dict(reason="Это реклама"))
        t = self.txt(res.get("/news/")); self.assertIn("Отклонена", t); self.assertIn("Причина отклонения: Это реклама", t); self.assertNotIn("Реклама моего магазина</h3>", t)
        self.assertIn("отклонена: Это реклама", self.txt(res.get("/notifications/")))

    def test_validation_and_limit(self):
        res = self.resident()
        self.assertIn("от 5 до 120", self.txt(res.post("/news/propose", data=dict(title="Эй", body=BODY))))
        self.assertIn("от 20 до 2000", self.txt(res.post("/news/propose", data=dict(title="Нормальный заголовок", body="коротко"))))
        self.assertEqual(self.sql("SELECT COUNT(*) FROM news WHERE status='proposed'")[0][0], 0)
        for i in range(3): self.propose(res, f"Предложение номер {i}")
        self.assertIn("уже 3 предложения", self.txt(res.post("/news/propose", data=dict(title="Ещё одно", body=BODY))))
        self.assertEqual(self.sql("SELECT COUNT(*) FROM news WHERE status='proposed'")[0][0], 3)

    def test_only_admins_create_and_moderate(self):
        res = self.resident(); self.propose(res); nid = self.sql("SELECT id FROM news WHERE status='proposed'")[0][0]
        for c in (res, self.app.test_client()):
            self.assertIn("/admin/login", c.get("/admin/news").headers["Location"])
            self.assertIn("/admin/login", c.post("/admin/news", data=dict(title="Захват ленты", body=BODY)).headers["Location"])
            self.assertIn("/admin/login", c.post(f"/admin/news/{nid}/approve").headers["Location"])
        self.assertEqual(self.sql("SELECT status FROM news WHERE id=?", nid)[0][0], "proposed"); self.assertEqual(self.sql("SELECT COUNT(*) FROM news WHERE title='Захват ленты'")[0][0], 0)
        adm = self.admin(); self.assertIn("Предлагать новости могут жители", self.txt(adm.get("/news/propose", follow_redirects=True)))

    def test_admin_create_edit_delete(self):
        res, adm = self.resident(), self.admin()
        t = self.txt(adm.post("/admin/news", data=dict(title="Отключение воды", body="Завтра с 10 до 14 часов холодная вода будет отключена."), follow_redirects=True)); self.assertIn("Новость опубликована в ленте", t)
        self.assertIn("Отключение воды", self.txt(res.get("/news/"))); self.assertIn("Администрация двора", self.txt(res.get("/news/")))
        self.assertIn("Новость: Отключение воды", self.txt(res.get("/notifications/")))                              # жители получают уведомление
        self.assertIn("от 5 до 120", self.txt(adm.post("/admin/news", data=dict(title="Эй", body=BODY))))
        nid = self.sql("SELECT id FROM news WHERE title='Отключение воды'")[0][0]
        adm.post(f"/admin/news/{nid}/edit", data=dict(title="Отключение холодной воды", body="Завтра с 10 до 14 часов вода будет отключена, просим запастись.")); self.assertIn("Отключение холодной воды", self.txt(res.get("/news/")))
        adm.post(f"/admin/news/{nid}/delete"); self.assertNotIn("Отключение холодной воды", self.txt(res.get("/news/")))
        self.assertEqual(adm.post(f"/admin/news/{nid}/bogus").status_code, 404); self.assertEqual(adm.post("/admin/news/99999/approve").status_code, 404)
        a = self.txt(adm.get("/admin/audit")); self.assertIn("Опубликована новость", a); self.assertIn("Удалена новость", a)

    def test_sidebar_and_pending_badge(self):
        res, adm = self.resident(), self.admin(); self.propose(res)
        self.assertIn('href="/news/"', self.txt(res.get("/"))); self.assertNotIn("Модерация новостей", self.txt(res.get("/")))
        t = self.txt(adm.get("/")); self.assertIn("Модерация новостей", t); self.assertIn('class="badge">1<', t)


class NotificationFilterTests(Base):
    def test_kind_filters(self):
        res, adm = self.resident(), self.admin()
        adm.post("/admin/news", data=dict(title="Новость для всех", body=BODY))
        with data._connect() as con:
            uid = con.execute("SELECT id FROM users WHERE login='anna'").fetchone()[0]
            data.notify(con, uid, "Лифт в доме 2 неисправен", "/smart/elevators", "elevator"); data.notify(con, uid, "Кто-то звонит в домофон", "/smart/intercom", "intercom"); con.commit()
        t = self.txt(res.get("/notifications/")); self.assertIn("Все (3)", t); self.assertIn("🛗 Лифт (1)", t); self.assertIn("📞 Домофон (1)", t); self.assertIn("📰 Новости (1)", t)
        t = self.txt(res.get("/notifications/?kind=elevator")); self.assertIn("Лифт в доме 2 неисправен", t); self.assertNotIn("Кто-то звонит", t); self.assertNotIn("Новость для всех", t)
        self.assertIn("Уведомлений пока нет", self.txt(res.get("/notifications/?kind=utilities")))
        self.assertEqual(data.NOTIF_KINDS["door"][1], "Дверь")


if __name__ == "__main__":
    unittest.main()
