"""Inventory directory and comparison using stable hardware identifiers."""

from flask import Blueprint, abort, render_template, request

from ..asset_registry import lookup, refresh_inventory, search
from ..db import get_db
from .asset_detail import lifecycle

asset_list = Blueprint("asset_list", __name__, url_prefix="/assets")


@asset_list.get("/")
def index():
    query = request.args.get("q", "").strip()
    offset = request.args.get("offset", 0, type=int)
    selected = list(dict.fromkeys(request.args.getlist("compare")))
    if len(query) > 256 or not 0 <= offset <= 2**63 - 1 or len(selected) > 4:
        abort(400)
    metadata = refresh_inventory()
    db = get_db()
    rows = search(db, query, 51, offset)
    compared = []
    for key in selected:
        asset = lookup(db, key)
        if not asset:
            abort(404)
        asset.update(lifecycle(db, asset["asset_id"]))
        compared.append(asset)
    return render_template(
        "asset_list.html",
        assets=rows[:50],
        query=query,
        offset=offset,
        more=len(rows) > 50,
        compared=compared,
        metadata=metadata,
        fields={
            "hostname": "שם שרת",
            "mgmt_ip": "כתובת ניהול",
            "vendor": "יצרן",
            "model": "דגם",
            "dcim_id": "מזהה DCIM",
            "ucs_dn": "מזהה UCS",
            "dell_tag": "Service Tag",
            "warranty_end": "תום אחריות",
            "eol": "סוף חיי מוצר",
        },
    )
