from flask import Blueprint, render_template

bp = Blueprint("automations", __name__, url_prefix="/automations")


@bp.route("/")
def index():
    cards = [
        {"id": 1, "name": "עדכון שרת", "description": "שרתי CISCO תחת Central"},
        {
            "id": 2,
            "name": "מנהל הסיסמאות",
            "description": "שימוש במנהל הסיסמאות הארגוני",
        },
        {
            "id": 3,
            "name": "בדיקת טקסט",
            "description": "בדיקת שגיאות ושיפור קל של תחביר",
        },
        {
            "id": "dell",
            "name": "שרתי Dell",
            "description": "מלאי, בריאות וקושחה דרך iDRAC",
        },
    ]
    return render_template("automations/index.html", cards=cards)
