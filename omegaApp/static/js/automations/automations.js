import { AutomationModel } from './models/AutomationModel.js';
import { ServerService } from './services/ServerService.js';
import { AutomationUI } from './ui/AutomationUI.js';

const service = new ServerService();
const list = document.getElementById('job-list');
const columns = document.querySelector('.job-columns');
const message = document.getElementById('tracker-message');
const filter = document.getElementById('job-filter');
const reload = document.getElementById('job-refresh');
let jobs = [];
let timer;
let sequence = 0;

function hasActiveJob(serial) {
    return jobs.some(job => job.holdsServer &&
        job.serial_number?.trim().toUpperCase() === serial.trim().toUpperCase());
}

const ui = new AutomationUI(service, refresh, hasActiveJob);

function jobRow(job) {
    const row = document.createElement('button');
    row.type = 'button';
    row.className = 'job-grid';
    row.dataset.job = job.instance_id;
    row.onclick = () => ui.showJob(job);
    const cell = (value, title, tone) => {
        const item = document.createElement('span');
        item.textContent = value || '—';
        item.dataset.title = title;
        if (tone) item.className = tone;
        row.append(item);
        return item;
    };
    const server = cell(job.server_name, 'שרת');
    const serial = document.createElement('small');
    serial.textContent = (job.isDell ? 'Dell' : 'Cisco') + ' · ' + job.serial_number;
    server.append(serial);
    cell(job.data, 'חבילת יעד');
    const progress = job.status === 'running' ? ' · ' + job.progress + '%' : '';
    cell(job.statusText + progress, 'מצב השדרוג', job.status === 'completed' ? 'completed' : job.category);
    cell(job.syncText, 'עדכון DCIM', job.syncFailed ? 'attention' : '');
    const created = new Date(job.created_at.includes('T')
        ? job.created_at
        : job.created_at.replace(' ', 'T') + 'Z');
    cell(created.toLocaleString('he-IL', {dateStyle: 'short', timeStyle: 'short'}), 'מועד יצירה');
    return row;
}

function render() {
    const visible = jobs.filter(job => filter.value === 'all' || job.category === filter.value);
    const focused = document.activeElement.dataset.job;
    list.replaceChildren(...visible.map(jobRow));
    if (focused) [...list.children].find(row => row.dataset.job === focused)?.focus({preventScroll: true});
    columns.hidden = !visible.length;
    message.textContent = visible.length ? '' : jobs.length
        ? 'אין שדרוגים במצב שנבחר.'
        : 'אין שדרוגים במעקב. כדי לבדוק תכנית שדרוג, בחרו בסוג השרת למעלה.';
}

async function refresh() {
    clearTimeout(timer);
    const current = ++sequence;
    reload.disabled = true;
    let delay = 10000;
    try {
        const data = await service.fetchAutomations();
        if (current !== sequence) return;
        jobs = Object.values(data).map(item => new AutomationModel(item))
            .sort((first, second) => second.created_at.localeCompare(first.created_at));
        render();
        ui.updateSync(jobs);
    } catch {
        if (current !== sequence) return;
        delay = 30000;
        message.textContent = 'טעינת השדרוגים נכשלה. הנתונים המוצגים עשויים להיות לא עדכניים.';
    } finally {
        if (current === sequence) {
            reload.disabled = false;
            timer = setTimeout(refresh, delay);
        }
    }
}

reload.onclick = refresh;
filter.onchange = render;
refresh();
