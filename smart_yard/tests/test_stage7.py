"""Сортировка, дома, история оценок, экспорт.  python -m unittest tests.test_stage7 -v"""
import io
import unittest
from unittest import mock

import data
import export
from tests.test_requests_extra import Base


class Stage7(Base):
    def admin(self):
        c = self.app.test_client()
        with c.session_transaction() as s: s["admin"] = True
        return c

    def sql(self, q, *p):
        with data._connect() as con: return con.execute(q, p).fetchall()

    def test_sort(self):
        with self.app.app_context():
            order = [r["prio"] for r in data.list_requests(sort="prio", limit=1000)[0]]
            old = [r["id"] for r in data.list_requests(sort="old", limit=1000)[0]]
            new = [r["id"] for r in data.list_requests(sort="new", limit=1000)[0]]
        self.assertEqual(order, sorted(order, key=["high", "mid", "low"].index))
        self.assertEqual(old, new[::-1])
        self.assertEqual(self.admin().get("/requests/?sort=;drop").status_code, 200)

    def test_house_edit_and_delete(self):
        c = self.admin(); hid = self.sql("SELECT id FROM houses WHERE address=?", self.addr)[0][0]
        n = self.sql("SELECT COUNT(*) FROM requests WHERE addr=?", self.addr)[0][0]
        c.post(f"/houses/{hid}/edit", data=dict(address="Новая, 1", apartments=10, entrances=1))
        self.assertEqual(self.sql("SELECT COUNT(*) FROM requests WHERE addr='Новая, 1'")[0][0], n)
        with data._connect() as con: con.execute("UPDATE requests SET status='new' WHERE id=(SELECT MIN(id) FROM requests)"); con.execute("UPDATE requests SET addr='Новая, 1' WHERE id=(SELECT MIN(id) FROM requests)")
        c.post(f"/houses/{hid}/delete")
        self.assertTrue(self.sql("SELECT 1 FROM houses WHERE id=?", hid))
        with data._connect() as con: con.execute("UPDATE requests SET status='done' WHERE addr='Новая, 1'")
        c.post(f"/houses/{hid}/delete")
        self.assertFalse(self.sql("SELECT 1 FROM houses WHERE id=?", hid))

    def test_house_admin_only(self):
        r = self.resident().post("/houses/1/delete")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(self.sql("SELECT 1 FROM houses WHERE id=1"))

    def test_history_search(self):
        c = self.admin(); c.post("/expert/demo"); c.post("/expert/calc")
        self.assertNotIn("Ничего не найдено", self.txt(c.get("/expert/history")))
        self.assertIn("Ничего не найдено", self.txt(c.get("/expert/history?q=zzzz")))
        self.assertIn("Ничего не найдено", self.txt(c.get("/expert/history?date_to=2000-01-01")))

    def test_export_formats(self):
        c = self.admin(); c.post("/expert/demo"); c.post("/expert/calc")
        for kind in export.KINDS:
            self.assertEqual(c.get(f"/export/?kind={kind}").status_code, 200)
            for fmt in export.FORMATS:
                r = c.get(f"/export/download?kind={kind}&fmt={fmt}")
                self.assertEqual(r.status_code, 200)
                self.assertGreater(len(r.data), 100)
                if fmt != "csv": self.assertEqual(r.data[:2], b"PK")
        self.assertEqual(self.resident().get("/export/").status_code, 302)

    def test_formula_is_escaped(self):
        self.assertEqual(export._safe("=1+1"), "'=1+1")

    def test_send_report(self):
        c = self.admin()
        post = lambda email: self.txt(c.post("/export/send", data=dict(kind="requests", fmt="csv", email=email), follow_redirects=True))
        self.assertIn("корректную почту", post("abc"))
        with mock.patch("mailer.configured", return_value=False): self.assertIn("не отправлено", post("a@b.kz"))
        with mock.patch("mailer.configured", return_value=True), mock.patch("mailer.send_file") as send:
            self.assertIn("Отчёт отправлен", post("a@b.kz")); send.assert_called_once()
        with mock.patch("mailer.configured", return_value=True), mock.patch("mailer.send_file", side_effect=OSError):
            self.assertIn("Не удалось", post("a@b.kz"))


class Charts(Base):
    def test_analytics_and_expert_charts(self):
        c = self.resident()
        t = self.txt(c.get("/analytics/"))
        self.assertGreaterEqual(t.count("<svg"), 5)
        with c.session_transaction() as s: s["admin"] = True
        c.post("/expert/demo"); c.post("/expert/calc")
        self.assertGreaterEqual(self.txt(c.get("/expert/history/1")).count("<svg"), 2)

    def test_empty_and_single(self):
        import charts
        self.assertIn("Данных пока нет", charts.donut([]))
        self.assertIn("<circle", charts.donut([("a", 3)]))
        self.assertIn("&lt;b&gt;", charts.columns([("<b>", 1)]))

    def test_week_counter_is_real(self):
        with self.app.app_context():
            before = data.stats()["week"]
        c = self.resident(); self.submit(c)
        with self.app.app_context():
            self.assertEqual(data.stats()["week"], before + 1)


if __name__ == "__main__":
    unittest.main()
