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
        """SELECT c.*, j.position, j.wave_no FROM campaign_jobs j JOIN upgrade_campaigns c
           ON c.id=j.campaign_id WHERE j.instance_id=?""",
        (job["instance_id"],),
    ).fetchone()
    if not item:
        return None
    if item["canceled"] or not item["starts"] <= now < item["ends"]:
        return "חלון התחזוקה סגור או שהקמפיין בוטל"
    previous = db.execute(
        """SELECT max(j.finished_at) AS last_finished,
                  count(*) FILTER (WHERE a.status!='completed') AS unfinished
           FROM campaign_jobs j JOIN automations a USING(instance_id)
           WHERE j.campaign_id=? AND j.wave_no<?""",
        (item["id"], item["wave_no"]),
    ).fetchone()
    if previous["unfinished"]:
        return "השלב הקודם בקמפיין לא הושלם"
    if (previous["last_finished"] or 0) + item["cooldown"] * 60 > now:
        return "זמן ההמתנה בין קבוצות טרם הסתיים"
    if db.execute(
        """SELECT 1 FROM campaign_jobs j JOIN automations a USING(instance_id)
           WHERE j.campaign_id=? AND j.wave_no=? AND a.status NOT IN ('completed','queued')""",
        (item["id"], item["wave_no"]),
    ).fetchone():
        return "הקבוצה נעצרה. יש לבדוק את שאר המשימות לפני אישור חוזר"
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
