"""Guards shared by single-server admission, campaign approval and dispatch."""


def change_block(db, serial):
    if retirement_blocked(db, serial):
        return "השרת הוצא משירות"
    if db.execute(
        "SELECT 1 FROM assets WHERE serial=? COLLATE NOCASE AND status IN ('missing','conflict')",
        (serial.strip(),),
    ).fetchone():
        return "נדרש בירור זהות השרת במלאי"
    return None


def campaign_block(db, job, now):
    """Re-evaluate the window, previous steps and new incidents at dispatch."""
    item = db.execute(
        """SELECT c.*, j.position FROM campaign_jobs j JOIN upgrade_campaigns c
           ON c.id=j.campaign_id WHERE j.instance_id=?""",
        (job["instance_id"],),
    ).fetchone()
    if not item:
        return None
    if item["canceled"] or not item["starts"] <= now < item["ends"]:
        return "חלון התחזוקה סגור או שהקמפיין בוטל"
    if db.execute(
        """SELECT 1 FROM campaign_jobs j JOIN automations a USING(instance_id)
           WHERE j.campaign_id=? AND j.position<? AND a.status!='completed'""",
        (item["id"], item["position"]),
    ).fetchone():
        return "השלב הקודם בקמפיין לא הושלם"
    return incident_block(db, job["serial_number"])


def incident_block(db, serial):
    if db.execute(
        """SELECT 1 FROM issues WHERE trim(serial_number)=? COLLATE NOCASE
           AND status IN ('open','in_progress') AND priority='high'""",
        (serial.strip(),),
    ).fetchone():
        return "קיימת תקלה פעילה בעדיפות גבוהה"
    return None


def retirement_blocked(db, serial):
    """Check the latest revision inside the same transaction as queue admission."""
    row = db.execute(
        """SELECT l.state FROM asset_lifecycle l JOIN assets a USING(asset_id)
           WHERE a.serial = ? COLLATE NOCASE ORDER BY l.revision DESC LIMIT 1""",
        (serial.strip(),),
    ).fetchone()
    return bool(row and row["state"] == "retired")
