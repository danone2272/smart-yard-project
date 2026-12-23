"""Время закрытия и прогноз срока, просрочки, закономерности ИИ, письма, журнал, визиты.  python -m unittest tests.test_stage4 -v"""
import os
import tempfile
import unittest
from datetime import datetime, timedelta

import data
import mailer
from ai import db as aidb
from ai.forecast import Forecaster, describe, human
from ai.patterns import find_patterns
from app import create_app

PW = "Passw0rd1"
MASTER = "Алексей Иванов"


def iso(**kw): return (datetime.now() - timedelta(**kw)).isoformat(timespec="seconds")


class Base(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db"); os.close(fd)
        data.DB_PATH = self.path; data.EMAIL_ASYNC = False
        self.app = create_app(); self.app.config["TESTING"] = True; self.app.config["CSRF_ENABLED"] = False
        with data._connect() as con:
            self.addr = con.execute("SELECT address FROM houses LIMIT 1").fetchone()[0]
            self.mlogin = con.execute("SELECT login FROM users WHERE master_name=?", (MASTER,)).fetchone()[0]
            con.execute("UPDATE users SET must_change=0")

    def tearDown(self):
        data.EMAIL_ASYNC = True
        for p in (self.path, os.path.join(os.path.dirname(self.path), ".secret_key")):
            try: os.remove(p)
            except OSError: pass

    def txt(self, r): return r.get_data(as_text=True)

    def resident(self, name="Анна Иванова", email="anna@mail.ru", login="anna"):
        c = self.app.test_client(); c.post("/register", data=dict(full_name=name, email=email, login=login, password=PW, password2=PW)); return c

    def master(self):
        c = self.app.test_client(); c.post("/login", data=dict(ident=self.mlogin, password="Master123")); return c

    def admin(self):
        c = self.app.test_client(); c.post("/admin/login", data=dict(user="admin", password="admin123")); return c

    def uid(self, login):
        with data._connect() as con: return con.execute("SELECT id FROM users WHERE login=?", (login,)).fetchone()[0]

    def new_request(self, c, title="Мигает лампа на лестнице", cat="Освещение", text="Лампа на третьем этаже мигает и гудит уже неделю"):
        c.post("/requests/new", data=dict(title=title, addr=self.addr, text=text, cat=cat, prio="mid"), content_type="multipart/form-data")
        with data._connect() as con: return con.execute("SELECT MAX(id) FROM requests").fetchone()[0]

    def sql(self, q, *p):
        with data._connect() as con: return con.execute(q, p).fetchall()


class DoneAndOverdueTests(Base):
    def test_done_time_is_recorded(self):
        self.assertEqual(self.sql("SELECT COUNT(*) FROM requests WHERE status='done' AND done_at IS NULL")[0][0], 0)   # демо-история заполнена
        adm = self.admin(); rid = self.sql("SELECT id FROM requests WHERE status='new' LIMIT 1")[0][0]
        adm.post(f"/admin/{rid}/status", data=dict(status="done"))
        self.assertTrue(self.sql("SELECT done_at FROM requests WHERE id=?", rid)[0][0])
        adm.post(f"/admin/{rid}/status", data=dict(status="work")); self.assertIsNone(self.sql("SELECT done_at FROM requests WHERE id=?", rid)[0][0])

    def test_overdue_flag_and_notifications(self):
        rid = self.sql("SELECT id FROM requests WHERE status='new' AND master IS NULL LIMIT 1")[0][0]
        with data._connect() as con: con.execute("UPDATE requests SET prio='high', created_at=?, master=?, overdue_notified=0 WHERE id=?", (iso(hours=30), MASTER, rid))
        res = self.resident(); t = self.txt(res.get(f"/requests/{rid}")); self.assertIn("⏰ Просрочена", t)
        self.assertIn("⏰", self.txt(res.get("/requests/?prio=high")))
        with data._connect() as con: con.execute("UPDATE requests SET prio='low', created_at=? WHERE id=?", (iso(hours=30), rid))
        self.assertNotIn("⏰ Просрочена", self.txt(res.get(f"/requests/{rid}")))                       # у низкого приоритета срок 7 суток
        with data._connect() as con: con.execute("UPDATE requests SET prio='high' WHERE id=?", (rid,))
        with self.app.app_context():
            self.assertEqual(data.check_overdue(), 0)          # просрочку уже заметила проверка при открытии страницы
        self.assertEqual(self.sql("SELECT COUNT(*) FROM notifications WHERE user_id IS NULL AND text LIKE ?", f"%№{rid:04d}%просрочена%")[0][0], 1)   # и только один раз
        adm, m = self.admin(), self.master()
        self.assertIn(f"№{rid:04d}", self.txt(adm.get("/notifications/"))); self.assertIn("просрочена", self.txt(m.get("/notifications/")))
        self.assertIn("просрочена", self.txt(m.get("/cabinet/")))

    def test_throttled_check(self):
        with self.app.app_context():
            data.maybe_check_overdue(); self.assertEqual(data.maybe_check_overdue(), 0)

    def test_review_reminder_when_done(self):
        res = self.resident(); rid = self.new_request(res)
        with data._connect() as con: con.execute("UPDATE requests SET master=? WHERE id=?", (MASTER, rid))
        self.admin().post(f"/admin/{rid}/status", data=dict(status="done"))
        self.assertIn(f"Оцените работу мастера {MASTER}", self.txt(res.get("/notifications/")))


class ForecastAndPatternsTests(Base):
    def test_forecaster(self):
        rows = [dict(cat="А", prio="mid", hours=h) for h in (10, 20, 30, 40)] + [dict(cat="Б", prio="mid", hours=100)]
        fc = Forecaster().fit(rows); p = fc.predict("А")
        self.assertEqual(p["hours"], 25); self.assertEqual(p["scope"], "категории"); self.assertEqual(p["n"], 4); self.assertLess(p["low"], p["high"])
        self.assertEqual(fc.predict("Б")["scope"], "всех категорий")                                   # у категории мало примеров
        self.assertIsNone(Forecaster().fit(rows[:2]).predict("А")); self.assertIn("Недостаточно", describe(None))
        self.assertEqual(human(72), "3 дн."); self.assertEqual(human(6), "6 ч")

    def test_forecast_shown_to_user(self):
        res = self.resident(); rid = self.new_request(res, cat="Сантехника", title="Течёт кран в подвале", text="Из крана в подвале капает вода круглые сутки")
        self.assertIn("Ожидаемый срок", self.txt(res.get(f"/requests/{rid}")))
        with data._connect() as con: con.execute("DELETE FROM requests WHERE status='done'")
        rid = self.new_request(res, title="Не работает домофон", cat="Домофон", text="Домофон в подъезде не открывает дверь вообще")
        self.assertNotIn("Ожидаемый срок", self.txt(res.get(f"/requests/{rid}")))                   # данных нет — честно ничего не обещаем

    def test_find_patterns(self):
        def r(i, addr, cat, st="new", prio="mid", days=5): return dict(id=i, title="t", cat=cat, addr=addr, status=st, prio=prio, master=None, created_at=iso(days=days), done_at=None)
        reqs = [r(1, "Дом 1", "Лифты"), r(2, "Дом 1", "Лифты", days=10), r(3, "Дом 1", "Лифты", prio="high", days=20), r(4, "Дом 2", "Лифты"), r(5, "Дом 2", "Освещение", days=100)]
        pats = find_patterns(reqs); self.assertEqual(pats[0]["kind"], "repeat"); self.assertEqual(pats[0]["level"], "high"); self.assertEqual(pats[0]["ids"], [1, 2, 3])
        self.assertEqual(find_patterns([r(1, "Дом 1", "Лифты"), r(2, "Дом 2", "Лифты")]), [])
        old = [r(i, "Дом 1", "Лифты", days=90) for i in range(1, 5)]; self.assertEqual(find_patterns(old), [])      # старше окна 60 дней — не считается
        many = [r(i, "Дом 1", "Лифты" if i % 2 else "Домофон", days=i) for i in range(1, 5)] + [r(10 + i, f"Дом {i}", "Кровля", days=i) for i in range(2, 5)]
        self.assertTrue(any(p["kind"] == "house" for p in find_patterns(many)))
        hist = [dict(cat="Кровля", prio="mid", hours=100) for _ in range(3)]
        self.assertTrue(any(p["kind"] == "slow" for p in find_patterns([r(1, "Дом 1", "Кровля")], hist)))

    def test_analytics_page(self):
        res, adm = self.resident(), self.admin()
        self.assertEqual(aidb.load_demo_requests(self.path), 7)
        t = self.txt(adm.get("/analytics/")); self.assertIn("ИИ: закономерности", t); self.assertIn("Повторяется проблема", t)
        self.assertIn("Заявки по месяцам", t); self.assertIn("Сколько обычно занимает выполнение", t); self.assertIn("Просрочено сейчас", t)
        t = self.txt(res.get("/analytics/")); self.assertNotIn("ИИ: закономерности", t); self.assertIn("Заявки по месяцам", t)
        aidb.remove_demo_requests(self.path); self.assertEqual(aidb.load_demo_requests(self.path), 7)


class EmailTests(Base):
    def setUp(self):
        super().setUp(); self.sent = []
        self._orig = (mailer.configured, mailer.send_text)
        mailer.configured = lambda: True; mailer.send_text = lambda to, subj, body: self.sent.append((to, body))

    def tearDown(self):
        mailer.configured, mailer.send_text = self._orig; os.environ.pop("ADMIN_EMAIL", None); super().tearDown()

    def test_email_copies_notifications(self):
        res = self.resident(email="anna@mail.ru"); rid = self.new_request(res)
        self.admin().post(f"/admin/{rid}/status", data=dict(status="work"))
        self.assertTrue(any(to == "anna@mail.ru" and "Статус заявки" in body for to, body in self.sent))
        self.assertFalse(any(to.endswith("@smartyard.local") for to, _ in self.sent))                      # учебные адреса пропускаются

    def test_email_preference_and_admin_address(self):
        res = self.resident(); rid = self.new_request(res)
        self.sent.clear(); res.post("/profile/edit", data=dict(action="prefs"))                          # галочка снята
        self.assertEqual(self.sql("SELECT email_notify FROM users WHERE login='anna'")[0][0], 0)
        self.admin().post(f"/admin/{rid}/status", data=dict(status="work")); self.assertEqual(self.sent, [])
        res.post("/profile/edit", data=dict(action="prefs", email_notify="1")); self.assertEqual(self.sql("SELECT email_notify FROM users WHERE login='anna'")[0][0], 1)
        os.environ["ADMIN_EMAIL"] = "boss@example.com"; self.new_request(res, title="Течёт кран", cat="Сантехника", text="Из крана в подвале капает вода круглые сутки")
        self.assertTrue(any(to == "boss@example.com" and "Новая заявка" in body for to, body in self.sent))

    def test_email_failure_does_not_break(self):
        def boom(*a): raise RuntimeError("smtp down")
        mailer.send_text = boom; res = self.resident(); self.assertTrue(self.new_request(res) > 24)


class AuditTests(Base):
    def test_admin_actions_are_logged(self):
        res = self.resident(); rid = self.new_request(res); adm = self.admin(); uid = self.uid("anna")
        adm.post(f"/admin/{rid}/status", data=dict(status="work"))
        adm.post(f"/admin/users/{uid}/block", data=dict(flag=1)); tmp = self.txt(adm.post(f"/admin/users/{uid}/reset", follow_redirects=True))
        adm.post("/admin/users/master", data=dict(name="Нурлан Сериков", specialty="Кровельщик", cat="Кровля", phone="+7 700 111 22 33"))
        adm.get("/admin/backup"); adm.post(f"/admin/{rid}/delete")
        self.app.test_client().post("/admin/login", data=dict(user="admin", password="wrong"))
        t = self.txt(adm.get("/admin/audit"))
        for s in ("Вход администратора", "Изменён статус заявки", "Пользователь заблокирован", "Выдан временный пароль", "Добавлен мастер",
                  "Скачана резервная копия", "Удалена заявка", "Неудачная попытка входа"): self.assertIn(s, t)
        temp = tmp.split("Временный пароль для «anna»: ")[1].split()[0]; self.assertNotIn(temp, t)           # пароли в журнал не пишутся

    def test_audit_access_and_ai_assign(self):
        res = self.resident()
        self.assertIn("/admin/login", res.get("/admin/audit").headers["Location"]); self.assertIn("/admin/login", self.app.test_client().get("/admin/audit").headers["Location"])
        rid = self.new_request(res); aidb.assign_master(self.path, rid, MASTER)
        t = self.txt(self.admin().get("/admin/audit")); self.assertIn("ИИ-помощник", t); self.assertIn(f"заявка №{rid:04d}", t)
        self.assertIn("рекомендация ИИ-диспетчера", self.txt(self.master().get("/notifications/")))


class VisitTests(Base):
    def setup_call(self):
        res = self.resident(); rid = self.new_request(res)
        with data._connect() as con: con.execute("UPDATE requests SET master=?, accepted_at='2026-11-20T10:00:00', status='work' WHERE id=?", (MASTER, rid))
        return res, self.master(), rid

    def when(self, **kw): return (datetime.now() + timedelta(**kw)).strftime("%Y-%m-%dT%H:%M")

    def test_visit_flow(self):
        res, m, rid = self.setup_call()
        def propose(**kw): return self.txt(m.post(f"/visits/propose/{rid}", data=dict(dict(starts_at=self.when(days=1), note="Приду с лестницей"), **kw), follow_redirects=True))
        self.assertIn("Укажите дату", propose(starts_at="")); self.assertIn("в будущем", propose(starts_at=self.when(days=-1))); self.assertIn("не позже чем через 30", propose(starts_at=self.when(days=40)))
        self.assertIn("не длиннее 200", propose(note="я" * 201)); self.assertEqual(self.sql("SELECT COUNT(*) FROM visits")[0][0], 0)
        self.assertIn("предложено жителю", propose())
        self.assertIn("предлагает визит", self.txt(res.get("/notifications/")))
        t = self.txt(res.get(f"/requests/{rid}")); self.assertIn("Визит мастера", t); self.assertIn("Подтвердить", t); self.assertIn("Приду с лестницей", t)
        self.assertIn("ждёт подтверждения", self.txt(m.get("/cabinet/")))
        vid = self.sql("SELECT id FROM visits")[0][0]
        self.assertIn("Визит отклонён", self.txt(res.post(f"/visits/{vid}/respond/{rid}", data=dict(action="decline"), follow_redirects=True)))
        self.assertIn("отклонил визит", self.txt(m.get("/notifications/")))
        propose(starts_at=self.when(days=2)); vid2 = self.sql("SELECT id FROM visits ORDER BY id DESC")[0][0]
        self.assertIn("Визит подтверждён", self.txt(res.post(f"/visits/{vid2}/respond/{rid}", data=dict(action="accept"), follow_redirects=True)))
        self.assertIn("подтвердил визит", self.txt(m.get("/notifications/"))); self.assertIn("Подтверждён", self.txt(res.get(f"/requests/{rid}")))
        self.assertIn("неактуально", self.txt(res.post(f"/visits/{vid2}/respond/{rid}", data=dict(action="decline"), follow_redirects=True)))   # повторно нельзя

    def test_new_proposal_cancels_old_and_permissions(self):
        res, m, rid = self.setup_call()
        m.post(f"/visits/propose/{rid}", data=dict(starts_at=self.when(days=1))); m.post(f"/visits/propose/{rid}", data=dict(starts_at=self.when(days=2)))
        self.assertEqual([r[0] for r in self.sql("SELECT status FROM visits ORDER BY id")], ["cancelled", "proposed"])
        vid = self.sql("SELECT id FROM visits ORDER BY id DESC")[0][0]
        other = self.resident("Борис", "b@mail.ru", "boris")
        with data._connect() as con: con.execute("UPDATE requests SET author_id=? WHERE id=?", (self.uid("anna"), rid))
        self.assertEqual(other.post(f"/visits/{vid}/respond/{rid}", data=dict(action="accept")).status_code, 403)    # чужая заявка
        self.assertEqual(m.post(f"/visits/{vid}/respond/{rid}", data=dict(action="accept")).status_code, 403)         # мастер за жителя не подтверждает
        self.assertEqual(res.post(f"/visits/propose/{rid}", data=dict(starts_at=self.when(days=1))).status_code, 302) # житель предлагать не может
        self.assertEqual(len(self.sql("SELECT 1 FROM visits")), 2)
        with data._connect() as con: con.execute("UPDATE requests SET accepted_at=NULL WHERE id=?", (rid,))
        self.assertIn("принятому вызову", self.txt(m.post(f"/visits/propose/{rid}", data=dict(starts_at=self.when(days=3)), follow_redirects=True)))
        self.assertEqual(self.master().post("/visits/propose/99999", data=dict(starts_at=self.when(days=1))).status_code, 404)


if __name__ == "__main__":
    unittest.main()
