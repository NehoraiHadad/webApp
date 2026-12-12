import { appUrl, fetchJson } from './core/http.js';

const providerNames = {
    vmware: 'VMware', zabbix: 'Zabbix', redfish: 'Redfish',
    netbox: 'NetBox', ome: 'Dell OpenManage Enterprise',
};
const messages = {
    unconfigured: 'החיבור טרם הוגדר',
    not_found: 'השרת לא נמצא',
    ambiguous: 'נמצאה יותר מהתאמה אחת',
    unavailable: 'המערכת אינה זמינה',
    missing_identity: 'חסרים נתוני זיהוי',
    identity_mismatch: 'זיהוי השרת שונה מהרשום במלאי',
    configuration_error: 'נדרשת בדיקת הגדרות החיבור',
    unauthorized: 'הגישה למערכת נדחתה',
};
const fields = {
    site: 'אתר', rack: 'מסד', role: 'תפקיד', ipv4: 'IPv4', ipv6: 'IPv6', position: 'מיקום במסד',
    management_state: 'מצב ניהול', device_id: 'מזהה מכשיר',
    name: 'שם', monitored: 'ניטור פעיל', alerts: 'התראות',
    power_state: 'מצב חשמל', connection_state: 'חיבור', vm_count: 'מכונות וירטואליות',
    running_vms: 'מכונות פועלות', cpu_count: 'מעבדים וירטואליים', memory_mib: 'זיכרון מוקצה (MiB)',
    manufacturer: 'יצרן', serial: 'מספר סידורי', model: 'דגם', bios_version: 'גרסת BIOS', health: 'בריאות',
};

function showProvider(result) {
    const block = document.createElement('div');
    const title = document.createElement('h3');
    title.textContent = providerNames[result.provider] || result.provider;
    block.append(title);
    if (result.status !== 'ok') {
        block.append(messages[result.status] || 'טעינת נתוני המערכת נכשלה');
        return block;
    }
    const details = document.createElement('dl');
    for (const [key, label] of Object.entries(fields)) {
        const value = result.data[key];
        if (value == null) continue;
        const term = document.createElement('dt');
        const description = document.createElement('dd');
        term.textContent = label;
        description.dir = 'auto';
        description.textContent = typeof value === 'boolean' ? (value ? 'כן' : 'לא') : value;
        details.append(term, description);
    }
    block.append(details);
    return block;
}

const inspect = document.getElementById('asset-inspect');
inspect?.addEventListener('click', async () => {
    const result = document.getElementById('asset-telemetry');
    inspect.disabled = true;
    result.textContent = 'טוען נתונים…';
    try {
        const {providers} = await fetchJson(appUrl('api/providers/' + encodeURIComponent(inspect.dataset.id)));
        result.replaceChildren(...providers.map(showProvider));
        if (!providers.length) result.textContent = 'טרם הוגדרו חיבורים.';
    } catch {
        result.textContent = 'טעינת נתוני הניטור נכשלה. אפשר לנסות שוב.';
    } finally {
        inspect.disabled = false;
    }
});

const form = document.getElementById('asset-edit');
if (form) {
    const {state, note, retired_on: retired} = form.elements;
    const wasRetired = state.value === 'retired';
    const status = form.querySelector('[role=status]');
    function validateState() {
        const retiring = state.value === 'retired';
        retired.closest('label').hidden = !retiring;
        retired.required = retiring;
        note.required = retiring !== wasRetired;
        status.textContent = note.required ? 'יש לציין סיבה לשינוי מצב השירות.' : '';
    }
    state.onchange = validateState;
    validateState();
    form.onsubmit = async event => {
        event.preventDefault();
        const submit = form.querySelector('[type=submit]');
        submit.disabled = true;
        status.textContent = 'שומר…';
        const data = Object.fromEntries(new FormData(form));
        data.revision = Number(form.dataset.revision);
        if (data.state !== 'retired') data.retired_on = null;
        try {
            await fetchJson(form.action, {method: 'POST', json: data});
            location.reload();
        } catch (error) {
            status.textContent = error.message;
            submit.disabled = false;
        }
    };
}

const dateFormat = new Intl.DateTimeFormat('he-IL', {dateStyle: 'medium', timeStyle: 'short'});
for (const time of document.querySelectorAll('.asset-page time')) {
    const value = time.dateTime;
    const date = new Date(value.includes('T') ? value : value.replace(' ', 'T') + 'Z');
    if (Number.isFinite(date.getTime())) time.textContent = dateFormat.format(date);
}
