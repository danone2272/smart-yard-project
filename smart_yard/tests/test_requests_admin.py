"""Подача заявки жителем, переписки для админа, боковое меню инструментов.  python -m unittest tests.test_requests_admin -v"""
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
            self.addr = con.execute("SELECT address FROM houses LIMIT 1").fetchone()[0]
            self.mlogin = con.execute("SELECT login FROM users WHERE master_name=?", (MASTER,)).fetchone()[0]

    def tearDown(self):
        try: os.remove(self.path)
        except OSError: pass

    def txt(self, r): return r.get_data(as_text=True)

    def resident(self, name="Анна Иванова", email="anna@mail.ru", login="anna"):
        c = self.app.test_client()
        c.post("/register", data=dict(full_name=name, email=email, login=login, password=PW, password2=PW)); return c

    def master(self):
        with data._connect() as con: con.execute("UPDATE users SET must_change=0")   # в тестах временный пароль уже сменён
        c = self.app.test_client(); c.post("/login", data=dict(ident=self.mlogin, password="Master123")); return c

    def admin(self):
        c = self.app.test_client(); c.post("/admin/login", data=dict(user="admin", password="admin123")); return c

    def form(self, **kw):
        return dict(dict(title="Мигает лампа на лестнице", addr=self.addr, text="Лампа на третьем этаже мигает и гудит уже неделю",
                         cat="Освещение", prio="mid"), **kw)

    def uid(self, login):
        with data._connect() as con: return con.execute("SELECT id FROM users WHERE login=?", (login,)).fetchone()[0]


class ResidentRequestTests(Base):
    def test_resident_submits_request(self):
        c = self.resident()
        self.assertIn("Подать заявку", self.txt(c.get("/requests/new")))
        r = c.post("/requests/new", data=self.form(), follow_redirects=True)
        self.assertIn("принята", self.txt(r)); self.assertIn("Мигает лампа", self.txt(r))
        with data._connect() as con:
            q = con.execute("SELECT * FROM requests ORDER BY id DESC LIMIT 1").fetchone()
            h = [x[0] for x in con.execute("SELECT text FROM history WHERE request_id=?", (q["id"],))]
        self.assertEqual((q["status"], q["cat"], q["prio"], q["master"]), ("new", "Освещение", "mid", None))
        self.assertEqual(q["author_id"], self.uid("anna")); self.assertIn("Анна Иванова", q["author"]); self.assertIn("Заявка создана", h)
        self.assertIn("Мигает лампа", self.txt(c.get("/profile"))); self.assertIn("Мои заявки", self.txt(c.get("/profile")))

    def test_ai_determines_category_and_priority(self):
        c = self.resident()
        r = c.post("/requests/new", data=self.form(title="Прорвало трубу в подвале", text="Вода хлещет, весь подвал затопило", cat="auto", prio="auto"), follow_redirects=True)
        self.assertIn("ИИ определил", self.txt(r)); self.assertIn("Сантехника", self.txt(r))
        with data._connect() as con:
            q = con.execute("SELECT cat,prio FROM requests ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual((q["cat"], q["prio"]), ("Сантехника", "high"))

    def test_validation(self):
        c = self.resident()
        def post(**kw): return self.txt(c.post("/requests/new", data=self.form(**kw)))
        self.assertIn("от 5 до 120", post(title="ой")); self.assertIn("Выберите адрес", post(addr="Выдуманная, 1"))
        self.assertIn("не короче 10", post(text="мало")); self.assertIn("Выберите категорию", post(cat="Космос"))
        self.assertIn("Выберите срочность", post(prio="zzz"))
        with data._connect() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM requests WHERE author_id IS NOT NULL").fetchone()[0], 0)

    def test_who_can_submit_and_buttons(self):
        anon = self.app.test_client(); self.assertIn("/login", anon.get("/requests/new").headers["Location"])
        m = self.master(); r = m.get("/requests/new", follow_redirects=True); self.assertIn("Заявки подают жители", self.txt(r))
        self.assertEqual(m.post("/requests/new", data=self.form()).status_code, 302)
        a = self.admin(); self.assertIn("/admin/new", a.get("/requests/new").headers["Location"])
        self.assertIn("Подать заявку", self.txt(self.resident().get("/requests/"))); self.assertNotIn("Создать заявку", self.txt(self.resident().get("/requests/")))
        self.assertIn("Создать заявку", self.txt(a.get("/requests/"))); self.assertNotIn("Подать заявку", self.txt(m.get("/requests/")))

    def test_chat_only_for_request_author(self):
        a, b, m, adm = self.resident(), self.resident("Борис", "b@mail.ru", "boris"), self.master(), self.admin()
        a.post("/requests/new", data=self.form())
        with data._connect() as con: rid = con.execute("SELECT MAX(id) FROM requests").fetchone()[0]
        adm.post(f"/admin/{rid}/edit", data=dict(title="Мигает лампа на лестнице", cat="Освещение", addr=self.addr, master=MASTER, status="new", prio="mid", due="—", text="x"))
        m.post(f"/cabinet/accept/{rid}")
        self.assertIn("Чат с мастером", self.txt(a.get(f"/requests/{rid}")))
        self.assertNotIn("💬 Чат с мастером", self.txt(b.get(f"/requests/{rid}"))); self.assertIn("подавшему заявку", self.txt(b.get(f"/requests/{rid}")))
        self.assertEqual(b.get(f"/chat/{rid}").status_code, 403)
        self.assertEqual(b.post(f"/chat/{rid}/send", data=dict(text="я чужой")).status_code, 403)
        self.assertEqual(a.get(f"/chat/{rid}").status_code, 200)
        self.assertIn("Написать жителю", self.txt(m.get("/cabinet/")))                    # мастер может начать диалог первым
        auid = self.uid("anna")
        self.assertTrue(m.post(f"/chat/{rid}/send", data={"text": "Здравствуйте, подъеду сегодня", "with": auid}, headers={"X-Requested-With": "fetch"}).get_json()["ok"])
        self.assertEqual(a.get(f"/chat/{rid}/poll?after=0").get_json()["messages"][0]["text"], "Здравствуйте, подъеду сегодня")


class AdminChatsTests(Base):
    def conversation(self):
        a, m = self.resident(), self.master()
        a.post("/requests/new", data=self.form())
        with data._connect() as con: rid = con.execute("SELECT MAX(id) FROM requests").fetchone()[0]
        with data._connect() as con: con.execute("UPDATE requests SET master=?, accepted_at='2026-11-20T10:00:00', status='work' WHERE id=?", (MASTER, rid))
        a.post(f"/chat/{rid}/send", data=dict(text="Когда приедете?"), headers={"X-Requested-With": "fetch"})
        m.post(f"/chat/{rid}/send", data={"text": "Завтра утром", "with": self.uid("anna")}, headers={"X-Requested-With": "fetch"})
        return rid, a, m

    def test_admin_reads_conversations(self):
        rid, a, m = self.conversation(); adm = self.admin(); auid = self.uid("anna")
        t = self.txt(adm.get("/admin/chats")); self.assertIn("Анна Иванова", t); self.assertIn(MASTER, t); self.assertIn("Завтра утром", t)
        t = self.txt(adm.get(f"/admin/chats/{rid}/{auid}"))
        self.assertIn("Когда приедете?", t); self.assertIn("Завтра утром", t); self.assertIn("мастер", t); self.assertIn("Только просмотр", t)
        self.assertNotIn("<form", t.split('class="card chatbox"')[1])                      # писать админ не может
        self.assertIn("/admin/chats", adm.get(f"/chat/{rid}").headers["Location"])
        self.assertEqual(adm.post(f"/chat/{rid}/send", data=dict(text="вмешиваюсь")).status_code, 403)
        with data._connect() as con:                                                       # просмотр админом не помечает сообщения прочитанными
            self.assertEqual(con.execute("SELECT COUNT(*) FROM chat_messages WHERE read=0").fetchone()[0], 2)
        self.assertEqual(adm.get(f"/admin/chats/{rid}/99999").status_code, 404)

    def test_admin_chats_access_control(self):
        rid, a, m = self.conversation(); auid = self.uid("anna")
        for c in (a, m, self.app.test_client()):
            self.assertEqual(c.get("/admin/chats").status_code, 302); self.assertIn("/admin/login", c.get("/admin/chats").headers["Location"])
            self.assertEqual(c.get(f"/admin/chats/{rid}/{auid}").status_code, 302)

    def test_empty_admin_chats(self):
        self.assertIn("Переписок пока нет", self.txt(self.admin().get("/admin/chats")))

    def test_sidebar_tools_for_admin_only(self):
        adm, res, m = self.admin(), self.resident(), self.master()
        t = self.txt(adm.get("/")); self.assertIn("ИНСТРУМЕНТЫ", t); self.assertIn('href="/app/ai"', t); self.assertIn('href="/app/db"', t)
        self.assertIn("Переписки", t); self.assertIn('data-admin="1"', t)
        for c in (res, m):
            t = self.txt(c.get("/")); self.assertNotIn("ИНСТРУМЕНТЫ", t); self.assertNotIn("/app/ai", t); self.assertIn('data-admin=""', t)
        self.assertIn("отдельным окном", self.txt(adm.get("/app/ai"))); self.assertEqual(adm.get("/app/zzz").status_code, 404)
        self.assertEqual(self.app.test_client().get("/app/ai").status_code, 302)

    def test_back_button_in_page_header(self):
        self.assertIn('history.back()', self.txt(self.resident().get("/")))


if __name__ == "__main__":
    unittest.main()
