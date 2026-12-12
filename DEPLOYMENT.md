# הפעלה מקומית עם Docker Compose

נדרשים Docker עם BuildKit ו־Compose בגרסה 2.30 ומעלה. השירות נפתח ב־`http://127.0.0.1:8080`. אפשר לשנות את הפורט באמצעות משתנה הסביבה `OMEGA_PORT`. התהליכים משתמשים באותו מסד SQLite ובאותן נעילות על מארח יחיד.

## הקמת מופע חדש

הריצו משורש הפרויקט. התמונה משתמשת ב־Python 3.12, בתלויות מתוך `uv.lock` ובמשאבי הדפדפן שנבנו ונשמרו במאגר.

```sh
docker compose build web
docker run --rm -it omegaapp:local python -c "from getpass import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(getpass()))"
```

הפקודה השנייה מבקשת סיסמה ומדפיסה את הגיבוב שלה. צרו קובץ פרטי בשם `instance/compose.env` או הגדירו את `OMEGA_ENV_FILE` לנתיב חלופי. בקובץ, החליפו את מציין המקום בגיבוב. Compose קורא את הקובץ במצב `raw`, כך שתווי דולר בגיבוב יישמרו. השורה הבאה מדגימה את מבנה החשבון.

```dotenv
OMEGA_ACCOUNTS={"operator1":{"role":"admin","password_hash":"<generated hash>"}}
```

הוסיפו באותו קובץ את משתני האינטגרציות הנדרשות לפי [מדריך ההגדרות](README.md). הפעלת ברירת המחדל מריצה מיגרציות ומעלה את שרת Waitress. אם הוגדרה רשימת `OMEGA_TRUSTED_HOSTS`, כללו בה את `127.0.0.1` עבור בדיקת המוכנות. לפריסה מאחורי פרוקסי עם משתמשים נוספים, הפעילו TLS והגדירו את מספר ה־proxies המהימנים.

```sh
docker compose up -d --no-build --wait
docker compose ps -a
curl -fsS http://127.0.0.1:8080/health/ready
```

אם תשתית הבנייה משתמשת ברשות אישורים פנימית, אפשר להחליף את שלב הבנייה בפקודה הבאה, עם נתיב לקובץ CA מלא. האישור זמין בשלב התקנת התלויות בלבד.

```sh
docker build --secret id=build_ca,src=/etc/ssl/certs/ca-certificates.crt -t omegaapp:local .
```

## תהליכי רקע

פרופיל `workers` מפעיל עותק יחיד של כל תהליך לאוטומציות ולפרסום גרסאות קושחה, לסנכרון פאנלים ולעיבוד אצוות מלאי. לאצוות רקע הגדירו גם `INVENTORY_DEFERRED_BATCHES=true`. כל אינטגרציה כפופה להרשאות הכתיבה שלה. פרופיל `jira` מיועד למופע עם הגדרות Jira ו־`JIRA_WRITE_ENABLED=true`. בחרו את הפקודה המתאימה למופע.

```sh
docker compose --profile workers up -d --no-build --wait
docker compose --profile workers --profile jira up -d --no-build --wait
```

כל תהליך כותב לוג נפרד ב־`/data/logs`. ניתן לבדוק את פעילות התורים דרך `/api/operations/status` עם הרשאת `ops.read`.

## מצב מתמשך וגיבוי

הכרך `data` מחזיק את `/data`, כולל מסד הנתונים, המפתח המקומי וקובצי המלאי בתיקיית `/data/servers`. תהליכי היישום רצים עם UID ו־GID מספר 10001. העלו מלאי ממקור מקומי באמצעות הזרמה לקובץ זמני והחלפה אטומית לאחר השלמת ההעברה.

```sh
docker compose exec -T web sh -c 'cat > /data/servers/site.tmp && mv /data/servers/site.tmp /data/servers/site.json' < site.json
```

לפני עדכון גרסה, המתינו לסיום שדרוגי חומרה פעילים, עצרו את התהליכים הכותבים וגבו את הכרך ואת קובץ ההגדרות. השתמשו בשם גיבוי חדש בכל הרצה. לדוגמה, ליצירת עותק SQLite עקבי כשהמופע זמין ולשמירתו מחוץ לכרך הריצו

```sh
docker compose exec web flask --app omegaApp backup-db /data/before-upgrade.sqlite
docker compose cp web:/data/before-upgrade.sqlite ./instance/before-upgrade.sqlite
docker compose --profile '*' down
```

הפקודה `down` משמרת את הכרך. בהפעלה הבאה השירות `migrate` ישדרג את המסד לפני עליית השרת.

## מדדי Prometheus

כדי להפעיל את `GET /metrics` הגדירו `OMEGA_METRICS_ENABLED=true` בקובץ המופע והפעילו מחדש את השירותים עם `docker compose up` והפרופילים שבחרתם. נקודת הקצה דורשת הזדהות והרשאת `ops.read`. לדוגמה, ניתן לתת לחשבון עם תפקיד `reader` את רשימת ההרשאות `["ops.read"]`. לבדיקה מקומית, curl יבקש סיסמה.

```sh
curl -fsS --user operator1 http://127.0.0.1:8080/metrics
```

| מדד | משמעות |
| --- | --- |
| `omega_schema_ready` | 1 כאשר הסכמה מתאימה לגרסת התוכנה. כשהערך 0, מדדי התורים והעובדים מושמטים |
| `omega_queue_items{queue,state}` | מספר רשומות לפי תור ומצב. מצבים לא מוכרים נספרים ב־`other` |
| `omega_worker_last_seen_timestamp_seconds{worker}` | זמן Unix של דיווח החיים האחרון. `ucs` הוא העובד המשותף לאוטומציות Cisco ו־Dell. עובדים שטרם דיווחו מושמטים |
| `omega_integration_configured{service}` | אינדיקציה להגדרות מקומיות. לבדיקת תקשורת הפעילו `integration-check` |
| `omega_integration_write_enabled{service}` | האם הכתיבה מופעלת בשירות שהוגדר |
