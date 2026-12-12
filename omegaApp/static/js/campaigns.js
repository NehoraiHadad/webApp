import { fetchJson } from './core/http.js';
import { showNotification } from './core/notifications.js';

function setupCampaign(editor) {
    const fields = editor.elements;
    const options = editor.querySelector('[data-parallel]');
    const summary = editor.querySelector('output');
    const jobs = [...editor.querySelectorAll('[name=jobs]')];

    function update() {
        const parallel = fields.mode.value !== 'serial';
        if (options) {
            options.hidden = !parallel;
            fields.parallel_limit.disabled = !parallel;
            fields.reason.disabled = !parallel;
            options.querySelector('.approval-warning').hidden = fields.parallel_limit.valueAsNumber <= 5;
            options.querySelector('#mode-guidance').textContent = fields.mode.value === 'auto'
                ? 'כדי לנצל מקומות פנויים המערכת יכולה לשנות את סדר השרתים בתוך הקבוצה.'
                : 'המערכת שומרת על סדר השרתים בקבוצה וממתינה כששרת תלוי במשאב שכבר בשימוש.';
        }

        const selected = jobs.filter(job => job.checked).length;
        const size = fields.size.valueAsNumber;
        const remaining = Math.max(0, selected - 1);
        const limit = parallel ? fields.parallel_limit.valueAsNumber : 1;
        const parts = [`נבחרו ${selected} שרתים`];
        if (remaining && size > 0 && limit > 0) {
            parts.push('שרת ניסיון אחד', `קבוצות נוספות ${Math.ceil(remaining / size)}`);
            if (parallel) parts.push(`עד ${Math.min(remaining, size, limit)} במקביל`);
        }
        summary.textContent = parts.join(' · ');
        jobs[0].setCustomValidity(selected >= 2 && selected <= 100 ? '' : 'יש לבחור בין 2 ל־100 שרתים.');
        if (parallel) {
            fields.reason.setCustomValidity(fields.reason.value.trim().length < 5 ? 'יש להזין נימוק של חמישה תווים לפחות.' : '');
        }

        const start = Date.parse(fields.localStart.value);
        const end = Date.parse(fields.localEnd.value);
        fields.starts.value = start / 1000;
        fields.ends.value = end / 1000;
        fields.localEnd.setCustomValidity(end <= start || end - start > 86400000
            ? 'יש לבחור חלון תחזוקה באורך של עד 24 שעות.' : '');
    }

    editor.addEventListener('input', event => {
        const input = event.target;
        if (input.name === 'trial') {
            input.closest('tr').querySelector('[name=jobs]').checked = true;
        }
        if (input.name === 'jobs' && !input.checked) {
            input.closest('tr').querySelector('[name=trial]').checked = false;
        }
        update();
    });
    editor.addEventListener('change', update);
    update();
}

const editor = document.querySelector('#new-campaign:has([name=localStart])');
if (editor) setupCampaign(editor);

for (const stamp of document.querySelectorAll('time[data-epoch]')) {
    const date = new Date(Number(stamp.dataset.epoch) * 1000);
    stamp.dateTime = date.toISOString();
    stamp.textContent = date.toLocaleString('he-IL', {dateStyle:'short', timeStyle:'short'});
}
for (const reload of document.querySelectorAll('[data-reload]')) {
    reload.onclick = event => {
        event.preventDefault();
        location.reload();
    };
}
for (const button of document.querySelectorAll('[data-preview]')) {
    button.onclick = async () => {
        button.disabled = true;
        try {
            await fetchJson(button.dataset.preview, {method:'POST', json:{}});
            location.reload();
        } catch (error) {
            showNotification('error', error.message);
            button.disabled = false;
        }
    };
}
for (const form of document.querySelectorAll('.campaigns form')) {
    form.addEventListener('submit', async event => {
        event.preventDefault();
        const button = form.querySelector('button');
        if (button.disabled) return;
        button.disabled = true;
        try {
            const response = await fetch(form.action, {method:'POST', body:new FormData(form)});
            if (!response.ok) {
                const data = await response.json().catch(() => null);
                throw new Error(data?.message || data?.error || 'הפעולה נכשלה. יש לבדוק את מצב הקמפיין.');
            }
            location.reload();
        } catch (error) {
            showNotification('error', error.message);
            button.disabled = false;
        }
    });
}
