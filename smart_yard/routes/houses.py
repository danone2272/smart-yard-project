import sqlite3
from flask import Blueprint, render_template, request, redirect, url_for, abort, flash
from data import list_houses, add_house, get_house, update_house, delete_house
from routes.admin import login_required

bp = Blueprint("houses", __name__, url_prefix="/houses")


@bp.route("/")
def index():
    return render_template("houses.html", houses=list_houses())


def _house_form(house, save):
    err, f = None, request.form if request.method == "POST" else (house or {})
    if request.method == "POST":
        addr = f.get("address", "").strip()
        apts, ent = f.get("apartments", type=int), f.get("entrances", type=int)
        if not addr or not apts or apts < 1 or not ent or ent < 1:
            err = "Заполните адрес, число квартир и подъездов"
        else:
            try:
                save(addr, apts, ent)
                flash("Дом сохранён.", "ok")
                return redirect(url_for("houses.index"))
            except sqlite3.IntegrityError:
                err = "Такой дом уже есть в системе"
    return render_template("house_form.html", err=err, f=f, edit=house)


@bp.route("/new", methods=["GET", "POST"])
@login_required
def new():
    return _house_form(None, add_house)


@bp.route("/<int:hid>/edit", methods=["GET", "POST"])
@login_required
def edit(hid):
    house = get_house(hid) or abort(404)
    return _house_form(house, lambda *a: update_house(hid, *a))


@bp.route("/<int:hid>/delete", methods=["POST"])
@login_required
def delete(hid):
    get_house(hid) or abort(404)
    if delete_house(hid):
        flash("Дом удалён.", "ok")
    else:
        flash("Нельзя удалить дом: по нему есть незавершённые заявки.", "error")
    return redirect(url_for("houses.index"))
