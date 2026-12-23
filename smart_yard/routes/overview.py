from flask import Blueprint, render_template
from data import list_requests, stats, STATUS

bp = Blueprint("overview", __name__)

@bp.route("/")
def index():
    items, _ = list_requests(active=True, limit=4)  # "требуют внимания" = не выполненные
    return render_template("overview.html", stats=stats(), items=items, STATUS=STATUS)
