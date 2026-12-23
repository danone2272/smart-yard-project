import os
import re
import secrets
from math import ceil
from flask import Blueprint, render_template, request, abort, session, redirect, url_for, flash, send_from_directory
import data
from data import (list_requests, get_request, get_master, stats, list_reviews, has_review, list_reports, chat_open, is_resident,
                  create_request, get_user, list_houses, my_requests, requests_for_training, open_requests_at, set_photo,
                  update_own_request, delete_request, master_names, history_hours, list_visits, CATEGORIES, STATUS, PRIORITY)

bp = Blueprint("requests", __name__, url_prefix="/requests")
PER = 6
PHOTO_MAX = 3 * 1024 * 1024
PHOTO_RE = re.compile(r"^\d+_[0-9a-f]{12}\.(png|jpg)$")


def upload_dir():
    return os.path.join(os.path.dirname(os.path.abspath(data.DB_PATH)), "uploads")

@bp.route("/")
def index():
    st, q = request.args.get("status", ""), request.args.get("q", "").strip()
    cat, prio, mname = request.args.get("cat", ""), request.args.get("prio", ""), request.args.get("master", "")
    page = max(1, request.args.get("page", 1, type=int))
    sort = request.args.get("sort", "new")
    if sort not in data.SORTS: sort = "new"
    flt = dict(cat=cat, prio=prio, master=mname, sort=sort)
    items, found = list_requests(st, q, page, PER, **flt)
    pages = max(1, ceil(found / PER))
    if page > pages:
        page = pages; items, found = list_requests(st, q, page, PER, **flt)
    first = (page - 1) * PER + 1 if found else 0
    return render_template("requests.html", sort=sort, SORTS=data.SORTS, items=items, stats=stats(), st=st, q=q, page=page, pages=pages, found=found,
                           first=first, last=first + len(items) - 1 if found else 0, STATUS=STATUS, PRIORITY=PRIORITY,
                           cat=cat, prio=prio, mname=mname, CATEGORIES=CATEGORIES, MASTERS=master_names())

def ai_guess(title, text):
    """Определяет категорию и приоритет заявки своей обученной моделью (ИИ-диспетчер). None — модель недоступна."""
    try:
        from ai.models import Dispatcher
        return Dispatcher().fit(requests_for_training()).predict(f"{title}. {text}".strip(". "))
    except Exception:   # noqa: BLE001 — без ИИ заявка всё равно должна подаваться
        return None


def forecast_for(cat):
    """Прогноз срока по истории выполненных заявок (простая статистика, без sklearn). Пустая строка — данных мало."""
    from ai.forecast import Forecaster, describe
    fc = Forecaster().fit(history_hours()).predict(cat)
    return describe(fc) if fc else ""


def ai_recommendation(r):
    """Топ-3 мастера для незакреплённой заявки (ИИ-диспетчер: специальность, рейтинг, нагрузка, доступность, отзывы). None — недоступно."""
    try:
        from ai import reviews as rv
        from ai.models import Dispatcher, Sentiment
        masters = data.masters_with_load()
        pos = {}
        revs = data.reviews_for_ai()
        if revs:
            summ = rv.summarize(Sentiment().fit(), revs, [m["name"] for m in masters])
            pos = {n: s["pos_share"] for n, s in summ.items() if s["n"]}
        cands, w = Dispatcher().recommend(masters, r["cat"], r["prio"], pos)
        return dict(cands=cands[:3], weights=w, no_match=bool(cands) and cands[0]["match"] == 0)
    except Exception:   # noqa: BLE001 — карточка рекомендации необязательна
        return None


def similar_open(title, text, addr, exclude=None):
    """Похожие незавершённые заявки по тому же адресу (ИИ: сходство текстов). Помогает не плодить дубликаты."""
    cands = [c for c in open_requests_at(addr) if c["id"] != exclude]
    if not cands: return []
    try:
        from ai.models import Dispatcher
        sims = Dispatcher().fit(requests_for_training()).similarity(f"{title}. {text}", [f"{c['title']}. {c['text'] or ''}" for c in cands])
    except Exception:   # noqa: BLE001
        return []
    return sorted([dict(c, sim=s) for c, s in zip(cands, sims) if s >= 0.5], key=lambda c: -c["sim"])[:3]


def read_photo(file):
    """Проверяет загруженное фото (PNG/JPEG до 3 МБ, по содержимому, а не по имени). Возвращает (байты, расширение, ошибка)."""
    if not file or not file.filename: return None, None, None
    raw = file.read(PHOTO_MAX + 1)
    if len(raw) > PHOTO_MAX: return None, None, "Фото слишком большое (максимум 3 МБ)"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"): return raw, "png", None
    if raw.startswith(b"\xff\xd8\xff"): return raw, "jpg", None
    return None, None, "Фото должно быть в формате PNG или JPEG"


def save_photo(rid, raw, ext):
    os.makedirs(upload_dir(), exist_ok=True)
    name = f"{rid}_{secrets.token_hex(6)}.{ext}"
    with open(os.path.join(upload_dir(), name), "wb") as f: f.write(raw)
    set_photo(rid, name)


def remove_photo(name):
    if name and PHOTO_RE.match(name):
        try: os.remove(os.path.join(upload_dir(), name))
        except OSError: pass


def check_form(f, houses):
    """Общая проверка формы заявки. Возвращает (данные, ошибки)."""
    d = dict(title=f.get("title", "").strip(), addr=f.get("addr", "").strip(), text=f.get("text", "").strip(),
             cat=f.get("cat", "auto"), prio=f.get("prio", "auto"))
    errs = {}
    if not 5 <= len(d["title"]) <= 120: errs["title"] = "Опишите проблему кратко (от 5 до 120 символов)"
    if d["addr"] not in houses: errs["addr"] = "Выберите адрес из списка"
    if len(d["text"]) < 10: errs["text"] = "Опишите проблему подробнее (не короче 10 символов)"
    elif len(d["text"]) > 2000: errs["text"] = "Слишком длинное описание (максимум 2000 символов)"
    if d["cat"] != "auto" and d["cat"] not in CATEGORIES: errs["cat"] = "Выберите категорию"
    if d["prio"] != "auto" and d["prio"] not in PRIORITY: errs["prio"] = "Выберите срочность"
    return d, errs


def resolve_auto(d):
    """Подставляет категорию/срочность от ИИ там, где выбрано «автоматически». Возвращает пояснение для жителя."""
    if d["cat"] != "auto" and d["prio"] != "auto": return ""
    g = ai_guess(d["title"], d["text"])
    if g and not g["empty"]:
        note = f" ИИ определил: {g['category']} ({g['cat_conf']:.0%}), срочность — {PRIORITY[g['priority']].lower()}."
        if g["uncertain"]: note += " Модель не уверена, администратор уточнит категорию."
        if d["cat"] == "auto": d["cat"] = g["category"]
        if d["prio"] == "auto": d["prio"] = g["priority"]
        return note
    if d["cat"] == "auto": d["cat"] = CATEGORIES[0]
    if d["prio"] == "auto": d["prio"] = "mid"
    return " Категорию уточнит администратор."


def resident_or_redirect():
    user = get_user(session.get("uid"))
    if user and user["role"] == "resident": return user, None
    if session.get("admin"): return None, redirect(url_for("admin.new"))
    flash("Заявки подают жители. Мастера работают с назначенными вызовами в своём кабинете.", "error")
    return None, redirect(url_for("requests.index"))


@bp.route("/new", methods=["GET", "POST"])
def new():
    """Подача заявки жителем. Категорию и срочность можно выбрать самому или доверить ИИ; перед отправкой ИИ ищет дубликаты."""
    user, redir = resident_or_redirect()
    if redir: return redir
    houses = [h["address"] for h in list_houses()]
    f, errs, dups = (request.form if request.method == "POST" else request.args), {}, []   # GET-параметры title/cat/text — предзаполнение формы
    if request.method == "POST":
        d, errs = check_form(f, houses)
        raw, ext, perr = read_photo(request.files.get("photo"))
        if perr: errs["photo"] = perr
        if not errs and not f.get("force"):
            dups = similar_open(d["title"], d["text"], d["addr"])
        if not errs and not dups:
            note = resolve_auto(d)
            rid = create_request(dict(title=d["title"], cat=d["cat"], addr=d["addr"], master=None, status="new", prio=d["prio"], due="—", text=d["text"]),
                                 author=user["full_name"] + " · житель", author_id=user["id"])
            if raw: save_photo(rid, raw, ext)
            fc = forecast_for(d["cat"])
            flash(f"Заявка №{rid:04d} принята.{note}" + (f" Ожидаемый срок: {fc}." if fc else ""), "ok")
            return redirect(url_for("requests.detail", rid=rid))
    return render_template("request_new.html", f=f, errs=errs, houses=houses, CATEGORIES=CATEGORIES, PRIORITY=PRIORITY, dups=dups, edit=None)


def own_editable(r, user):
    """Жителю можно править/отзывать свою заявку, пока мастер не назначен и заявка новая."""
    return bool(user) and user["role"] == "resident" and r.get("author_id") == user["id"] and r["status"] == "new" and not r["master"]


@bp.route("/<int:rid>/edit", methods=["GET", "POST"])
def edit_own(rid):
    r = get_request(rid) or abort(404); user = get_user(session.get("uid"))
    if not own_editable(r, user):
        flash("Редактировать можно только свою новую заявку, пока ей не назначен мастер.", "error")
        return redirect(url_for("requests.detail", rid=rid))
    houses = [h["address"] for h in list_houses()]
    f, errs = (request.form if request.method == "POST" else dict(title=r["title"], addr=r["addr"], text=r["text"], cat=r["cat"], prio=r["prio"])), {}
    if request.method == "POST":
        d, errs = check_form(f, houses)
        if not errs:
            note = resolve_auto(d)
            update_own_request(rid, d["title"], d["addr"], d["text"], d["cat"], d["prio"])
            flash(f"Заявка №{rid:04d} обновлена.{note}", "ok")
            return redirect(url_for("requests.detail", rid=rid))
    return render_template("request_new.html", f=f, errs=errs, houses=houses, CATEGORIES=CATEGORIES, PRIORITY=PRIORITY, dups=[], edit=r)


@bp.route("/<int:rid>/withdraw", methods=["POST"])
def withdraw(rid):
    r = get_request(rid) or abort(404); user = get_user(session.get("uid"))
    if not own_editable(r, user):
        flash("Отозвать можно только свою новую заявку, пока ей не назначен мастер.", "error")
        return redirect(url_for("requests.detail", rid=rid))
    remove_photo(r.get("photo")); delete_request(rid)
    flash(f"Заявка №{rid:04d} отозвана.", "ok")
    return redirect(url_for("profile.index"))


@bp.route("/photo/<name>")
def photo(name):
    """Фото к заявке (только для вошедших пользователей; имя проверяется по шаблону — обход папок невозможен)."""
    if not PHOTO_RE.match(name): abort(404)
    resp = send_from_directory(upload_dir(), name, mimetype="image/png" if name.endswith(".png") else "image/jpeg")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@bp.route("/<int:rid>")
def detail(rid):
    r = get_request(rid) or abort(404)
    uid, can = session.get("uid"), r["status"] == "done" and bool(r["master"])
    return render_template("request_detail.html", r=r, STATUS=STATUS, PRIORITY=PRIORITY, m=get_master(r["master"]),
                           reviews=list_reviews(request_id=rid) if can else [],
                           can_review=can and bool(uid) and is_resident(uid) and not has_review(uid, request_id=rid), review_open=can,
                           reports=list_reports(request_id=rid), chat_ready=chat_open(r),
                           can_chat=chat_open(r) and is_resident(uid) and r.get("author_id") in (None, uid),
                           own_edit=own_editable(r, get_user(uid)), forecast=forecast_for(r["cat"]) if r["status"] != "done" else "",
                           ai_rec=ai_recommendation(r) if session.get("admin") and not r["master"] and r["status"] != "done" else None,
                           visits=list_visits(rid), can_confirm=is_resident(uid) and r.get("author_id") in (None, uid))
