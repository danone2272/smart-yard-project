"""Чат жителя с мастером. Доступен, только если мастер принял вызов (заявка назначена и принята)."""
from flask import Blueprint, render_template, request, redirect, url_for, session, jsonify, abort, flash
import data

bp = Blueprint("chat", __name__, url_prefix="/chat")


def thread(rid):
    """Возвращает (заявка, id жителя, пользователь). Права: житель — только свой чат; мастер — только по своим заявкам."""
    user = data.get_user(session.get("uid"))
    if not user: abort(403)
    r = data.get_request(rid) or abort(404)
    if user["role"] == "master":
        if user["master_name"] != r["master"]: abort(403)
        rid_user = request.values.get("with", type=int)
        res = data.get_user(rid_user) if rid_user else None
        if not res or res["role"] != "resident": abort(404)
        return r, res, user
    if r.get("author_id") not in (None, user["id"]): abort(403)   # заявка подана другим жителем
    return r, user, user


@bp.route("/<int:rid>")
def room(rid):
    user = data.get_user(session.get("uid"))
    if not user and session.get("admin"):
        return redirect(url_for("admin.chats"))     # администратор читает переписки в своём разделе
    if not user: abort(403)
    if user["role"] == "master" and not request.args.get("with"):
        return redirect(url_for("cabinet.index"))
    r, resident, user = thread(rid)
    if not data.chat_open(r):
        return render_template("chat.html", r=r, user=user, resident=resident, opened=False, other=r["master"])
    data.mark_read(rid, resident["id"], user["id"])
    other = resident["full_name"] if user["role"] == "master" else r["master"]
    return render_template("chat.html", r=r, user=user, resident=resident, opened=True, other=other)


@bp.route("/<int:rid>/poll")
def poll(rid):
    r, resident, user = thread(rid)
    if not data.chat_open(r): return jsonify(closed=True, messages=[])
    msgs = data.list_messages(rid, resident["id"], request.args.get("after", 0, type=int))
    data.mark_read(rid, resident["id"], user["id"])
    return jsonify(closed=False, messages=[dict(id=m["id"], mine=m["sender_id"] == user["id"], author=m["author"], text=m["text"], time=m["time"]) for m in msgs])


@bp.route("/<int:rid>/send", methods=["POST"])
def send(rid):
    r, resident, user = thread(rid)
    text = request.form.get("text", "").strip()
    fetch = request.headers.get("X-Requested-With") == "fetch"
    back = url_for("chat.room", rid=rid, **({"with": resident["id"]} if user["role"] == "master" else {}))
    if not data.chat_open(r):
        if fetch: return jsonify(ok=False, error="Чат откроется, когда мастер примет вызов"), 409
        flash("Чат откроется, когда мастер примет вызов.", "error"); return redirect(back)
    if not text or len(text) > 1000:
        if fetch: return jsonify(ok=False, error="Сообщение должно быть от 1 до 1000 символов"), 400
        flash("Сообщение должно быть от 1 до 1000 символов.", "error"); return redirect(back)
    m = data.add_message(rid, resident["id"], user["id"], text)
    if fetch: return jsonify(ok=True, message=dict(id=m["id"], mine=True, author=m["author"], text=m["text"], time=m["time"]))
    return redirect(back)
