# OmegaApp

מערכת Flask בעברית לניהול פאנלים ושרתי Cisco UCS ו־Dell PowerEdge, תורנויות צוות, תקלות וסנכרון עם DCIM ו־Jira. הממשק כולל דשבורד מלאי, חיפוש מסלולים, תור שדרוגי קושחה וצ׳אט שמסייע בחיפוש ובהכנת טיוטות.

## שדרוג מהגרסה הקודמת

**לפני מעבר ענף או משיכת העדכון בהתקנה קיימת**, עצרו את התהליכים הכותבים ושמרו עותק של תיקיות `instance/` ו־`omegaApp/data/servers/` מחוץ לעץ Git. בגרסה הקודמת חלק מקבצי הנתונים נכללו ב־Git ומעבר הענף עשוי להסיר אותם. בדקו את המיגרציה ואת השחזור על עותק לפני השדרוג בפועל. לגיבוי עקבי מהמסד הפעיל השתמשו בפקודת SQLite המובנית דרך האפליקציה.

```bash
flask --app omegaApp backup-db /path/to/backup-before-upgrade.sqlite
flask --app omegaApp init-db
flask --app omegaApp database-status
```

הגיבוי חייב להיכתב לנתיב חדש. שחזור מבוצע לאחר עצירת התהליכים הכותבים, על ידי הפניית המופע או `OMEGA_DATABASE` לעותק שנבדק. שמרו יחד גם את תצורת המופע ואת מלאי השרתים. קובץ הגיבוי מכיל מידע תפעולי.

הגדירו את `OMEGA_INSTANCE` לנתיב מוחלט ומתמשך. מקמו בו את `omegaapp.sqlite` ואת קובצי JSON של המלאי תחת `servers/`. אפשר לקבוע נתיבים נפרדים באמצעות `OMEGA_DATABASE` ו־`SERVERS_DATA_DIR`. הפעילו `init-db` לאחר הגדרת הנתיבים. הפקודה מריצה מיגרציות ממוספרות בעסקה, וכל גרסה נרשמת ב־SQLite לאחר הצלחה. אם יש כפילויות במפתח ייחודי או רשומות ללא רשומת אב, העסקה מתבטלת. ברשומות עובדים ישנות ללא מספר עובד יופיע מזהה זמני בצורת `TEMP_<id>`.

נתוני זמן הריצה ופרטי ההתחברות הוסרו מהגרסה החדשה. אם סיסמה שהופיעה בעבר בסימנייה עדיין בתוקף, החליפו אותה במערכת המקור. גישה לגרסאות ישנות של המאגר עדיין מאפשרת לקרוא קבצים שנכללו בהן.

גרסת המסד הנוכחית היא 6. קמפיינים קיימים ימשיכו לרוץ בסדר המקורי ובמצב סדרתי. לאחר השדרוג פתחו את מסך הנכסים כדי לטעון את המלאי למרשם. בדקו את ההתאמה לפי מספר סידורי לפני אישור פעולות.

## עבודה בין מערכות

| מסך | מה אפשר לעשות |
| --- | --- |
| [נכסים](omegaApp/providers/README.md) · `/assets/` | לחפש שרת, להשוות עד ארבעה נכסים ולפתוח כרטיס עם תקלות, שדרוגים, תאריכי אחריות והיסטוריית שינויים. עריכת מחזור החיים דורשת `assets.edit`. |
| מפת ארונות · `/topology/` | להשוות ארונות, לבדוק מיקומי שרתים ופאנלים, לזהות חפיפות ולראות מדידות חשמל ותקלות. |
| קבוצות שדרוג · `/campaigns/` | לבחור 2 עד 100 טיוטות לשרתים שונים, לקבוע חלון של עד 24 שעות ולבחור שרת ניסיון. מפתח Jira משמש להפניה ולבדיקת מצב השינוי אם הוגדרה. |
| פקודות עבודה · `/work/` | לראות מי אחראי לכל שלב, לסנן את המשימות שלי, להשוות סתירות ולתכנן תתי־משימות לכל סוג עבודה. [הגדרת סנכרון Jira ו־IT Advisor](docs/work-sync.md). |
| אירועים · `/events/` | לסנן אירועים, לסמן התראות שנקראו ולהפעיל כללים אישיים. פתיחת תקלה מקומית על כשל מותנית בכלל ובהרשאה. |
| העברת משמרת · `/handoff/` | לסקור את העבודה הפתוחה כעת, להדפיס או לייצא ל־CSV. שמירת הערה דורשת `handoff.write`. |

הכנת קבוצת שדרוג דורשת `automation.prepare`. רעננו את תוכנית שרת הניסיון ובדקו את גרסאות המקור והיעד ואת ההשפעה על השירות. אישור דורש `automation.execute` והרשאת כתיבה למערכת המתאימה. לאחר אימות ההצלחה אפשר לאשר את הקבוצה הבאה, עד 20 שרתים בכל אישור. תהליך הרקע בודק שוב את חלון התחזוקה, את השלבים הקודמים ואת התקלות הפעילות בעדיפות גבוהה בשרת היעד. ביטול קמפיין עוצר את המשימות שטרם החלו.

### שדרוגים במקביל

במסך קבוצות שדרוג בוחרים מצב ביצוע, מספר שרתים בכל קבוצה, מגבלת ביצוע מקבילי וזמן המתנה בין קבוצות. שרת הניסיון תמיד פועל לבדו. ההמתנה נספרת מסיום השרת האחרון בקבוצה הקודמת, כולל שרת הניסיון. אישור אפשרי רק בתוך חלון התחזוקה וכשהתוכניות בתוקף.

| מצב | אופן הבחירה |
| --- | --- |
| סדרתי | ברירת המחדל. שרת אחד בכל פעם. |
| מקבילי | לפי סדר הקבוצה. כאשר השרת הבא חולק משאב עם שרת שנבחר, הוא ממתין לסבב הבא. |
| אוטומטי | המערכת רשאית להקדים שרת עצמאי מאותה קבוצה כדי לנצל מקום פנוי. |

- לשני המצבים המקביליים נדרשים נימוק, אישור מפורש והרשאת `automation.parallel` בנוסף להרשאות הרגילות. ההרשאה כלולה בתפקיד מנהל. למפעיל עם רשימת הרשאות מפורשת הקצו גם `automation.prepare` ו־`automation.execute`.
- מגבלה של 2 עד 5 דורשת אישור של בעל הקמפיין לכל קבוצה. במגבלה של 6 עד 20 נדרש גם מנהל אחר עם `automation.parallel_approve` אחרי שרת הניסיון. המנהל נכנס למסך הקמפיינים, בודק את הבקשה ומאשר את הקבוצה המסוימת. רענון שמשנה את התוכנית מחייב בקשה חדשה.
- הגדירו בשירות ובתהליך הרקע את אותה תקרת אתר ואותו מיפוי תלויות מאושר לפי מספר סידורי. הערך `1` משבית מקביליות. כל תג משותף מונע חפיפה. בדוגמה שני השרתים הראשונים חולקים אשכול, ולכן במצב אוטומטי אפשר לבחור את הראשון והשלישי יחד, בכפוף לשאר הבדיקות.

```bash
export UPGRADE_MAX_PARALLEL=5
export UPGRADE_DOMAINS='{"TAG1":["cluster:a","power:p1"],"TAG2":["cluster:a","power:p2"],"TAG3":["cluster:b","power:p3"]}'
```

ללא מיפוי מאושר ומיקום ארון במרשם פעיל, השרת ירוץ לבדו. המערכת בודקת גם ארון משותף, בקר iDRAC וב־Cisco שלדה, פרופיל ותבנית משותפים. כללו במיפוי תלויות נוספות כמו זוגות יתירות, אחסון והזנות חשמל. ודאו שהמיפוי עדכני ומלא לפני אישור.

[בדיקות Jira ו־vCenter בזמן הביצוע](omegaApp/providers/README.md) מופעלות במפורש בקמפיינים מקביליים ואוטומטיים, כולל שרת הניסיון. כשהן מופעלות, כשל באימות מחזיר את המשימה לבדיקה. שינוי בתוכנית, בתלויות או בהרשאות אחרי האישור עשוי לחייב אישור חוזר.

הפעילו תהליך `automation-worker` אחד. הוא ממתין לסיום הסבב לפני שחרור שרתים נוספים, ומסנכרן תוצאות מאומתות ל־DCIM בזו אחר זו. כשל ראשון או צורך בבירור חוסמים התחלה של משימות נוספות בקמפיין. פעולות שכבר התחילו ממשיכות למצב שניתן לאמת. האפשרות `--once` מטפלת במשימה אחת לכל היותר.

שרת שסומן כחסר במלאי, כבעל זהות סותרת או כמי שהוצא משירות חסום גם לשדרוג יחיד. לפני כתיבה ל־IT Advisor נבדקת התאמה בין מזהה היעד למספר הסידורי במרשם המקומי. כשל בסנכרון לאחר אימות הקושחה מטופל בנפרד ואינו מפעיל את השדרוג מחדש.

להגדרות Zabbix, vCenter, Redfish, NetBox ו־Dell OpenManage Enterprise ראו [חיבורי ניטור לקריאה בלבד](omegaApp/providers/README.md). להוראות הפעלה על מארח יחיד ומדדי Prometheus ראו [מדריך Docker Compose](DEPLOYMENT.md).

## סנכרון משימות בין Jira ל־DCIM

במסך **פקודות עבודה** מופיעה משימת אב עם תתי־המשימות שלה. אפשר לפתוח אותו מכרטיס שרת או ממסך התקלות. הסנכרון מעביר כותרת, שיוך להורה, מספר סידורי, אחראי ומצב עבודה. לכל משימת אב פתוחה ומסונכרנת אפשר להוסיף שלבים ואחראים באופן חופשי או מתבנית. אפשר לסרוק את כל סוגי הכרטיסים בפרויקט דרך `WORK_JIRA.all_types`. משימות ללא ציוד נתמכות בחיבור פקודות עבודה שמאפשר זאת. שיקוף בכרטיס שרת דורש מספר סידורי. [אימות ביצוע, תלות בין שלבים ותבניות צוות](docs/work-verification.md) זמינים בגרסה 7 של מסד הנתונים.

החיבור כבוי כברירת מחדל. [מדריך ההגדרה והבדיקות](docs/work-sync.md) מסביר איך לבחור בין ממשק פקודות העבודה של האתר לשיקוף בכרטיס השרת, לקשר משימות קיימות ולהפעיל את תהליך הרקע.

## התקנה מקומית

נדרשים Python 3.11 ומעלה ותיקייה ניתנת לכתיבה עבור SQLite, מפתחות ונעילות. הריצו משורש המאגר.

```bash
uv sync --locked --extra test
export OMEGA_INSTANCE="$PWD/instance"
mkdir -p "$OMEGA_INSTANCE"
uv run --locked flask --app omegaApp init-db
```

אפשר להריץ את הפקודות הבאות עם `uv run --locked` או מתוך סביבת `.venv` הפעילה. ניתן להפעיל את השרת לאחר הגדרת חשבון. ליצירת גיבוב סיסמה עם הזנה מוסתרת הריצו

```bash
python -c "from getpass import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(getpass()))"
```

צרו `config.py` בתוך `OMEGA_INSTANCE` עם שם המשתמש והגיבוב שהפקודה החזירה.

```python
ACCOUNTS = {
    "operator1": {"role": "operator", "password_hash": "<paste generated hash>"},
}
```

אפשר לספק את אותה המפה כ־JSON במשתנה `OMEGA_ACCOUNTS`. הרשאת `reader` מאפשרת צפייה וחיפוש, `operator` מאפשרת גם שינויים ואישור עבודות, ו־`admin` מאפשרת גם קריאת לוגים. הכניסה נעשית באמצעות HTTP Basic או באמצעות `REMOTE_USER` שמציב רכיב הזדהות מהימן של WSGI. בפריסה משותפת יש להפעיל TLS. בהיעדר מפתח `SECRET_KEY` האפליקציה יוצרת מפתח מקומי בתיקיית המופע.

אפשר לצמצם חשבון מפעיל באמצעות רשימת `capabilities` מפורשת. לדוגמה, `["roster.assign"]` מאפשרת שיבוץ תורנים לצד פעולות הקריאה. יתר הרשאות הכתיבה מוקצות לפי הפעולות שנדרשות, למשל `panels.reserve`, ‏`panels.sync`, ‏`jira.create` או `automation.execute`. חשבונות מנהל עם רשימה מפורשת צריכים לכלול `logs.read` ו־`ops.read` כדי לראות את תצוגות התפעול. הגדרת `OMEGA_PROXY_HOPS` מיועדת לפריסה שמקבלת בקשות דרך מספר קבוע של proxies מהימנים. `OMEGA_TRUSTED_HOSTS` מקבל מערך JSON של שמות המארחים שמותר לקבל בבקשה.

```bash
flask --app omegaApp run
```

## אוטומציות וסנכרון

הפעילו תהליך worker קבוע נוסף תחת אותו משתמש מערכת, עם אותם משתני סביבה ואותו מסד. בפריסה עם מנהל שירותים יש להגדיר הפעלה מחדש עבור שני התהליכים.

```bash
flask --app omegaApp automation-worker
```

הכנת שדרוג יוצרת טיוטה. פתחו את פרטי הטיוטה כדי לבנות תוכנית בקריאה בלבד, להשוות אותה מול Central ולאשר את טביעת התוכנית הנוכחית. ה־worker בודק מחדש את זהות השרת, הפרופיל ותנאי התחזוקה לפני כתיבה. אישור תחזוקה ואישור אתחול מטופלים לפי מדיניות הפרופיל. עבודה שנקטעה לאחר שינוי שתוצאתו אינה ידועה נשארת בבירור. לאחר בדיקת חומרה ותבנית מול Central, תעדו את הבירור באמצעות `flask --app omegaApp resolve-automation JOB_ID --note "verification details"`.

הגדירו `UCS_COMPATIBILITY_RULES` כמערך JSON של התאמות מאושרות. לכל התאמה נדרשים `model`, ‏`domain_version`, ‏`source_version`, ‏`target_package`, ‏`maintenance_policy`, ‏`steps` כמערך של זוגות `package` ו־`version`, ‏`components` עם `relative_dn` ו־`target_version`, וכן `reviewed_on`, ‏`source` ו־`outage`. `allow_profile_detach` תקף רק כאשר המדיניות הארגונית מתירה את הפעולה. הערכים מגיעים מהמלאי וממדיניות מאושרת, בהתאם לדגם ולדומיין. `UCS_PLAN_TTL_SECONDS`, ‏`UCS_CONNECT_TIMEOUT` ו־`UCS_READ_TIMEOUT` מגדירים את תוקף התוכנית וזמני הקריאה.


שריון פורטים ועריכת פאנל נשמרים מקומית יחד עם הבקשה לסנכרון. כאשר DCIM אינו זמין הממשק מציג שהסנכרון ממתין. הפעילו שירות סנכרון מתמשך עם `--watch` או הריצו את הפקודה ללא הדגל לעיבוד העבודה שמותר לנסות כעת. לאחר בירור של קונפליקט מול ITA אפשר לשחרר את העדכון לבדיקה נוספת עם `flask --app omegaApp sync-panel-ports --retry-panel PANEL_ID`.

```bash
flask --app omegaApp sync-panel-ports --watch --interval 30
```

## הגדרות אינטגרציה

| שירות | הגדרות |
| --- | --- |
| UCS Central | `CENTRAL` כשם מארח, `CENTRAL_USER_NAME`, `CENTRAL_PASSWORD`, חבילת CA פנימית ב־`UCS_CA_BUNDLE` לפי צורך, ו־`UCS_COMPATIBILITY_RULES` |
| Dell iDRAC | `DELL_IDRAC_TARGETS` עם כתובות HTTPS ו־Service Tags, `DELL_IDRAC_USER`, `DELL_IDRAC_PASSWORD` ו־`DELL_IDRAC_CA` לפי צורך |
| DCIM | `DCIM_BASE_URL` ב־HTTPS, `DCIM_USER`, `DCIM_PASSWORD`. עבור רשות אישורים פנימית הגדירו את נתיב חבילת האישורים ב־`DCIM_CA` |
| Jira | `JIRA_DEPLOYMENT` עם `cloud` או `data_center`, `JIRA_SERVER`, `JIRA_API_TOKEN`, `JIRA_DEFAULT_PROJECT` כמפתח פרויקט ו־`JIRA_EMAIL` עבור Cloud או מצב `legacy`. להגדיר מזהי פרויקט וסוג כרטיס ל־Platform, או `JIRA_SERVICE_DESK_ID` ו־`JIRA_REQUEST_TYPE_ID` ל־JSM. `JIRA_CA` מאפשר חבילת CA פנימית |
| צ׳אט ובדיקת טקסט | `MODEL_URL` לכתובת בסיס תואמת OpenAI, `MODEL_NAME`, ולשירות שדורש הזדהות גם `MODEL_API_KEY` |
| תורנויות | `ROSTER_TZ`, ‏`ROSTER_SHIFT_START` ו־`ROSTER_SHIFT_END` בזמן מקומי, ו־`ROSTER_CALENDAR_ID` רק אם נדרש מזהה לוח מוגדר מראש |
| עלות חשמל | `POWER_PRICE_PER_KWH` ו־`POWER_OVERHEAD_FACTOR` |
| תרגומי חדרים | `ROOM_NAMES` בצורת `room-a:חדר א,room-b:חדר ב` |

כתיבה לשירותים חיצוניים מופעלת בנפרד באמצעות `UCS_WRITE_ENABLED`, ‏`DELL_WRITE_ENABLED`, ‏`DCIM_WRITE_ENABLED` ו־`JIRA_WRITE_ENABLED`. ברירת המחדל בפריסה היא קריאה בלבד. בדקו חיבור לפני הפעלת כתיבה בסביבה המיועדת.

```bash
flask --app omegaApp integration-check ucs
flask --app omegaApp integration-check dell
flask --app omegaApp integration-check jira
flask --app omegaApp integration-check dcim
```

פתיחת תקלה מקומית זמינה גם כש־Jira אינו מוגדר. כאשר תוצאת יצירת כרטיס אינה ידועה, חיפוש מזהה הפעולה משמש לבירור ולשיוך. עיבוד העבודה הממתינה זמין דרך `flask --app omegaApp issues jira-worker --watch --interval 15` או ללא `--watch` להפעלת מנה יחידה. הפקודה `flask --app omegaApp issues jira-check` בודקת בקריאה את השדות הנדרשים. במתאם המפורש הגדירו את `JIRA_CORRELATION_FIELD` לפי השדה הזמין, את `JIRA_REQUIRED_FIELDS` לפי metadata של Jira ואת `JIRA_QUERY_TIMEZONE` לפי אזור הזמן שבו חשבון השירות מפרש JQL. `JIRA_PRIORITY_OWNER=local` מאפשר לשמור עדיפות מקומית. ניתן לשייך Epic לפי המפה `JIRA_EPIC_MAP`.

לדשבורד שמבצע אצוות גדולות אפשר להגדיר `INVENTORY_DEFERRED_BATCHES=true` ולהריץ שירות נוסף באמצעות `flask --app omegaApp inventory-worker`. הפעלה עם `--once` מטפלת במנה בריצה חד־פעמית.

`/health/ready` מציג מוכנות של סכמת SQLite. מסך הלוגים מציג סטטוס תפעולי למנהלים עם `ops.read`. הלוגים נכתבים ב־UTC ל־stdout ולקובץ נפרד לכל תהליך. `OMEGA_LOG_FILE` קובע נתיב בסיס לקבצים. בפריסה מנוהלת כדאי לאסוף stdout במערכת הרישום הארגונית ולהגדיר את תקופת השמירה לארכיונים.

ייצוא תורנויות משייך את האירוע ליום ולזהות הלוח. אם הוזנו ל־Outlook אירועי ICS מגרסה קודמת, בדקו את הייבוא המעודכן ביומן בדיקה לפני ייבוא חוזר ליומן פעיל.

### עבודה בין מסכים

דף הבית מציג תורנות לפי שעות המשמרת ואזור הזמן, תקלות פעילות ושדרוגים שדורשים תשומת לב. חיפוש של מסד מוביל לשרתים ולפאנלים שלו. בתוצאת חיפוש של שרת, במלאי ובמסך השדרוג אפשר לבדוק תקלות פעילות ומפתחות Jira לפי מספר סידורי מדויק. היסטוריית השדרוגים אישית ומוגבלת לחמש המשימות האחרונות. פתיחת דיווח מתוך שרת ממלאת את המספר הסידורי בטופס. שמירת הטופס מתבצעת בלחיצה על כפתור השליחה.

במסך התקלות אפשר לחפש לפי מזהה, שרת, מספר סידורי או מפתח Jira ולסנן לפי עדיפות, סטטוס ובקשות Jira שתוצאתן אינה ידועה או נדחתה. מסך האנרגיה מציג את כיסוי האומדנים ומפריד בין אומדן DCIM למדידות הזמינות במלאי.

### שרתי Dell PowerEdge דרך iDRAC

הגדירו את `DELL_IDRAC_TARGETS` כעצם JSON שממפה כינוי לכתובת הניהול ול־Service Tag הצפוי. הכינוי וה־Service Tag חייבים להיות ייחודיים. הגדירו חשבון iDRAC עם הרשאות קריאה בכל היעדים. אם התעודות חתומות בידי CA פנימי, הצביעו על חבילת התעודות באמצעות `DELL_IDRAC_CA`.

```bash
export DELL_IDRAC_TARGETS='{"rack-01":{"url":"https://idrac-rack-01.example","service_tag":"LAB1234"}}'
flask --app omegaApp integration-check dell --target rack-01
```

במסך האוטומציות פתחו את **שרתי Dell** וחפשו לפי כינוי או Service Tag. המערכת מאמתת את זהות השרת ומציגה דגם, מצב חשמל ובריאות, גרסת BIOS ומלאי קושחה שזמין דרך `UpdateService`. כשמלאי הרכיבים חלקי או חסר, הוא מסומן בהתאם ופרטי השרת נשארים זמינים. הבדיקה בשורת הפקודה בודקת את כל היעדים כשלא מציינים `--target`, ומחזירה שגיאה אם אחד מהם לא השיב עם מלאי מלא. [תיעוד ודוגמאות Dell Redfish](https://github.com/dell/iDRAC-Redfish-Scripting)

#### שדרוג רכיב Dell

הגדירו קטלוג חבילות מאושרות ב־`DELL_FIRMWARE_PACKAGES`. החליפו את נתוני הדוגמה בפרטי Dell Update Package שנבדקו מול הדגם, שם הרכיב המותקן וגרסת המקור. כתובת HTTPS של קובץ ה־EXE צריכה להיות נגישה מהבקר. הגדירו קובץ חתום בכתובת קבועה ללא פרטי הזדהות או פרמטרים. התוכנית קשורה לכתובת הקובץ. iDRAC מוריד את החבילה, והאפליקציה בודקת את גרסת הרכיב המותקן בסיום.

```json
[{
  "name": "bios-r760-2.1",
  "model": "PowerEdge R760",
  "component": "BIOS",
  "source_version": "2.0",
  "version": "2.1",
  "image_uri": "https://repo.example.org/firmware/bios-r760.EXE",
  "source": "DUP-001",
  "reviewed_on": "2026-01-01",
  "outage": "נדרש חלון תחזוקה לאתחול ידני"
}]
```

לאחר בדיקת הרשאות בקר iDRAC הפעילו `DELL_WRITE_ENABLED=true` בשירות וב־worker. נדרשים שרת יחיד ובריא, רכיב מותקן יחיד שניתן לעדכן ותמיכה ב־SimpleUpdate דרך HTTPS. בחרו חבילה, בדקו את התוכנית ואשרו אותה בתוך `DELL_PLAN_TTL_SECONDS` (ברירת מחדל 900 שניות). ה־worker בודק מחדש את המלאי ושולח בקשת `OnReset`. כשנדרש אתחול, המפעיל מבצע אותו בחלון התחזוקה. `FIRMWARE_TIMEOUT` הוא זמן ההמתנה בשניות, כברירת מחדל 3600. כשל לאחר שליחה דורש בדיקת המשימה ב־iDRAC לפני סגירת הבירור. [דוגמת SimpleUpdate של Dell](https://github.com/dell/iDRAC-Redfish-Scripting/blob/master/Redfish%20Python/DeviceFirmwareSimpleUpdateTransferProtocolREDFISH.py)

#### עדכון גרסת הקושחה ב־IT Advisor

לאחר גיבוי ו־`init-db`, הגדירו בשירות וב־`automation-worker` את שמות מאפייני הטקסט הקיימים בהתקנת ITA. כל מאפיין Dell מתאים לשם רכיב מדויק. לדוגמה

```sh
export DCIM_FIRMWARE_PROPERTY='UCS Bundle'
export DCIM_DELL_FIRMWARE_PROPERTIES='{"BIOS":"BIOS version","iDRAC":"Controller version"}'
```

הסנכרון דורש `DCIM_WRITE_ENABLED=true`, כתובת DCIM מוגדרת, מיפוי לרכיב והרשאת `dcim.asset_write` לבעל המשימה. כאשר סופק `DCIM_OPENAPI_FILE`, המפרט צריך לכלול גם GET ו־PATCH על נכס יחיד עם סוג תוכן JSON או JSON Patch. בדקו מול התיעוד המקומי שהכתיבה ל־`/customProperty/{name}` מתאימה להתקנה.

לאחר אימות הקושחה ה־worker שומר בקשת סנכרון בעסקה של השלמת השדרוג. הוא מחפש התאמה יחידה, מאמת סוג ומספר סידורי, שומר את מזהה הנכס ומעדכן מאפיין ריק או תואם לגרסת המקור. גרסה שונה דורשת בירור. אם גרסת היעד כבר מופיעה, קריאה חוזרת מספיקה לאימות. יש עד שלושה ניסיונות אוטומטיים, עם המתנה של 30 ו־60 שניות בין הניסיונות. במסך המעקב ניתן להחזיר עדכון שנכשל לתור לאחר בירור. שדרוג חדש לאותו רכיב מבטל עדכונים קודמים שטרם הושלמו.


## בנייה ובדיקות

נכסי הדפדפן הבנויים נכללים בחבילה. לשינוי שלהם השתמשו ב־Node.js 22 ובקובץ הנעילה של npm.

```bash
npm --prefix omegaApp ci
npm --prefix omegaApp run build
uv run --locked --extra test python -m pytest
(cd omegaApp && npx playwright install chromium)
uv run --locked --extra test npm --prefix omegaApp run test:browser
node tests/dashboard.cjs
```

בדיקות הדפדפן מפעילות שרת זמני על loopback עם מסד ייעודי. אפשר לבחור Chromium קיים באמצעות `CHROMIUM_BIN` ואת מפרש הבדיקות באמצעות `PYTHON`. תהליך ה־CI בודק את Python 3.11 ו־3.12, בנייה חוזרת של נכסי הדפדפן ובדיקת Chromium.

### מעבדת אינטגרציה ל־UCS Central ול־Jira Cloud

המעבדה מפעילה את לקוח Cisco ואת ה־worker מול סימולטור XML על HTTPS מקומי. היא צריכה `openssl` ליצירת תעודת בדיקה ומשתמשת ב־SQLite זמני. נבדקים קריאת מלאי, אישור ויישום שלבים, המתנה לאישור תחזוקה, אימות רכיב והמשך בטוח כאשר תשובת כתיבה אבדה.

```bash
uv run --locked --extra test pytest tests/test_ucs_central_lab.py -k test_ucs_lab
```

לבדיקת Jira אמיתי, פתחו אתר פיתוח ופרויקט ייעודי עם סוג כרטיס שבו זמינים תיאור ותוויות. הגדירו `OMEGA_JIRA_LAB_URL` ככתובת האתר תחת `atlassian.net`, את מפתח הפרויקט ב־`OMEGA_JIRA_LAB_PROJECT`, את מזהה סוג הכרטיס ב־`OMEGA_JIRA_LAB_ISSUE_TYPE_ID` ואת חשבון הבדיקה ב־`OMEGA_JIRA_LAB_EMAIL`. ספקו דרך מנהל הסודות את `OMEGA_JIRA_LAB_TOKEN`, שמתאים להזדהות ישירה מול כתובת האתר. [אתר פיתוח](https://go.atlassian.com/cloud-dev) · [הזדהות ל־REST](https://developer.atlassian.com/cloud/jira/platform/basic-auth-for-rest-apis/)

```bash
uv run --locked --extra test pytest tests/test_ucs_central_lab.py -k test_jira_cloud_lab_readiness
```

אחרי שבדיקת הקריאה עוברת, הבדיקה המשולבת מריצה את UCS המדומה ויוצרת כרטיס אחד אמיתי עם הקידומת `[OmegaApp lab]` בפרויקט הבדיקה. היא בודקת שיוך, הרצה חוזרת וסנכרון. הכרטיס נשאר בפרויקט לעיון. אם הוגדר `OMEGA_JIRA_LAB_TRANSITION_ID`, היא תבדוק גם את מעבר הסטטוס הזה.

```bash
OMEGA_JIRA_LAB_WRITE=1 uv run --locked --extra test pytest -s tests/test_ucs_central_lab.py -k test_jira_cloud_with_ucs_lab
```

## חיבור ל־EcoStruxure IT Advisor

ממשק ה־REST המתאים לקוד הזה הוא של **EcoStruxure IT Advisor (ITA)**. התיעוד האינטראקטיבי שמגיש שרת ה־ITA נמצא ב־`https://<ITA-host>/api/current/docs/index.html`. שם אפשר לבדוק אילו פעולות, פרמטרים ואפשרויות `include` זמינים בגרסה המותקנת וברישיון הארגוני. בהגדרת `DCIM_BASE_URL=https://<ITA-host>` האפליקציה משתמשת ב־`/api/current`. אפשר להזין גם בסיס API מלא כדי להצמיד גרסה או לעבוד דרך נתיב של proxy. [הסבר בתמיכת Schneider](https://community.se.com/t5/EcoStruxure-IT-Forum/IT-advisor-REST-API/td-p/262252) · [דוגמת קריאת נכס עם custom_properties](https://community.se.com/t5/EcoStruxure-IT-Forum/Bug-In-API-AssetID/m-p/227917/highlight/true)

לבדיקת החיבור אחרי הגדרת כתובת, חשבון שירות ותעודות CA, הריצו `flask --app omegaApp dcim-check`. הפקודה מבצעת הזדהות וחיפוש קריאה של שרת אחד. גם תוצאה ריקה תקינה. ההזדהות באמצעות `POST /authentication` מבוססת על האינטגרציה הקיימת בפרויקט.

ברירת המחדל לחיפוש היא `GET /assets/search` עם `q`, ‏`type` ו־`returnItemLimit`, לפי דוגמת לקוח פומבית ל־API v8.1. להתאמה לחוזה של ההתקנה אפשר לייצא את מפרט ה־Swagger 2 או OpenAPI 3 כ־JSON ולהגדיר `DCIM_OPENAPI_FILE` לנתיב הקובץ המקומי. בעת ההפעלה האפליקציה קוראת ממנו את שם פרמטר המגבלה, המקסימום המוצהר והתמיכה ב־`offset`. מפרט חיפוש לא נתמך מחזיר שגיאת תצורה. [מימוש החיפוש לדוגמה](https://github.com/johnatanmayer1912/dcim2/blob/b1f92ff877c20c760994b91ff9a76f02ac55ce11/dcim_app.py#L1832)

השלמה מלאה של תמונת פאנלים דורשת תחום מלאי מפורש ב־`DCIM_INVENTORY_SCOPE`, הוכחת כיסוי מלאה בהתקנת שרת ה־ITA ו־`DCIM_CONFIRMED_FULL_SCOPE=true`. הסנכרון בודק את מספר התוצאות הכולל והכפילויות. תוצאה חלקית מעדכנת את הנכסים שהוחזרו ומשמרת את היתר. סטטוס ״חסר במלאי״ מוגדר בנפרד ממצב הפאנל. ניתן להגדיר את שם מאפיין קיבולת הפאנל באמצעות `DCIM_PANEL_CAPACITY_PROPERTY`. [ארכיטקטורת השירותים](omegaApp/Architecture.md)
