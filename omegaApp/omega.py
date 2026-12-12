import sqlite3

from flask import Blueprint, current_app, render_template

from .home_summary import home_summary

bp = Blueprint("omega", __name__)


@bp.route("/")
def index():
    try:
        summary = home_summary()
    except sqlite3.Error:
        # Keep navigation available when the local database needs maintenance.
        current_app.logger.exception("Could not load the operations summary")
        summary = None
    return render_template("index.html", summary=summary)
