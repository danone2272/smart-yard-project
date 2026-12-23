"""Рекомендация ИИ в карточке заявки, назначение в один клик, KPI, график визитов, календарь.  python -m unittest tests.test_stage5 -v"""
import os
import tempfile
import unittest
from datetime import datetime, timedelta

import data
from app import create_app

PW = "Passw0rd1"
MASTER = "Алексей Иванов"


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

    def new_request(self, c, title="Течёт кран в подвале", cat="Сантехника", prio="high", text="Из крана в подвале капает вода круглые сутки"):
        c.post("/requests/new", data=dict(title=title, addr=self.addr, text=text, cat=cat, prio=prio), content_type="multipart/form-data")
        with data._connect() as con: return con.execute("SELECT MAX(id) FROM requests").fetchone()[0]

    def sql(self, q, *p):
        with data._connect() as con: return con.execute(q, p).fetchall()

    def when(self, **kw): return (datetime.now() + timedelta(**kw)).strftime("%Y-%m-%dT%H:%M")


class RecommendationTests(Base):
    def test_card_for_admin_only_and_unassigned_only(self):
        res, adm = self.resident(), self.admin(); rid = self.new_request(res)
        t = self.txt(adm.get(f"/requests/{rid}")); self.assertIn("Рекомендация ИИ-диспетчера", t); self.assertIn(MASTER, t); self.assertIn("Назначить", t)
        from routes.requests_page import ai_recommendation
        with self.app.app_context():
            rec = ai_recommendation(data.get_request(rid))
        self.assertEqual(rec["cands"][0]["name"], MASTER); self.assertEqual(len(rec["cands"]), 3)    # сантехник Алексей Иванов — первый для сантехники
        self.assertNotIn("Рекомендация ИИ-диспетчера", self.txt(res.get(f"/requests/{rid}")))
        self.assertNotIn("Рекомендация ИИ-диспетчера", self.txt(adm.get("/requests/24")))               # у заявки уже есть мастер
        done = self.sql("SELECT id FROM requests WHERE status='done' AND master IS NULL LIMIT 1")
        if done: self.assertNotIn("Рекомендация ИИ-диспетчера", self.txt(adm.get(f"/requests/{done[0][0]}")))

    def test_card_warns_when_no_specialist(self):
        res, adm = self.resident(), self.admin(); rid = self.new_request(res, title="Нужна обрезка кустов", cat="Озеленение", prio="low", text="Кусты у входа разрослись и закрывают проход")
        self.assertIn("нет мастера нужной или смежной специальности", self.txt(adm.get(f"/requests/{rid}")))

    def test_one_click_assign(self):
        res, adm, rid = self.resident(), self.admin(), None; rid = self.new_request(res)
        r = adm.post(f"/admin/{rid}/assign", data=dict(master=MASTER), follow_redirects=True); self.assertIn("назначен на заявку", self.txt(r))
        q = self.sql("SELECT master,status,accepted_at FROM requests WHERE id=?", rid)[0]; self.assertEqual((q[0], q[1], q[2]), (MASTER, "work", None))   # мастер должен принять вызов
        self.assertIn("Назначен мастер", " ".join(h[0] for h in self.sql("SELECT text FROM history WHERE request_id=?", rid)))
        self.assertIn("Вам назначена заявка", self.txt(self.master().get("/notifications/")))
        self.assertIn("Статус заявки", self.txt(res.get("/notifications/")))
        self.assertIn("по рекомендации ИИ", self.txt(adm.get("/admin/audit")))
        self.assertNotIn("Рекомендация ИИ-диспетчера", self.txt(adm.get(f"/requests/{rid}")))               # после назначения карточка исчезает

    def test_assign_validation_and_access(self):
        res, adm = self.resident(), self.admin(); rid = self.new_request(res)
        self.assertIn("Такого мастера нет", self.txt(adm.post(f"/admin/{rid}/assign", data=dict(master="Никто"), follow_redirects=True)))
        self.assertIsNone(self.sql("SELECT master FROM requests WHERE id=?", rid)[0][0])
        self.assertIn("/admin/login", res.post(f"/admin/{rid}/assign", data=dict(master=MASTER)).headers["Location"])
        self.assertIn("/admin/login", self.app.test_client().post(f"/admin/{rid}/assign", data=dict(master=MASTER)).headers["Location"])
        self.assertEqual(adm.post("/admin/99999/assign", data=dict(master=MASTER)).status_code, 404)
        done = self.sql("SELECT id FROM requests WHERE status='done' LIMIT 1")[0][0]
        self.assertIn("уже выполнена", self.txt(adm.post(f"/admin/{done}/assign", data=dict(master=MASTER), follow_redirects=True)))


class KpiTests(Base):
    def test_kpi_values(self):
        with self.app.app_context():
            k = data.kpi()
        self.assertEqual(k["total"], 24); self.assertEqual(k["done"], len(self.sql("SELECT 1 FROM requests WHERE status='done'")))
        self.assertTrue(0 <= k["ontime_pct"] <= 100); self.assertEqual(k["done_pct"], round(k["done"] / 24 * 100)); self.assertIsNone(k["avg_rating"])
        with data._connect() as con:                                                                      # одна заявка выполнена за 2 часа, другая за 10 суток при сроке 3
            con.execute("DELETE FROM requests WHERE id NOT IN (24, 23)")
            con.execute("UPDATE requests SET status='done', prio='mid', created_at=?, done_at=? WHERE id=24", ("2026-11-01T10:00:00", "2026-11-01T12:00:00"))
            con.execute("UPDATE requests SET status='done', prio='mid', created_at=?, done_at=? WHERE id=23", ("2026-11-01T10:00:00", "2026-11-11T10:00:00"))
        with self.app.app_context(): k = data.kpi()
        self.assertEqual((k["total"], k["done"], k["ontime_pct"], k["overdue"]), (2, 2, 50, 0))
        self.assertEqual(k["median_hours"], 240)

    def test_kpi_on_page(self):
        t = self.txt(self.resident().get("/analytics/")); self.assertIn("Показатели эффективности", t); self.assertIn("выполнено в срок", t); self.assertIn("просрочено сейчас", t)


class VisitCalendarTests(Base):
    def setup_visit(self, confirm=True):
        res = self.resident(); rid = self.new_request(res)
        with data._connect() as con: con.execute("UPDATE requests SET master=?, accepted_at='2026-11-20T10:00:00', status='work' WHERE id=?", (MASTER, rid))
        m = self.master(); m.post(f"/visits/propose/{rid}", data=dict(starts_at=self.when(days=1, hours=1), note="Принесу трубу, и ключ; позвоню"))
        vid = self.sql("SELECT id FROM visits")[0][0]
        if confirm: res.post(f"/visits/{vid}/respond/{rid}", data=dict(action="accept"))
        return res, m, rid, vid

    def test_admin_schedule_and_master_cabinet(self):
        res, m, rid, vid = self.setup_visit(); adm = self.admin()
        t = self.txt(adm.get("/admin/visits")); self.assertIn("График визитов мастеров", t); self.assertIn(MASTER, t); self.assertIn("Подтверждён", t); self.assertIn(f"{rid:04d}", t)
        self.assertIn(MASTER, self.txt(adm.get(f"/admin/visits?master={MASTER}"))); self.assertIn("Предстоящих визитов нет", self.txt(adm.get("/admin/visits?master=Серик Бейсенов")))
        self.assertIn("Ближайшие визиты", self.txt(m.get("/cabinet/"))); self.assertIn("В календарь", self.txt(m.get("/cabinet/")))
        self.assertIn("/admin/login", res.get("/admin/visits").headers["Location"])
        self.assertIn("График визитов", self.txt(adm.get("/")))                                              # пункт бокового меню

    def test_ics_file(self):
        res, m, rid, vid = self.setup_visit()
        r = res.get(f"/visits/{vid}.ics"); body = r.data.decode()
        self.assertEqual(r.status_code, 200); self.assertIn("text/calendar", r.headers["Content-Type"]); self.assertIn("attachment", r.headers["Content-Disposition"])
        for s in ("BEGIN:VCALENDAR", "BEGIN:VEVENT", "END:VCALENDAR", f"UID:visit-{vid}@smartyard.local", "SUMMARY:Визит мастера: Течёт кран в подвале", "LOCATION:"): self.assertIn(s, body)
        self.assertIn("Принесу трубу\\, и ключ\\; позвоню", body)                                              # запятые и точки с запятой экранированы
        self.assertIn("\r\n", body); self.assertEqual(m.get(f"/visits/{vid}.ics").status_code, 200); self.assertEqual(self.admin().get(f"/visits/{vid}.ics").status_code, 200)
        self.assertIn("В календарь", self.txt(res.get(f"/requests/{rid}")))

    def test_ics_permissions_and_state(self):
        res, m, rid, vid = self.setup_visit(confirm=False)
        self.assertIn("только подтверждённый", self.txt(res.get(f"/visits/{vid}.ics", follow_redirects=True)))
        res.post(f"/visits/{vid}/respond/{rid}", data=dict(action="accept")); other = self.resident("Борис", "b@mail.ru", "boris")
        with data._connect() as con: con.execute("UPDATE requests SET author_id=(SELECT id FROM users WHERE login='anna') WHERE id=?", (rid,))
        self.assertEqual(other.get(f"/visits/{vid}.ics").status_code, 403)
        self.assertEqual(self.app.test_client().get(f"/visits/{vid}.ics").status_code, 302); self.assertEqual(res.get("/visits/99999.ics").status_code, 404)


if __name__ == "__main__":
    unittest.main()
