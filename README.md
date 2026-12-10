# OmegaApp

מערכת Flask בעברית לניהול פאנלים ושרתי UCS, תורנויות צוות, תקלות וסנכרון עם DCIM ו־Jira. הממשק כולל דשבורד מלאי, חיפוש מסלולים, תור שדרוגי קושחה וצ׳אט שמסייע בחיפוש ובהכנת טיוטות.

## שדרוג מהגרסה הקודמת

**לפני מעבר ענף או משיכת העדכון בהתקנה קיימת**, עצרו את התהליכים הכותבים ושמרו עותק של תיקיות `instance/` ו־`omegaApp/data/servers/` מחוץ לעץ Git. בגרסה הקודמת חלק מקבצי הנתונים נכללו ב־Git ומעבר הענף עשוי להסיר אותם. שמרו גם את קובצי הלוואי של SQLite אם קיימים. בדקו את המיגרציה על העותק לפני השדרוג בפועל.

הגדירו את `OMEGA_INSTANCE` לנתיב מוחלט ומתמשך. מקמו בו את `omegaapp.sqlite` ואת קובצי JSON של המלאי תחת `servers/`. אפשר לקבוע נתיבים נפרדים באמצעות `OMEGA_DATABASE` ו־`SERVERS_DATA_DIR`. הפעילו `init-db` לאחר הגדרת הנתיבים. הפקודה יוצרת טבלאות חסרות ומשדרגת נתונים בעסקה. אם יש כפילויות במפתח ייחודי או רשומות ללא רשומת אב, העסקה מתבטלת. ברשומות עובדים ישנות ללא מספר עובד יופיע מזהה זמני בצורת `TEMP_<id>`.

נתוני זמן הריצה ופרטי ההתחברות הוסרו מהגרסה החדשה. אם סיסמה שהופיעה בעבר בסימנייה עדיין בתוקף, החליפו אותה במערכת המקור. גישה לגרסאות ישנות של המאגר עדיין מאפשרת לקרוא קבצים שנכללו בהן.

## התקנה מקומית

נדרשים Python 3.11 ומעלה ותיקייה ניתנת לכתיבה עבור SQLite, מפתחות ונעילות. הריצו משורש המאגר.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
export OMEGA_INSTANCE="$PWD/instance"
mkdir -p "$OMEGA_INSTANCE"
flask --app omegaApp init-db
```

ב־Windows הפעילו את הסביבה באמצעות `.venv\Scripts\activate`. ניתן להפעיל את השרת לאחר הגדרת חשבון. ליצירת גיבוב סיסמה עם הזנה מוסתרת הריצו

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

```bash
flask --app omegaApp run
```

## אוטומציות וסנכרון

הפעילו תהליך worker קבוע נוסף תחת אותו משתמש מערכת, עם אותם משתני סביבה ואותו מסד. בפריסה עם מנהל שירותים יש להגדיר הפעלה מחדש עבור שני התהליכים.

```bash
flask --app omegaApp automation-worker
```

הכנת שדרוג יוצרת טיוטה. אישור במסך האוטומציות מכניס אותה לתור. אפשר לעבד לכל היותר עבודה אחת באמצעות `automation-worker --once`. אם worker נעצר באמצע שדרוג, בהפעלה הבאה הוא מסמן את העבודה `recovery_required`. בדקו ב־UCS את הגרסה, מצב השרת והשייכות לתבנית המקורית. לאחר יישוב המצב, תעדו את התוצאה באמצעות `flask --app omegaApp resolve-automation JOB_ID --note "verification details"`.

שריון פורטים ועריכת פאנל נשמרים מקומית יחד עם הבקשה לסנכרון. כאשר DCIM אינו זמין הממשק מציג שהסנכרון ממתין. הריצו את הפקודה הבאה באופן מחזורי או אחרי שחיבור הרשת חזר. קוד יציאה שאינו אפס מציין שנותרו עדכונים ממתינים.

```bash
flask --app omegaApp sync-panel-ports
```

## הגדרות אינטגרציה

| שירות | הגדרות |
| --- | --- |
| UCS Central | `CENTRAL`, `CENTRAL_USER_NAME`, `CENTRAL_PASSWORD` |
| DCIM | `DCIM_BASE_URL` ב־HTTPS, `DCIM_USER`, `DCIM_PASSWORD`. עבור רשות אישורים פנימית הגדירו את נתיב חבילת האישורים ב־`DCIM_CA` |
| Jira | `JIRA_SERVER`, `JIRA_EMAIL`, `JIRA_API_TOKEN`, `JIRA_DEFAULT_PROJECT` |
| צ׳אט ובדיקת טקסט | `MODEL_URL` לכתובת בסיס תואמת OpenAI, `MODEL_NAME`, ולשירות שדורש הזדהות גם `MODEL_API_KEY` |
| תרגומי חדרים | `ROOM_NAMES` בצורת `room-a:חדר א,room-b:חדר ב` |

אפשר לשמור תקלות מקומיות גם כאשר Jira אינו מוגדר. אם יצירת כרטיס נקטעה לאחר שליחת הבקשה, ניסיון חוזר מחפש ב־Jira את מזהה הפעולה לפני שיוך הכרטיס.

## בנייה ובדיקות

נכסי הדפדפן הבנויים נכללים בחבילה. לשינוי שלהם השתמשו ב־Node.js 22 ובקובץ הנעילה של npm.

```bash
npm --prefix omegaApp ci
npm --prefix omegaApp run build
python -m pytest
(cd omegaApp && npx playwright install chromium)
npm --prefix omegaApp run test:browser
```

בדיקות הדפדפן מפעילות שרת זמני על loopback עם מסד ייעודי. אפשר לבחור Chromium קיים באמצעות `CHROMIUM_BIN` ואת מפרש הבדיקות באמצעות `PYTHON`. תהליך ה־CI בודק את Python 3.11 ו־3.12, בנייה חוזרת של נכסי הדפדפן ובדיקת Chromium.

## חיבור ל־EcoStruxure IT Advisor

ממשק ה־REST המתאים לקוד הזה הוא של **EcoStruxure IT Advisor (ITA)**. התיעוד האינטראקטיבי שמגיש שרת ה־ITA נמצא ב־`https://<ITA-host>/api/current/docs/index.html`. שם אפשר לבדוק אילו פעולות, פרמטרים ואפשרויות `include` זמינים בגרסה המותקנת וברישיון הארגוני. בהגדרת `DCIM_BASE_URL=https://<ITA-host>` האפליקציה משתמשת ב־`/api/current`. אפשר להזין גם בסיס API מלא כדי להצמיד גרסה או לעבוד דרך נתיב של proxy. [הסבר בתמיכת Schneider](https://community.se.com/t5/EcoStruxure-IT-Forum/IT-advisor-REST-API/td-p/262252) · [דוגמת קריאת נכס עם custom_properties](https://community.se.com/t5/EcoStruxure-IT-Forum/Bug-In-API-AssetID/m-p/227917/highlight/true)

לבדיקת החיבור אחרי הגדרת כתובת, חשבון שירות ותעודות CA, הריצו `flask --app omegaApp dcim-check`. הפקודה מבצעת הזדהות וחיפוש קריאה של שרת אחד. גם תוצאה ריקה תקינה. ההזדהות באמצעות `POST /authentication` מבוססת על האינטגרציה הקיימת בפרויקט.

ברירת המחדל לחיפוש היא `GET /assets/search` עם `q`, ‏`type` ו־`returnItemLimit`, לפי דוגמת לקוח פומבית ל־API v8.1. להתאמה לחוזה של ההתקנה אפשר לייצא את מפרט ה־Swagger 2 או OpenAPI 3 כ־JSON ולהגדיר `DCIM_OPENAPI_FILE` לנתיב הקובץ המקומי. בעת ההפעלה האפליקציה קוראת ממנו את שם פרמטר המגבלה, המקסימום המוצהר והתמיכה ב־`offset`. מפרט חיפוש לא נתמך מחזיר שגיאת תצורה. [מימוש החיפוש לדוגמה](https://github.com/johnatanmayer1912/dcim2/blob/b1f92ff877c20c760994b91ff9a76f02ac55ce11/dcim_app.py#L1832)

כאשר המפרט מצהיר על דפדוף באמצעות `offset`, סנכרון פאנלים קורא עד לדף ריק ובודק כפילויות לפני עדכון המלאי המקומי. בשאר ההתקנות הוא מעדכן רק את הפאנלים שהוחזרו. חשבון השירות צריך להיות בעל גישת קריאה לכל הפאנלים שמנהלים במערכת לפני הפעלת התאמה מלאה. הרשאת כתיבה לעריכת נכסים נבדקת בנפרד ב־ITA.
