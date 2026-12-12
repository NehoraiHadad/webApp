# ניטור וניהול תשתיות בכרטיס נכס

בכרטיס הנכס לחצו על כפתור הניטור כדי לבקש תצפית עדכנית. נקודת הקצה `GET /api/providers/<asset_id>` זמינה למשתמשים מזוהים. היא קוראת במקביל את המקורות שהוגדרו ומחזירה לכל מקור `provider`, ‏`status` ו־`data`. ברירת המחדל היא `unconfigured`. כשל בחיבור אחד מאפשר להציג את נתוני החיבורים האחרים.

החיבורים משתמשים בזהות הנכס במרשם המקומי ומופעלים עבור נכסים במצב `active`. מספר סידורי כפול או זהות שסומנה בסתירה יחזירו `ambiguous`. אם כמה נכסים פעילים חולקים שם מארח, החיפוש מתבסס על מספר סידורי או על המיפוי שהוגדר ל־vCenter.

הגדירו את המשתנים בסביבת השרת או ב־`instance/config.py` והפעילו את התהליך מחדש. כל יעד נדרש לספק HTTPS עם אימות תעודה. בחיבור עם רשות אישורים פנימית, ציינו נתיב לקובץ CA בשדה המתאים לכל שירות. קריאות לרשת מתבצעות ישירות, ללא מעקב אחרי הפניות HTTP.

## Zabbix

- `ZABBIX_API_URL` הוא הנתיב המלא, לדוגמה `https://monitor.example.org/zabbix/api_jsonrpc.php`.
- `ZABBIX_API_TOKEN` הוא אסימון בעל גישת קריאה לנכסים ולבעיות. התוסף שולח אותו בכותרת Bearer.
- `ZABBIX_CA` הוא נתיב אופציונלי לחבילת אישורים.

היישום קורא ל־`host.get` עם שם המארח הטכני. כשחסר שם ייחודי, היישום מחפש דרך שדה המלאי `serialno_a`. אם קיים מספר סידורי בתוצאה, נדרשת התאמה מלאה למרשם. היישום מציג אם הניטור פעיל ואת מספר הבעיות הפתוחות לפי `problem.get`. שני החיפושים משתמשים ב־JSON-RPC מעל POST.

[תיעוד החיבור](https://www.zabbix.com/documentation/current/en/manual/api) · [איתור מארח](https://www.zabbix.com/documentation/current/en/manual/api/reference/host/get) · [בעיות פתוחות](https://www.zabbix.com/documentation/current/en/manual/api/reference/problem/get)

## VMware vCenter

- `VMWARE_VCENTER_URL` הוא כתובת בסיס, לדוגמה `https://vcenter.example.org`.
- `VMWARE_SESSION_ID` הוא מזהה הפעלה בתוקף של חשבון קריאה, שנוצר מחוץ ליישום. הוא נשלח בכותרת `vmware-api-session-id`. בעת תפוגה יש לעדכן את הערך בסביבת התהליך ולטעון מחדש את התצורה.
- `VMWARE_HOSTS` מאפשר למפות מספר סידורי לשם ESXi ב־vCenter, למשל `{"ABC123":"esxi-01.example.org"}`. למיפוי מפורש יש עדיפות על שם המארח במרשם.
- `VMWARE_CA` הוא נתיב אופציונלי לחבילת אישורים.

היישום קורא את `/api/vcenter/host` עם המסנן `names` ודורש תוצאה יחידה בשם המבוקש. לאחר מכן הוא קורא את `/api/vcenter/vm` עם מסנן `hosts` לפי המזהה שהוחזר. הסיכום כולל את כל המכונות שחשבון הקריאה מורשה לראות על המארח, כולל מכונות כבויות. סיכומי vCPU וזיכרון מוקצה מוצגים כאשר הנתון זמין לכל המכונות. אלו הקצאות, והן עשויות להיות שונות מניצול המשאבים בפועל.

[הפעלה](https://developer.broadcom.com/xapis/vsphere-automation-api/latest/api/session/post/) · [מארחי ESXi](https://developer.broadcom.com/xapis/vsphere-automation-api/latest/api/vcenter/host/get/) · [מכונות וירטואליות](https://developer.broadcom.com/xapis/vsphere-automation-api/latest/api/vcenter/vm/get/)

## Redfish עבור HPE iLO, Lenovo XClarity ובקרים תואמים

- `REDFISH_TARGETS` ממפה מספר סידורי לכתובת הבקר, למשל `{"ABC123":"https://ilo-01.example.org","XYZ789":"https://xcc-02.example.org"}`.
- `REDFISH_USER` ו־`REDFISH_PASSWORD` משמשים להזדהות HTTP Basic בחשבון קריאה בבקרים שהוגדרו.
- `REDFISH_CA` הוא נתיב אופציונלי לחבילת אישורים.

היישום מגלה את אוסף `Systems` דרך `/redfish/v1/`, מאמת התאמה יחידה של `SerialNumber` ומציג יצרן, דגם, מצב חשמל, בריאות וגרסת BIOS לפי זמינותם. התוסף קורא נתונים בלבד. זרימת השדרוג של Dell iDRAC משתמשת בהגדרות Dell הנפרדות.

[סכמת ComputerSystem של DMTF](https://redfish.dmtf.org/schemas/v1/ComputerSystem.json)

## NetBox DCIM ו־IPAM

- `NETBOX_URL` הוא כתובת ההתקנה ללא סיומת API, למשל `https://netbox.example.org`.
- `NETBOX_TOKEN` הוא אסימון בעל הרשאות קריאה למכשירים. אסימון v2 המתחיל ב־`nbt_` נשלח כ־Bearer ואסימון v1 נשלח כ־Token.
- `NETBOX_CA` הוא נתיב אופציונלי לחבילת אישורים.

החיפוש פונה ל־`/api/dcim/devices/` עם מסנן `serial` ומוודא שהתקבלה התאמה יחידה בעמוד מלא. כרטיס הנכס מציג את האתר, המסד, המיקום ביחידות U, התפקיד וכתובות IPv4 ו־IPv6 הראשיות, בהתאם לזמינות הנתונים ב־NetBox.

[תיעוד REST והרשאות](https://netboxlabs.com/docs/netbox/integrations/rest-api/) · [שדות התקן במפרט היצרן](https://github.com/netbox-community/netbox/blob/main/netbox/dcim/api/serializers_/devices.py)

## Dell OpenManage Enterprise

- `OME_URL` הוא כתובת הבסיס של השרת, למשל `https://ome.example.org`.
- `OME_AUTH_TOKEN` הוא ערך `X-Auth-Token` של הפעלת OME שנפתחה מחוץ ליישום. בעת תפוגה יש לעדכן אותו ולטעון מחדש את הגדרות השירות.
- `OME_CA` הוא נתיב אופציונלי לחבילת אישורים.

החיבור מבצע GET ל־`/api/DeviceService/Devices` עם מסנן OData לפי `DeviceServiceTag`. הוא מציג שם, דגם, מזהה התקן ומספר סידורי רק כאשר נמצאה התאמה מלאה אחת.

[דוגמת החיפוש של Dell](https://github.com/dell/OpenManage-Enterprise/blob/master/Python/get_device_inventory.py) · [שדות המלאי ב־OME](https://github.com/dell/OpenManage-Enterprise/blob/master/Python/get_device_list.py)

## בדיקת החיבורים

הריצו `uv run --locked --extra test python -m pytest tests/test_providers.py`. הבדיקות מפעילות מדמי HTTPS מקומיים עם תעודות בדיקה ובודקות גם סתירות זהות, מצב חסר, דחיית הפניה, תעודה לא מהימנה וכשל חלקי. את התאימות לגרסה ולהרשאות בארגון בודקים באמצעות נכס רשום בכרטיס הנכס.
