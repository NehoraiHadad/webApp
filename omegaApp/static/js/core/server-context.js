import { appUrl, can, fetchJson } from './http.js';

const jobLabels = {
    draft: 'טיוטה', pending: 'ממתין', queued: 'בתור', running: 'בביצוע',
    stopping: 'בעצירה', stopped: 'נעצר', completed: 'הושלם', failed: 'נכשל',
    review_required: 'נדרשת בדיקה', recovery_required: 'נדרש בירור מול השרת'
};
const syncLabels = {
    pending: 'ממתין', syncing: 'בסנכרון', synced: 'אומת',
    failed: 'נכשל', conflict: 'דורש בדיקה', superseded: 'הוחלף'
};

function element(tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
}

function link(text, path, params) {
    const anchor = element('a', text);
    anchor.href = appUrl(path) + '?' + new URLSearchParams(params);
    return anchor;
}

function issueList(context, issueId) {
    const list = document.createElement('ul');
    for (const issue of context.issues) {
        if (issue.id === issueId) continue;
        const item = document.createElement('li');
        const title = [issue.jira_key || '#' + issue.id, issue.description].join(' · ');
        item.append(link(title, 'issues/', { issue: issue.id }));
        if (issue.priority === 'high') item.prepend(element('strong', 'עדיפות גבוהה '));
        list.append(item);
    }
    return list;
}

function upgradeList(context) {
    const list = document.createElement('ul');
    for (const job of context.upgrades) {
        const fields = [
            job.provider === 'dell' ? 'Dell' : 'Cisco',
            job.package, jobLabels[job.status] || job.status,
            syncLabels[job.dcim_status] && 'DCIM ' + syncLabels[job.dcim_status],
            job.created_at?.slice(0, 10)
        ];
        const item = element('li', fields.filter(Boolean).join(' · '));
        list.append(item);
    }
    return list;
}

export async function renderServerContext(container, serial, { issueId, source, jobId } = {}) {
    if (!container) return;
    const key = String(serial || '').trim();
    container.replaceChildren();
    if (!key || /^(unknown|none|n\/?a|null|[-—]+)$/i.test(key)) return;
    const section = document.createElement('section');
    section.className = 'server-context';
    section.setAttribute('aria-label', 'פעילות בשרת');
    section.setAttribute('aria-live', 'polite');
    container.append(section);
    const actions = document.createElement('div');
    if (source === 'issues') {
        actions.append(link('פתיחה במלאי', 'dashboard', { serial: key }));
    } else {
        actions.append(link('כל התקלות בשרת', 'issues/', { serial: key }));
        if (can('issues.edit')) actions.append(link('דיווח תקלה', 'issues/', { serial: key, create: 1 }));
    }
    section.append(actions);
    try {
        const data = await fetchJson(appUrl('api/server-context?') + new URLSearchParams({ serial: key }));
        if (data.identity?.asset_id) {
            const detail = element('a', 'כרטיס שרת');
            detail.href = appUrl('assets/' + encodeURIComponent(data.identity.asset_id));
            actions.prepend(detail);
        }
        const issues = issueList(data, issueId);
        section.prepend(element('h4', 'תקלות פתוחות בשרת · ' + data.open_issue_count));
        if (issues.childElementCount) actions.before(issues);
        data.upgrades = data.upgrades.filter(job => job.instance_id !== jobId);
        if (data.upgrades.length) {
            actions.before(element('h4', 'השדרוגים האחרונים שלי'), upgradeList(data));
            if (source === 'issues') {
                actions.append(link('בדיקת קושחה', 'automations/', {
                    serial: key, provider: data.upgrades[0].provider
                }));
            }
        }
    } catch {
        section.prepend(element('p', 'טעינת היסטוריית השרת נכשלה'));
    }
}
