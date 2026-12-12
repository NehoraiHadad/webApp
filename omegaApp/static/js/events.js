import { appUrl, fetchJson } from './core/http.js';

const list = document.querySelector('#activity-list');
const settings = document.querySelector('#event-settings');
const views = document.querySelectorAll('.activity-views button');
const area = document.querySelector('#activity-area');
const status = document.querySelector('#feed-status');
const older = document.querySelector('#older-events');
const markPage = document.querySelector('#read-page');
const areaLabels = Object.fromEntries([...area.options].map(item => [item.value, item.text]));
const rules = Object.fromEntries([...settings.querySelectorAll('[name=rules]')]
    .map(input => [input.value, input.parentElement.textContent.trim()]));
const states = {
    created: 'נוצרה רשומה', edited: 'עדכון פרטים', open: 'פתוחה', in_progress: 'בטיפול',
    resolved: 'נפתרה', high: 'עדיפות גבוהה', medium: 'עדיפות בינונית', low: 'עדיפות נמוכה',
    linked: 'קישור ל־Jira', unknown: 'תוצאה לא ידועה', rejected: 'בקשה נדחתה',
    pending: 'בהמתנה', draft: 'טיוטה', queued: 'בתור', running: 'בביצוע', stopping: 'בעצירה',
    stopped: 'נעצר', completed: 'הושלם', recovery_required: 'נדרשת בדיקת מפעיל',
    review_required: 'דרושה בדיקה חוזרת', failed: 'נכשל', awaiting_ack: 'נדרש אישור',
    dell_waiting_reset: 'דרוש אתחול ידני', acknowledged: 'ניתן אישור',
    syncing: 'בסנכרון', synced: 'סונכרן', superseded: 'הוחלף', conflict: 'התנגשות',
    capacity: 'תפוסה גבוהה', terminal: 'סנכרון הופסק', not_found: 'חסר ב־DCIM',
    success: 'עודכן', error: 'שגיאה', active: 'בשירות', missing: 'חסר במלאי',
    maintenance: 'תחזוקה', onboarding: 'בקליטה', retired: 'יצא משירות'
};
const localTime = new Intl.DateTimeFormat('he-IL', { dateStyle: 'short', timeStyle: 'short' });
let view = 'audit';
let request;
let items = [];

function node(tag, text) {
    const el = document.createElement(tag);
    el.textContent = text;
    return el;
}

function entry(item) {
    const row = node('li', '');
    row.className = 'activity-entry';
    const body = node('div', '');
    const label = item.area === 'issues' ? '#' + item.entity_id + ' ' : '';
    const link = node('a', areaLabels[item.area] + ' · ' + label + (item.subject || item.entity_id));
    link.href = item.url;
    body.append(link);
    const transition = [item.previous, item.state].filter(Boolean).map(key => states[key] || key).join(' ← ');
    body.append(node('p', item.rule ? rules[item.rule] + ' · ' + transition : transition));
    if (item.incident) {
        const issue = node('a', 'מעבר לתקלה #' + item.issue_id);
        issue.href = item.incident;
        body.append(issue);
    }
    const time = localTime.format(new Date(item.created_at.replace(' ', 'T') + 'Z'));
    body.append(node('small', time + ' · ' + (item.actor === 'system' ? 'מערכת' : item.actor)));
    row.append(body);
    if (item.unread) {
        row.dataset.unread = '';
        const button = node('button', 'סימון כנקראה');
        button.className = 'btn btn-secondary';
        button.addEventListener('click', () => mark([item.id], button));
        row.append(button);
    }
    return row;
}

function updated(unread) {
    document.querySelector('#activity-total').textContent = '(' + unread + ')';
    document.dispatchEvent(new CustomEvent('events:unread', { detail: { unread } }));
}

async function load(before) {
    request?.abort();
    request = new AbortController();
    const { signal } = request;
    const params = new URLSearchParams({ view, area: area.value });
    if (before) params.set('before', before);
    status.textContent = 'טעינת אירועים…';
    markPage.disabled = older.disabled = true;
    if (!before) {
        list.replaceChildren();
        items = [];
        older.hidden = true;
    }
    try {
        const data = await fetchJson(appUrl('events/feed?') + params, { signal });
        if (signal.aborted) return;
        items.push(...data.items);
        list.append(...data.items.map(entry));
        older.hidden = !data.more;
        status.textContent = items.length ? '' : 'אין אירועים בתצוגה זו.';
        updated(data.unread);
    } catch {
        if (!signal.aborted) status.textContent = 'טעינת האירועים נכשלה. ניתן לנסות לרענן.';
    } finally {
        if (!signal.aborted) {
            older.disabled = false;
            markPage.disabled = !items.some(item => item.unread);
        }
    }
}

async function mark(ids, button) {
    button.disabled = true;
    try {
        for (let i = 0; i < ids.length; i += 300) {
            const data = await fetchJson(appUrl('events/read'), {
                method: 'POST', json: {ids: ids.slice(i, i + 300)}
            });
            updated(data.unread);
        }
        await load();
    } catch {
        status.textContent = 'סימון ההתראות נכשל.';
        button.disabled = false;
    }
}

settings.addEventListener('submit', async event => {
    event.preventDefault();
    const result = document.querySelector('#settings-status');
    const form = new FormData(settings);
    const json = { rules: form.getAll('rules'), auto_issue: form.has('auto_issue') };
    const submit = settings.querySelector('button');
    submit.disabled = true;
    try {
        await fetchJson(appUrl('events/rules'), {method: 'POST', json});
        result.textContent = 'ההגדרות נשמרו';
        await load();
    } catch {
        result.textContent = 'שמירת ההגדרות נכשלה';
    } finally {
        submit.disabled = false;
    }
});
for (const button of views) {
    button.addEventListener('click', () => {
        for (const option of views) option.setAttribute('aria-pressed', String(option === button));
        view = button.dataset.view;
        load();
    });
}
area.addEventListener('change', () => load());
document.querySelector('#refresh-events').addEventListener('click', () => load());
older.addEventListener('click', () => load(items.at(-1).id));
markPage.addEventListener('click', () => mark(items.filter(item => item.unread).map(item => item.id), markPage));
load();
