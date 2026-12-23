"""Фильтры заявок, дубликаты (ИИ), фото, правка и отзыв своей заявки.  python -m unittest tests.test_requests_extra -v"""
import io
import os
import tempfile
import unittest

import data
from app import create_app

PW = "Passw0rd1"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 200
JPG = b"\xff\xd8\xff\xe0" + b"0" * 200


class Base(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db"); os.close(fd)
        data.DB_PATH = self.path
        self.app = create_app(); self.app.config["TESTING"] = True; self.app.config["CSRF_ENABLED"] = False
        with data._connect() as con: self.addr = con.execute("SELECT address FROM houses LIMIT 1").fetchone()[0]
        self.up = os.path.join(os.path.dirname(self.path), "uploads")

    def tearDown(self):
        os.remove(self.path)
        if os.path.isdir(self.up):
            for n in os.listdir(self.up): os.remove(os.path.join(self.up, n))
            os.rmdir(self.up)

    def txt(self, r): return r.get_data(as_text=True)

    def resident(self, name="Анна Иванова", email="anna@mail.ru", login="anna"):
        c = self.app.test_client(); c.post("/register", data=dict(full_name=name, email=email, login=login, password=PW, password2=PW)); return c

    def form(self, **kw):
        return dict(dict(title="Мигает лампа на лестнице", addr=self.addr, text="Лампа на третьем этаже мигает и гудит уже неделю", cat="Освещение", prio="mid"), **kw)

    def submit(self, c, photo=None, **kw):
        d = self.form(**kw)
        if photo: d["photo"] = photo
        return c.post("/requests/new", data=d, content_type="multipart/form-data", follow_redirects=True)

    def last_id(self):
        with data._connect() as con: return con.execute("SELECT MAX(id) FROM requests").fetchone()[0]


class FilterTests(Base):
    def test_filters(self):
        c = self.resident()
        t = self.txt(c.get("/requests/?cat=Сантехника"))
        self.assertIn("Протечка в подвале", t); self.assertNotIn("Ремонт качелей", t)
        self.assertIn("selected>Сантехника", t)
        t = self.txt(c.get("/requests/?prio=high")); self.assertIn("Протечка в подвале", t); self.assertNotIn('class="dot mid"', t); self.assertNotIn('class="dot low"', t)
        t = self.txt(c.get("/requests/?master=none")); self.assertIn("Не назначен", t); self.assertNotIn("Алексей Иванов</td>", t)
        t = self.txt(c.get("/requests/?master=Алексей Иванов")); self.assertIn("Алексей Иванов", t)
        t = self.txt(c.get("/requests/?cat=Сантехника&prio=high&status=work&page=1")); self.assertIn("Сбросить", t)
        self.assertIn("cat=%D0%A1%D0%B0%D0%BD%D1%82%D0%B5%D1%85%D0%BD%D0%B8%D0%BA%D0%B0", t)       # фильтр сохраняется в ссылках вкладок
        self.assertEqual(self.app.test_client().get("/requests/?cat=x").status_code, 302)
        with self.app.app_context():
            items, found = data.list_requests(cat="Сантехника", prio="high"); self.assertTrue(found and all(r["cat"] == "Сантехника" for r in items))


class DuplicateTests(Base):
    def test_ai_warns_about_similar_open_request(self):
        c = self.resident(); self.assertIn("принята", self.txt(self.submit(c)))
        r = self.submit(c); t = self.txt(r)
        self.assertIn("Похожие заявки по этому адресу уже есть", t); self.assertIn("Всё равно отправить", t); self.assertEqual(self.last_id(), 25)
        self.assertIn("принята", self.txt(self.submit(c, force="1"))); self.assertEqual(self.last_id(), 26)
        self.assertIn("принята", self.txt(self.submit(c, title="Течёт кран в подвале", text="Из крана в подвале капает вода круглые сутки", cat="Сантехника")))   # другая проблема
        with data._connect() as con: con.execute("UPDATE requests SET status='done' WHERE id IN (25,26)")
        self.assertIn("принята", self.txt(self.submit(c)))                                        # выполненные заявки дубликатами не считаются
        self.assertIn("принята", self.txt(self.submit(c, addr=self._other_addr())))               # другой адрес — не дубликат

    def _other_addr(self):
        with data._connect() as con: return con.execute("SELECT address FROM houses WHERE address!=? LIMIT 1", (self.addr,)).fetchone()[0]


class PhotoTests(Base):
    def test_photo_upload_and_access(self):
        c = self.resident()
        t = self.txt(self.submit(c, photo=(io.BytesIO(PNG), "problem.png"))); self.assertIn("принята", t)
        rid = self.last_id()
        with data._connect() as con: name = con.execute("SELECT photo FROM requests WHERE id=?", (rid,)).fetchone()[0]
        self.assertRegex(name, rf"^{rid}_[0-9a-f]{{12}}\.png$"); self.assertIn(f"/requests/photo/{name}", t)
        r = c.get(f"/requests/photo/{name}"); self.assertEqual(r.status_code, 200); self.assertEqual(r.data, PNG); self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(self.app.test_client().get(f"/requests/photo/{name}").status_code, 302)                 # без входа нельзя
        for bad in ("../../etc/passwd", "..%2Fsecret.db", "1_abc.png", "x.png"): self.assertEqual(c.get(f"/requests/photo/{bad}").status_code, 404)
        r2 = self.submit(c, photo=(io.BytesIO(JPG), "p.jpg"), title="Течёт кран в подвале", text="Из крана в подвале капает вода круглые сутки", cat="Сантехника")
        with data._connect() as con: self.assertTrue(con.execute("SELECT photo FROM requests ORDER BY id DESC LIMIT 1").fetchone()[0].endswith(".jpg"))

    def test_photo_validation(self):
        c = self.resident()
        self.assertIn("PNG или JPEG", self.txt(self.submit(c, photo=(io.BytesIO(b"GIF89a" + b"0" * 50), "p.png"))))     # расширение не обманет проверку
        self.assertIn("PNG или JPEG", self.txt(self.submit(c, photo=(io.BytesIO(b"<script>alert(1)</script>"), "p.jpg"))))
        self.assertIn("слишком большое", self.txt(self.submit(c, photo=(io.BytesIO(PNG + b"0" * (3 * 1024 * 1024)), "big.png"))))
        self.assertEqual(self.last_id(), 24); self.assertFalse(os.path.isdir(self.up) and os.listdir(self.up))


class OwnRequestTests(Base):
    def test_edit_and_withdraw_own_request(self):
        a, b = self.resident(), self.resident("Борис", "b@mail.ru", "boris")
        self.submit(a, photo=(io.BytesIO(PNG), "p.png")); rid = self.last_id()
        t = self.txt(a.get(f"/requests/{rid}")); self.assertIn("Редактировать", t); self.assertIn("Отозвать заявку", t)
        self.assertNotIn("Отозвать заявку", self.txt(b.get(f"/requests/{rid}")))
        self.assertIn("Лампа на третьем этаже", self.txt(a.get(f"/requests/{rid}/edit")))
        r = a.post(f"/requests/{rid}/edit", data=self.form(title="Не работает светильник в подъезде", cat="Освещение", prio="high"), follow_redirects=True)
        self.assertIn("обновлена", self.txt(r)); self.assertIn("Не работает светильник", self.txt(r))
        with data._connect() as con:
            q = con.execute("SELECT prio,photo FROM requests WHERE id=?", (rid,)).fetchone(); h = [x[0] for x in con.execute("SELECT text FROM history WHERE request_id=?", (rid,))]
        self.assertEqual(q["prio"], "high"); self.assertTrue(q["photo"]); self.assertIn("Заявка отредактирована автором", h)
        self.assertIn("не короче 10", self.txt(a.post(f"/requests/{rid}/edit", data=self.form(text="мало"))))
        self.assertIn("только свою новую", self.txt(b.post(f"/requests/{rid}/edit", data=self.form(), follow_redirects=True)))      # чужую нельзя
        self.assertIn("только свою новую", self.txt(b.post(f"/requests/{rid}/withdraw", follow_redirects=True)))
        photo = os.path.join(self.up, q["photo"]); self.assertTrue(os.path.exists(photo))
        r = a.post(f"/requests/{rid}/withdraw", follow_redirects=True); self.assertIn("отозвана", self.txt(r))
        with data._connect() as con: self.assertIsNone(con.execute("SELECT 1 FROM requests WHERE id=?", (rid,)).fetchone())
        self.assertFalse(os.path.exists(photo))                                                                         # фото удалено вместе с заявкой

    def test_cannot_edit_after_master_assigned(self):
        a = self.resident(); self.submit(a); rid = self.last_id()
        with data._connect() as con: con.execute("UPDATE requests SET master='Алексей Иванов' WHERE id=?", (rid,))
        self.assertNotIn("Отозвать заявку", self.txt(a.get(f"/requests/{rid}")))
        self.assertIn("только свою новую", self.txt(a.post(f"/requests/{rid}/withdraw", follow_redirects=True)))
        self.assertIn("только свою новую", self.txt(a.get(f"/requests/{rid}/edit", follow_redirects=True)))
        with data._connect() as con: self.assertIsNotNone(con.execute("SELECT 1 FROM requests WHERE id=?", (rid,)).fetchone())


class ExportAndAiTests(Base):
    def test_csv_export_admin_only(self):
        res = self.resident()
        self.assertEqual(res.get("/analytics/export.csv").status_code, 403)
        self.assertNotIn("Экспорт в Excel", self.txt(res.get("/analytics/")))
        a = self.app.test_client(); a.post("/admin/login", data=dict(user="admin", password="admin123"))
        self.assertIn("Экспорт в Excel", self.txt(a.get("/analytics/")))
        r = a.get("/analytics/export.csv"); body = r.data.decode("utf-8-sig")
        self.assertEqual(r.status_code, 200); self.assertTrue(r.data.startswith(b"\xef\xbb\xbf")); self.assertIn("attachment", r.headers["Content-Disposition"])
        lines = body.strip().splitlines(); self.assertEqual(lines[0], "№;Обращение;Категория;Адрес;Мастер;Статус;Приоритет;Создана;Автор")
        self.assertEqual(len(lines), 25); self.assertTrue(any("Протечка в подвале" in l for l in lines))

    def test_confusions_in_ai_report(self):
        from ai import evaluation
        sets, _ = evaluation.dispatcher_report(self.path)
        hard = sets[-1]; self.assertIn("confusions", hard)
        self.assertTrue(all(len(c) == 3 and c[0] != c[1] and c[2] >= 1 for c in hard["confusions"]))
        self.assertLessEqual(len(hard["confusions"]), 5)


if __name__ == "__main__":
    unittest.main()
