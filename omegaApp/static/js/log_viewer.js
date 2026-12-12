import { fetchJson } from './core/http.js';
import { logHeader, LogCharts } from './features/log_viewer/LogCharts.js';


function highlightedText(container, value, keyword) {
    if (!keyword) {
        container.textContent = value;
        return;
    }
    const escaped = keyword.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    let offset = 0;
    for (const match of value.matchAll(new RegExp(escaped, 'giu'))) {
        container.append(document.createTextNode(value.slice(offset, match.index)));
        const marked = document.createElement('mark');
        marked.className = 'highlight';
        marked.textContent = match[0];
        container.append(marked);
        offset = match.index + match[0].length;
    }
    container.append(document.createTextNode(value.slice(offset)));
}

function renderLogs(target, groups, keyword) {
    const fragment = document.createDocumentFragment();
    let total = 0;
    for (const [date, logs] of Object.entries(groups)) {
        const heading = document.createElement('div');
        heading.className = 'log-date';
        heading.textContent = date;
        fragment.append(heading);
        for (const log of logs) {
            const row = document.createElement('div');
            row.className = 'log-line';
            const severity = log.match(logHeader)?.[3];
            if (severity) row.classList.add(`severity-${severity.toLowerCase()}`);
            highlightedText(row, log, keyword);
            fragment.append(row);
            total += 1;
        }
    }
    target.replaceChildren(fragment);
    document.dispatchEvent(new CustomEvent('logsUpdated', { detail: groups }));
    return total;
}

document.addEventListener('DOMContentLoaded', () => {
    const form = document.getElementById('log-search-form');
    const results = document.getElementById('logResults');
    const status = document.getElementById('log-load-status');
    const fields = form.elements;
    const checkboxes = [...form.querySelectorAll('[name="severity"]')];
    const stateKey = `omega.logs.${document.documentElement.dataset.user}`;
    let activeRequest;

    if (typeof Chart === 'function') new LogCharts();
    fields.startDate.value = form.dataset.start;
    fields.endDate.value = form.dataset.today;
    let saved;
    try {
        saved = JSON.parse(sessionStorage.getItem(stateKey));
        if (saved) {
            for (const name of ['keyword', 'lineCount', 'startDate', 'endDate']) {
                fields[name].value = saved[name] ?? fields[name].value;
            }
            for (const checkbox of checkboxes) {
                checkbox.checked = saved.severity?.includes(checkbox.value) ?? true;
            }
        }
    } catch {
        sessionStorage.removeItem(stateKey);
    }

    async function load(today) {
        activeRequest?.abort();
        const controller = new AbortController();
        activeRequest = controller;
        const params = Object.fromEntries(new FormData(form));
        params.severity = checkboxes.filter(box => box.checked).map(box => box.value);
        const url = new URL(today ? form.dataset.todayUrl : form.dataset.searchUrl, document.baseURI);
        url.search = new URLSearchParams({
            lineCount: params.lineCount,
            ...(today ? {} : {
                keyword: params.keyword,
                start_date: params.startDate,
                end_date: params.endDate,
                severities: params.severity.join(',')
            })
        });

        results.setAttribute('aria-busy', 'true');
        status.textContent = 'טוען לוגים…';
        try {
            const payload = await fetchJson(url, { signal: controller.signal });
            if (controller.signal.aborted) return;
            let groups = payload.results;
            if (today) {
                groups = { [form.dataset.today]: payload.logs.filter(log =>
                    params.severity.length === 0 || params.severity.includes(log.match(logHeader)?.[3])) };
            }
            const total = renderLogs(results, groups, today ? '' : params.keyword);
            status.textContent = total ? `${total} אירועים` : 'לא נמצאו לוגים מתאימים';
            sessionStorage.setItem(stateKey, JSON.stringify({ ...params, today }));
        } catch (error) {
            if (!controller.signal.aborted) status.textContent = error.message;
        } finally {
            if (activeRequest === controller) results.setAttribute('aria-busy', 'false');
        }
    }

    form.addEventListener('submit', event => {
        event.preventDefault();
        load(false);
    });
    document.getElementById('showTodayBtn').addEventListener('click', () => load(true));
    document.getElementById('copyLogsBtn').addEventListener('click', async () => {
        try {
            await navigator.clipboard.writeText(results.innerText);
            status.textContent = 'הלוגים הועתקו';
        } catch {
            status.textContent = 'העתקת הלוגים נכשלה';
        }
    });
    document.getElementById('downloadLogsBtn').addEventListener('click', () => {
        const url = URL.createObjectURL(new Blob([results.innerText], { type: 'text/plain;charset=utf-8' }));
        const link = document.createElement('a');
        link.href = url;
        link.download = 'logs.txt';
        link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
    load(saved?.today ?? true);
});

document.addEventListener('DOMContentLoaded', () => {
    const panel = document.getElementById('operation-status');
    if (!panel) return;
    const target = document.getElementById('operation-details');
    const button = document.getElementById('refresh-operation-status');
    async function refresh() {
        if (button.disabled) return;
        button.disabled = true;
        target.textContent = 'טוען סטטוס…';
        try {
            const report = await fetchJson(panel.dataset.url);
            const rows = [
                ['סכמת מסד', report.database.ready ? 'עדכנית' : 'דורשת שדרוג'],
                ...Object.entries(report.integrations).map(([key, service]) => [
                    { ucs: 'UCS', dell: 'Dell iDRAC', dcim: 'DCIM', jira: 'Jira', model: 'מודל' }[key] || key,
                    service.configured
                        ? (service.write_enabled ? 'כתיבה מופעלת' : 'מוגדר')
                        : ({contract_error: 'מפרט API לא תקין', configuration_error: 'הגדרה לא תקינה'}[service.state] || 'הגדרה חסרה'),
                ]),
                ['עדכון מלאי פאנלים', report.panel_inventory?.finished_at || 'אין תמונת מלאי'],
                ...(report.worker_heartbeats || []).map(worker => [
                    {
                        ucs: 'תהליך שדרוגי Cisco ו־Dell', jira: 'תהליך Jira',
                        panel_sync: 'תהליך סנכרון פאנלים', inventory: 'תהליך אצוות מלאי',
                    }[worker.worker] || worker.worker,
                    new Date(worker.last_seen_at * 1000).toISOString(),
                ]),
                ...Object.entries(report.queues || {}).map(([key, counts]) => [
                    { automations: 'אוטומציות', firmware_sync: 'סנכרון קושחה ל־DCIM', panel_sync: 'סנכרון פאנלים', jira_creations: 'יצירת כרטיסי Jira', inventory_batches: 'אצוות מלאי' }[key] || key,
                    Object.entries(counts).map(([status, count]) => `${status}: ${count}`).join(' · ') || 'אין פריטים',
                ]),
            ];
            const list = document.createElement('dl');
            for (const [label, value] of rows) {
                const term = document.createElement('dt');
                const description = document.createElement('dd');
                term.textContent = label;
                description.textContent = value;
                list.append(term, description);
            }
            target.replaceChildren(list);
        } catch (error) {
            target.textContent = error.message;
        } finally {
            button.disabled = false;
        }
    }
    panel.addEventListener('toggle', () => {
        if (panel.open) refresh();
    });
    button.addEventListener('click', refresh);
});
