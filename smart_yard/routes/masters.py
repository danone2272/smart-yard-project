from flask import Blueprint, render_template, abort, session
from data import list_masters, get_master_by_id, list_reviews, has_review, is_resident

bp = Blueprint("masters", __name__, url_prefix="/masters")

@bp.route("/")
def index():
    return render_template("masters.html", masters=list_masters())

@bp.route("/<int:mid>")
def detail(mid):
    m = get_master_by_id(mid) or abort(404)
    uid = session.get("uid")
    return render_template("master_detail.html", m=m, reviews=list_reviews(master=m["name"]),
                           can_review=bool(uid) and is_resident(uid) and not has_review(uid, master=m["name"]))
