"""Раздел «Умный дом» (демонстрационный режим): домофон, шлагбаум, лифты, камеры, городские камеры, телеметрия, уведомления.
python -m unittest tests.test_smart -v"""
import os
import re
import tempfile
import unittest
from datetime import datetime, timedelta

import data
import smart_data as sd
import smart_home
from app import create_app

PW = "Passw0rd1"
FETCH = {"X-Requested-With": "fetch"}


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

    def master(self):
        c = self.app.test_client(); c.post("/login", data=dict(ident="master1", password="Master123")); return c

    def admin(self):
        c = self.app.test_client(); c.post("/admin/login", data=dict(user="admin", password="admin123")); return c

    def sql(self, q, *p):
        with data._connect() as con: return con.execute(q, p).fetchall()

    def uid(self, login="anna"): return self.sql("SELECT id FROM users WHERE login=?", login)[0][0]

    def dev(self, kind, n=0): return self.sql("SELECT id FROM devices WHERE kind=? ORDER BY id", kind)[n][0]

    def notes(self, c, kind=None): return self.txt(c.get("/notifications/" + (f"?kind={kind}" if kind else "")))


class HubAndIntegrationTests(Base):
    def test_hub_cards_banner_and_nav(self):
        res = self.resident(); t = self.txt(res.get("/smart/"))
        for s in ("Умный домофон", "Видеонаблюдение", "Умный шлагбаум", "Умный лифт", "Телеметрия", "Городские камеры", "Демонстрационный режим", "имитируются"): self.assertIn(s, t)
        for ep in ("/smart/intercom", "/smart/cameras", "/smart/barrier", "/smart/elevators", "/smart/telemetry", "/smart/city"): self.assertIn(f'href="{ep}"', t)
        self.assertIn('href="/smart/"', self.txt(res.get("/")))                                              # пункт бокового меню
        self.assertIn("/login", self.app.test_client().get("/smart/").headers["Location"])
        self.assertEqual(self.admin().get("/smart/").status_code, 200)

    def test_quick_report_links_open_prefilled_request_form(self):
        res = self.resident(); t = self.txt(res.get("/smart/"))
        links = re.findall(r'href="(/requests/new\?[^"]+)"', t); self.assertGreaterEqual(len(links), 6)
        for cat in ("Домофон", "Лифты", "Видеонаблюдение", "Шлагбаум и парковка", "Освещение"):
            link = next(l.replace("&amp;", "&") for l in links if f"cat={cat.replace(' ', '+')}" in l or f"cat=%D0" in l and cat in __import__("urllib.parse").parse.unquote_plus(l))
            form = self.txt(res.get(link)); self.assertIn(f'<option selected>{cat}</option>', form)
        self.assertIn('value="Неисправность домофона"', self.txt(res.get(next(l.replace("&amp;", "&") for l in links if "%D0%94%D0%BE%D0%BC%D0%BE%D1%84%D0%BE%D0%BD" in l))))

    def test_report_goes_into_existing_request_system(self):
        res = self.resident(); adm = self.admin()
        res.post("/requests/new", data=dict(title="Неисправность шлагбаума", addr=self.sql("SELECT address FROM houses")[0][0], text="Шлагбаум не открывается по пульту жителя уже второй день",
                                            cat="Шлагбаум и парковка", prio="mid"), content_type="multipart/form-data")
        q = self.sql("SELECT cat,status,author_id FROM requests ORDER BY id DESC LIMIT 1")[0]; self.assertEqual((q[0], q[1], q[2]), ("Шлагбаум и парковка", "new", self.uid()))
        self.assertIn("Новая заявка", self.notes(adm, "request"))
        self.assertIn("Шлагбаум и парковка", self.txt(adm.get("/requests/?cat=Шлагбаум и парковка")))
        self.assertIn("Видеонаблюдение", self.txt(res.get("/requests/new")))

    def test_ai_knows_new_categories(self):
        from ai.models import Dispatcher
        d = Dispatcher().fit([])
        self.assertEqual(d.predict("Шлагбаум не закрывается после проезда машины")["category"], "Шлагбаум и парковка")
        self.assertEqual(d.predict("Камера на парковке не показывает изображение")["category"], "Видеонаблюдение")
        self.assertEqual(d.predict("Не работает домофон в подъезде")["category"], "Домофон")

    def test_demo_adapter_is_the_only_driver(self):
        a = smart_home.get_adapter(); self.assertTrue(a.is_demo); self.assertIn("демонстрационный", a.name); self.assertTrue(a.open_door()["simulated"])
        with self.assertRaises(NotImplementedError): smart_home.Adapter().open_door()

    def test_master_sees_hub_but_not_personal_features(self):
        m = self.master(); self.assertEqual(m.get("/smart/").status_code, 200)
        for url in ("/smart/intercom", "/smart/telemetry"): self.assertIn("Раздел для жителей", self.txt(m.get(url)))
        self.assertEqual(m.post("/smart/intercom/simulate", headers=FETCH).status_code, 403); self.assertEqual(m.post("/smart/barrier/set", data=dict(state="open")).status_code, 302)


class IntercomTests(Base):
    def test_call_flow_answer_and_open(self):
        res = self.resident(); uid = self.uid()
        self.assertIn("Нет входящих вызовов", self.txt(res.get("/smart/intercom"))); self.assertIsNone(res.get("/smart/intercom/state").get_json()["call"])
        j = res.post("/smart/intercom/simulate", headers=FETCH).get_json(); self.assertTrue(j["ok"]); self.assertEqual(j["call"]["status"], "ringing"); cid = j["call"]["id"]
        self.assertEqual(j["call"]["seconds_left"] <= 30, True); self.assertIn("Входящий вызов домофона", self.notes(res, "intercom"))
        self.assertFalse(res.post("/smart/intercom/simulate", headers=FETCH).get_json()["ok"])                     # второй вызов поверх первого не создаётся
        self.assertTrue(res.post(f"/smart/intercom/call/{cid}/answer", headers=FETCH).get_json()["ok"])
        self.assertEqual(res.get("/smart/intercom/state").get_json()["call"]["status"], "answered")
        self.assertFalse(res.post(f"/smart/intercom/call/{cid}/answer", headers=FETCH).get_json()["ok"])             # повторно принять нельзя
        j = res.post(f"/smart/intercom/call/{cid}/open", headers=FETCH).get_json(); self.assertTrue(j["ok"]); self.assertIsNone(j["call"])
        self.assertEqual(self.sql("SELECT status FROM intercom_calls WHERE id=?", cid)[0][0], "finished")
        self.assertEqual(self.sql("SELECT event, details FROM smart_log WHERE kind='door'")[0][:], ("open", "во время вызова"))
        self.assertIn("Дверь подъезда открыта", self.notes(res, "door"))
        t = self.txt(res.get("/smart/intercom")); self.assertIn("Завершён", t); self.assertIn("во время вызова", t)

    def test_decline_end_missed_and_standalone_open(self):
        res = self.resident(); uid = self.uid()
        cid = res.post("/smart/intercom/simulate", headers=FETCH).get_json()["call"]["id"]; res.post(f"/smart/intercom/call/{cid}/decline", headers=FETCH)
        self.assertEqual(self.sql("SELECT status FROM intercom_calls WHERE id=?", cid)[0][0], "declined")
        cid = res.post("/smart/intercom/simulate", headers=FETCH).get_json()["call"]["id"]; res.post(f"/smart/intercom/call/{cid}/answer", headers=FETCH); res.post(f"/smart/intercom/call/{cid}/end", headers=FETCH)
        self.assertEqual(self.sql("SELECT status FROM intercom_calls WHERE id=?", cid)[0][0], "finished")
        cid = res.post("/smart/intercom/simulate", headers=FETCH).get_json()["call"]["id"]
        with data._connect() as con: con.execute("UPDATE intercom_calls SET started_at=? WHERE id=?", ((datetime.now() - timedelta(seconds=45)).isoformat(timespec="seconds"), cid))
        self.assertIsNone(res.get("/smart/intercom/state").get_json()["call"])                                       # никто не принял — пропущен
        self.assertEqual(self.sql("SELECT status FROM intercom_calls WHERE id=?", cid)[0][0], "missed"); self.assertIn("Пропущенный вызов", self.notes(res, "intercom"))
        self.assertTrue(res.post("/smart/intercom/open", headers=FETCH).get_json()["ok"]); self.assertIn("кнопка в приложении", self.txt(res.get("/smart/intercom")))
        self.assertEqual(res.post("/smart/intercom/call/1/bogus", headers=FETCH).status_code, 404)

    def test_calls_are_private(self):
        a, b = self.resident(), self.resident("Борис", "b@mail.ru", "boris")
        cid = a.post("/smart/intercom/simulate", headers=FETCH).get_json()["call"]["id"]
        self.assertFalse(b.post(f"/smart/intercom/call/{cid}/answer", headers=FETCH).get_json()["ok"]); self.assertIsNone(b.get("/smart/intercom/state").get_json()["call"])
        self.assertEqual(self.sql("SELECT status FROM intercom_calls WHERE id=?", cid)[0][0], "ringing")

    def test_guest_codes(self):
        res = self.resident(); uid = self.uid()
        self.assertIn("Гостевых кодов нет", self.txt(res.get("/smart/intercom"))); self.assertIn("Вызовов ещё не было", self.txt(res.get("/smart/intercom")))
        t = self.txt(res.post("/smart/intercom/guest", data=dict(name="Курьер Алмас", hours=4), follow_redirects=True)); code = re.search(r"Гостевой код для «Курьер Алмас»: (\d{6})", t).group(1)
        self.assertIn(code, self.txt(res.get("/smart/intercom")))
        self.assertIn("Имя гостя", self.txt(res.post("/smart/intercom/guest", data=dict(name="Я", hours=4), follow_redirects=True)))
        self.assertIn("Выберите срок", self.txt(res.post("/smart/intercom/guest", data=dict(name="Гость", hours=5), follow_redirects=True)))
        t = self.txt(res.post("/smart/intercom/guest/check", data=dict(code=code), follow_redirects=True)); self.assertIn("код принят", t)
        self.assertIn("гость «Курьер Алмас» по коду", self.txt(res.get("/smart/intercom"))); self.assertIn("вошёл по коду", self.notes(res, "door"))
        self.assertIn("неверный", self.txt(res.post("/smart/intercom/guest/check", data=dict(code="000000"), follow_redirects=True)))
        pid = self.sql("SELECT id FROM guest_passes")[0][0]; res.post(f"/smart/intercom/guest/{pid}/revoke")
        self.assertIn("неверный", self.txt(res.post("/smart/intercom/guest/check", data=dict(code=code), follow_redirects=True)))                # отозванный код не работает
        for i in range(5): res.post("/smart/intercom/guest", data=dict(name=f"Гость {i}", hours=1))
        self.assertIn("Не больше 5", self.txt(res.post("/smart/intercom/guest", data=dict(name="Лишний", hours=1), follow_redirects=True)))
        with data._connect() as con: con.execute("UPDATE guest_passes SET valid_to=?", ((datetime.now() - timedelta(hours=1)).isoformat(timespec="seconds"),))
        self.assertIn("неверный", self.txt(res.post("/smart/intercom/guest/check", data=dict(code=self.sql("SELECT code FROM guest_passes WHERE active=1")[0][0]), follow_redirects=True)))   # просрочен


class BarrierTests(Base):
    def test_state_buttons_and_permissions(self):
        res, adm, m = self.resident(), self.admin(), self.master()
        t = self.txt(res.get("/smart/barrier")); self.assertIn("Закрыт", t); self.assertIn("Открыть шлагбаум", t)
        self.assertEqual(res.post("/smart/barrier/set", data=dict(state="open"), headers=FETCH).get_json()["state"], "open"); self.assertEqual(res.get("/smart/barrier/state").get_json()["state"], "open")
        self.assertEqual(adm.post("/smart/barrier/set", data=dict(state="closed"), headers=FETCH).get_json()["state"], "closed")
        self.assertEqual(m.post("/smart/barrier/set", data=dict(state="open"), headers=FETCH).status_code, 403); self.assertEqual(self.sql("SELECT state FROM devices WHERE kind='barrier'")[0][0], "closed")
        self.assertNotIn("Открыть шлагбаум", self.txt(m.get("/smart/barrier")))
        res.post("/smart/barrier/set", data=dict(state="open")); self.assertIn("Открыт вручную", self.txt(res.get("/smart/barrier")))

    def test_cars(self):
        res, other, adm = self.resident(), self.resident("Борис", "b@mail.ru", "boris"), self.admin()
        self.assertIn("Автомобилей пока нет", self.txt(res.get("/smart/barrier")))
        self.assertIn("123ABC01 добавлен", self.txt(res.post("/smart/barrier/cars", data=dict(plate="123 abc 01", model="Toyota Camry"), follow_redirects=True)))
        self.assertIn("добавлен", self.txt(res.post("/smart/barrier/cars", data=dict(plate="777АВС02", model=""), follow_redirects=True)))       # русские буквы приводятся к латинице
        self.assertEqual(self.sql("SELECT plate FROM cars ORDER BY id")[1][0], "777ABC02")
        for bad in ("12ABC01", "ABC12301", "123ABC1", "!!!"): self.assertIn("Номер в формате", self.txt(res.post("/smart/barrier/cars", data=dict(plate=bad), follow_redirects=True)), bad)
        self.assertIn("уже зарегистрирован", self.txt(other.post("/smart/barrier/cars", data=dict(plate="123ABC01"), follow_redirects=True)))
        res.post("/smart/barrier/cars", data=dict(plate="555DDD05")); self.assertIn("не больше 3", self.txt(res.post("/smart/barrier/cars", data=dict(plate="111EEE01"), follow_redirects=True)))
        cid = self.sql("SELECT id FROM cars WHERE plate='123ABC01'")[0][0]
        self.assertIn("не найден", self.txt(other.post(f"/smart/barrier/cars/{cid}/remove", follow_redirects=True)))                             # чужой автомобиль нельзя
        t = self.txt(adm.get("/smart/barrier")); self.assertIn("Анна Иванова", t); self.assertIn("123ABC01", t)                                  # админ видит все
        self.assertIn("удалён", self.txt(adm.post(f"/smart/barrier/cars/{cid}/remove", follow_redirects=True))); self.assertEqual(self.sql("SELECT COUNT(*) FROM cars")[0][0], 2)

    def test_simulated_passes_and_history(self):
        res, adm = self.resident(), self.admin(); res.post("/smart/barrier/cars", data=dict(plate="123ABC01", model="Toyota"))
        t = self.txt(res.post("/smart/barrier/simulate", data=dict(plate="123ABC01", direction="in"), follow_redirects=True)); self.assertIn("шлагбаум открыт на 10 с", t)
        self.assertEqual(res.get("/smart/barrier/state").get_json()["state"], "open"); self.assertIn("Въезд · Разрешён (житель)", self.txt(res.get("/smart/barrier")))
        with data._connect() as con: con.execute("UPDATE devices SET meta=? WHERE kind='barrier'", ('{"auto_close_at": "2000-01-01T00:00:00"}',))
        self.assertEqual(res.get("/smart/barrier/state").get_json()["state"], "closed"); self.assertIn("Закрылся автоматически", self.txt(res.get("/smart/barrier")))
        res.post("/smart/barrier/simulate", data=dict(plate="123ABC01", direction="out")); self.assertIn("Выезд · Разрешён", self.txt(res.get("/smart/barrier")))
        with data._connect() as con: con.execute("UPDATE devices SET meta=? WHERE kind='barrier'", ('{"auto_close_at": "2000-01-01T00:00:00"}',))
        self.assertEqual(res.get("/smart/barrier/state").get_json()["state"], "closed")
        t = self.txt(res.post("/smart/barrier/simulate", data=dict(plate="999ZZZ99", direction="in"), follow_redirects=True)); self.assertIn("въезд запрещён", t)
        self.assertEqual(res.get("/smart/barrier/state").get_json()["state"], "closed"); self.assertIn("Отказ", self.txt(adm.get("/smart/barrier")))
        self.assertIn("неизвестного автомобиля 999ZZZ99", self.notes(adm, "equipment")); self.assertIn("Введите номер", self.txt(res.post("/smart/barrier/simulate", data=dict(plate="bad"), follow_redirects=True)))
        self.assertIn("въезд автомобиля 123ABC01", self.notes(res, "equipment"))

    def test_guest_passes(self):
        res = self.resident(); self.assertIn("Гостевых пропусков нет", self.txt(res.get("/smart/barrier")))
        self.assertIn("Гостевой пропуск для 777AAA01", self.txt(res.post("/smart/barrier/guest", data=dict(name="Тётя Роза", plate="777AAA01", hours=24), follow_redirects=True)))
        self.assertIn("Номер в формате", self.txt(res.post("/smart/barrier/guest", data=dict(name="Роза", plate="x", hours=24), follow_redirects=True)))
        self.assertIn("гостевой пропуск", self.txt(res.post("/smart/barrier/simulate", data=dict(plate="777AAA01"), follow_redirects=True)))
        self.assertIn("Разрешён (гость)", self.txt(res.get("/smart/barrier")))
        pid = self.sql("SELECT id FROM guest_passes")[0][0]; res.post(f"/smart/barrier/guest/{pid}/revoke")
        self.assertIn("въезд запрещён", self.txt(res.post("/smart/barrier/simulate", data=dict(plate="777AAA01"), follow_redirects=True)))


class ElevatorTests(Base):
    def test_list_states_and_calls(self):
        res = self.resident(); t = self.txt(res.get("/smart/elevators"))
        self.assertEqual(t.count("Лифт №1"), 1); self.assertIn("Последнее ТО", t); self.assertIn("Вызвать лифт", t)
        ok = self.sql("SELECT id FROM devices WHERE kind='elevator' AND state='ok'")[0][0]; maint = self.sql("SELECT id FROM devices WHERE kind='elevator' AND state='maintenance'")[0][0]
        j = res.post(f"/smart/elevators/{ok}/call", data=dict(floor=5), headers=FETCH).get_json(); self.assertTrue(j["ok"]); self.assertTrue(8 <= j["eta"] <= 25)
        self.assertIn("этаж 5", self.txt(res.get("/smart/elevators")))
        r = res.post(f"/smart/elevators/{maint}/call", data=dict(floor=2), headers=FETCH); self.assertEqual(r.status_code, 409); self.assertIn("недоступен", r.get_json()["error"])
        self.assertEqual(res.post(f"/smart/elevators/{ok}/call", data=dict(floor=40), headers=FETCH).status_code, 409); self.assertEqual(res.post("/smart/elevators/99999/call", data=dict(floor=1), headers=FETCH).status_code, 409)

    def test_admin_fault_simulation_notifies_everyone(self):
        res, adm = self.resident(), self.admin(); other = self.resident("Борис", "b@mail.ru", "boris"); lid = self.sql("SELECT id FROM devices WHERE kind='elevator' AND state='ok'")[0][0]
        self.assertIn("жители уведомлены", self.txt(adm.post(f"/smart/elevators/{lid}/state", data=dict(state="fault"), follow_redirects=True)))
        for c in (res, other): self.assertIn("неисправен", self.notes(c, "elevator"))
        self.assertIn("неисправен", self.notes(adm, "equipment")); self.assertEqual(self.sql("SELECT state FROM devices WHERE id=?", lid)[0][0], "fault")
        t = self.txt(res.get("/smart/elevators")); self.assertIn("Неисправен", t); self.assertIn("Создать заявку", t); self.assertIn("%D0%9B%D0%B8%D1%84%D1%82%D1%8B", t)           # заявка в категории «Лифты»
        self.assertIn("fault", " ".join(r[0] for r in self.sql("SELECT event FROM smart_log WHERE kind='elevator'"))); self.assertIn("Изменено состояние лифта", self.txt(adm.get("/admin/audit")))
        self.assertIn("не изменилось", self.txt(adm.post(f"/smart/elevators/{lid}/state", data=dict(state="fault"), follow_redirects=True)))
        adm.post(f"/smart/elevators/{lid}/state", data=dict(state="ok")); self.assertIn("снова работает", self.notes(res, "elevator")); self.assertNotIn("Демо-управление", self.txt(res.get("/smart/elevators")))

    def test_state_change_only_for_admin(self):
        res = self.resident(); lid = self.dev("elevator")
        self.assertEqual(res.post(f"/smart/elevators/{lid}/state", data=dict(state="fault")).status_code, 302); self.assertEqual(self.sql("SELECT state FROM devices WHERE id=?", lid)[0][0], "ok")
        self.assertEqual(res.post(f"/smart/elevators/{lid}/state", data=dict(state="fault"), headers=FETCH).status_code, 403)


class CameraTests(Base):
    def test_zones_favorites_and_viewer(self):
        res = self.resident(); t = self.txt(res.get("/smart/cameras"))
        for z in ("двор", "подъезд", "парковка", "детская площадка"): self.assertIn(f">{z}</h2>", t)
        self.assertIn("Не в сети", t); self.assertNotIn("Избранное</h2>", t)
        cid = self.dev("camera"); self.assertTrue(res.post(f"/smart/camera/{cid}/fav", headers=FETCH).get_json()["fav"]); self.assertIn("⭐ Избранное", self.txt(res.get("/smart/cameras")))
        self.assertFalse(res.post(f"/smart/camera/{cid}/fav", headers=FETCH).get_json()["fav"]); self.assertNotIn("⭐ Избранное", self.txt(res.get("/smart/cameras")))
        t = self.txt(res.get(f"/smart/camera/{cid}"))
        for s in ("Live", "Архив", 'type="date"', 'id="speed"', 'type="range"', "Временная шкала", "ДЕМО", "программная имитация", "настоящих записей и трансляции здесь нет", "smartcam.js"): self.assertIn(s, t)
        self.assertIn('min="', t); self.assertEqual(res.get("/smart/camera/99999").status_code, 404); self.assertEqual(res.get(f"/smart/camera/{self.dev('elevator')}").status_code, 404)
        self.assertEqual(res.post(f"/smart/camera/{self.dev('elevator')}/fav", headers=FETCH).status_code, 404)

    def test_offline_and_admin_toggle(self):
        res, adm = self.resident(), self.admin(); off = self.sql("SELECT id FROM devices WHERE kind='camera' AND state='offline'")[0][0]; on = self.dev("camera")
        self.assertIn("не в сети", self.txt(res.get(f"/smart/camera/{off}"))); self.assertNotIn("Демо-управление", self.txt(res.get(f"/smart/camera/{on}")))
        self.assertIn("Имитировать отключение камеры", self.txt(adm.get(f"/smart/camera/{on}")))
        adm.post(f"/smart/camera/{on}/state", data=dict(state="offline")); self.assertEqual(self.sql("SELECT state FROM devices WHERE id=?", on)[0][0], "offline")
        self.assertIn("не в сети", self.notes(adm, "equipment")); self.assertEqual(res.post(f"/smart/camera/{on}/state", data=dict(state="online")).status_code, 302)
        self.assertEqual(self.sql("SELECT state FROM devices WHERE id=?", on)[0][0], "offline")

    def test_report_link_on_camera_page(self):
        res = self.resident(); t = self.txt(res.get(f"/smart/camera/{self.dev('camera')}")); self.assertIn("/requests/new?", t); self.assertIn("%D0%92%D0%B8%D0%B4%D0%B5%D0%BE%D0%BD%D0%B0%D0%B1%D0%BB%D1%8E%D0%B4%D0%B5%D0%BD%D0%B8%D0%B5", t)


class CityTests(Base):
    def test_filters_cards_and_demo_notice(self):
        res = self.resident(); t = self.txt(res.get("/smart/city"))
        self.assertIn("Городская система не подключена", t); self.assertEqual(t.count('class="card camcard"'), 8)
        for d in ("Есиль", "Сарыарка", "Алматы", "Байконур"): self.assertRegex(t, rf"<option\s*>{d}</option>")
        t = self.txt(res.get("/smart/city?district=Есиль")); self.assertEqual(t.count('class="card camcard"'), 2); self.assertIn("📍 Есиль", t); self.assertNotIn("📍 Сарыарка", t)
        t = self.txt(res.get("/smart/city?district=Сарыарка&street=ул. Бейбитшилик")); self.assertEqual(t.count('class="card camcard"'), 1)
        self.assertEqual(self.txt(res.get("/smart/city?district=Нет такого")).count('class="card camcard"'), 8)                  # неизвестный район игнорируется
        self.assertEqual(self.txt(res.get("/smart/city?district=Есиль&street=ул. Бейбитшилик")).count('class="card camcard"'), 2)

    def test_city_viewer_and_favorite(self):
        res = self.resident(); cid = self.dev("city_camera"); t = self.txt(res.get(f"/smart/camera/{cid}"))
        self.assertIn("не реальная городская камера", t); self.assertIn("Городские камеры", t); self.assertTrue(res.post(f"/smart/camera/{cid}/fav", headers=FETCH).get_json()["fav"])
        self.assertIn("★", self.txt(res.get("/smart/city")))


class TelemetryTests(Base):
    def test_demo_data_summary_and_charts(self):
        res = self.resident(); uid = self.uid(); t = self.txt(res.get("/smart/telemetry"))
        self.assertIn("Счётчики не подключены", t)
        for s in ("Холодная вода", "Горячая вода", "Электроэнергия", "Отопление", "Показание счётчика"): self.assertIn(s, t)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM telemetry_readings WHERE user_id=?", uid)[0][0], 62 * 4)
        self.assertEqual(self.txt(res.get("/smart/telemetry?period=week")).count("<rect"), 7); self.assertEqual(self.txt(res.get("/smart/telemetry?period=month")).count("<rect"), 30)
        self.assertIn("норма в сутки", t); self.assertIn("История потребления", t)
        before = self.sql("SELECT day, value FROM telemetry_readings WHERE user_id=? AND kind='cold' ORDER BY day", uid); res.get("/smart/telemetry"); self.assertEqual(before, self.sql("SELECT day, value FROM telemetry_readings WHERE user_id=? AND kind='cold' ORDER BY day", uid))
        other = self.resident("Борис", "b@mail.ru", "boris"); other.get("/smart/telemetry")
        self.assertNotEqual(before, self.sql("SELECT day, value FROM telemetry_readings WHERE user_id=? AND kind='cold' ORDER BY day", self.uid("boris")))       # у каждого жителя свои данные
        self.assertIn("Электроэнергия", self.txt(res.get("/smart/telemetry?kind=electric"))); self.assertIn("Холодная вода", self.txt(res.get("/smart/telemetry?kind=bogus")))

    def test_limits_and_alerts(self):
        res = self.resident(); res.get("/smart/telemetry")
        self.assertIn("Лимит сохранён", self.txt(res.post("/smart/telemetry/limit", data=dict(kind="cold", monthly="8,5"), follow_redirects=True))); self.assertEqual(sd.KINDS["cold"][4], 6.0)
        self.assertEqual(self.sql("SELECT monthly FROM telemetry_limits")[0][0], 8.5)
        for bad in ("0", "-3", "abc", ""): self.assertIn("больше нуля", self.txt(res.post("/smart/telemetry/limit", data=dict(kind="cold", monthly=bad), follow_redirects=True)), bad)
        self.assertIn("Неизвестный ресурс", self.txt(res.post("/smart/telemetry/limit", data=dict(kind="gas", monthly="5"), follow_redirects=True)))
        self.assertIn("Лимит сохранён", self.txt(res.post("/smart/telemetry/limit", data=dict(kind="hot", monthly="100"), follow_redirects=True)))
        self.assertNotIn("Превышен", self.notes(res, "utilities"))
        t = self.txt(res.post("/smart/telemetry/spike", data=dict(kind="electric"), follow_redirects=True)); self.assertIn("Приближаетесь к лимиту", t); self.assertIn("Близко к лимиту", t)
        t = self.txt(res.post("/smart/telemetry/spike", data=dict(kind="electric"), follow_redirects=True)); self.assertIn("Превышен месячный лимит", t); self.assertIn("Превышение", t)
        n = self.notes(res, "utilities"); self.assertEqual(n.count("Приближаетесь к лимиту"), 1); self.assertEqual(n.count("Превышен месячный лимит"), 1)
        res.get("/smart/telemetry"); res.get("/smart/telemetry"); n = self.notes(res, "utilities"); self.assertEqual(n.count("Превышен месячный лимит"), 1)       # повторно не рассылается
        self.assertIn("Внимание: 1", self.txt(res.get("/smart/")))

    def test_only_residents(self):
        for c in (self.admin(), self.master()): self.assertIn("Раздел для жителей", self.txt(c.get("/smart/telemetry"))); self.assertEqual(c.post("/smart/telemetry/spike", data=dict(kind="cold")).status_code, 302)


class NotificationCenterTests(Base):
    def test_smart_events_in_center_and_hub(self):
        res, adm = self.resident(), self.admin()
        res.post("/smart/intercom/simulate", headers=FETCH); res.post("/smart/intercom/open", headers=FETCH)
        adm.post(f"/smart/elevators/{self.dev('elevator')}/state", data=dict(state="fault")); res.post("/smart/telemetry/spike", data=dict(kind="cold")); res.post("/smart/telemetry/spike", data=dict(kind="cold"))
        t = self.notes(res)
        for chip in ("📞 Домофон", "🚪 Дверь", "🛗 Лифт", "💧 Ресурсы"): self.assertIn(chip, t)
        self.assertIn("Входящий вызов домофона", self.notes(res, "intercom")); self.assertNotIn("Лифт", self.notes(res, "intercom").split("Все (")[0])
        hub = self.txt(res.get("/smart/")); self.assertIn("Последние события", hub); self.assertIn("Входящий вызов домофона", hub)
        self.assertIn("🔧 Оборудование", self.notes(adm))
        # изменение статуса заявки остаётся в разделе «Заявки»
        self.assertNotIn("Статус заявки", self.notes(res, "elevator"))

    def test_responsive_css(self):
        r = self.app.test_client().get("/static/style.css"); css = r.get_data(as_text=True); r.close()
        self.assertIn("repeat(auto-fit,minmax(260px,1fr))", css); self.assertIn("@media (max-width:760px)", css); self.assertIn("aspect-ratio:16/9", css)


if __name__ == "__main__":
    unittest.main()
