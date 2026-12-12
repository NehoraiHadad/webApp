import { renderServerContext } from '../../core/server-context.js';

export function appendDetail(list, label, value) {
    if (value == null || value === '') return;
    const term = document.createElement('dt');
    const description = document.createElement('dd');
    term.textContent = label;
    description.dir = 'auto';
    description.textContent = value;
    list.append(term, description);
}

function addPlan(add, job) {
    const {plan} = job;
    add('שרת פיזי ודגם', [plan.server_dn, plan.model].filter(Boolean).join(' · '));
    if (job.isDell) {
        add('רכיב', plan.component);
        add('גרסת יעד', plan.target_version);
        if (['draft', 'queued', 'running'].includes(job.status)) {
            add('אתחול', 'אם ההתקנה דורשת אתחול, יש לבצע אותו ידנית דרך כלי הניהול בחלון התחזוקה.');
        }
    } else {
        add('דומיין וגרסתו', [plan.domain, plan.domain_version].filter(Boolean).join(' · '));
        add('פרופיל שירות', plan.profile_dn);
        add('תבנית לשחזור', plan.template || 'ללא תבנית');
        add('מדיניות קושחה של התבנית', plan.template_policy?.effective_policy);
        add('מצב שרת ופרופיל', [plan.server_health, plan.profile_health, plan.domain_connection].filter(Boolean).join(' · '));
        add('מדיניות תחזוקה', plan.maintenance_policy);
    }
    add('גרסה קיימת', plan.source_version);
    add('סדר התקנה', (plan.steps || []).map(step => `${step.package} (${step.version})`).join(' → '));
    for (const component of plan.components || []) {
        add(component.relative_dn, `${component.observed} → ${component.target_version}`);
    }
    add('השבתה צפויה', plan.outage);
    add('אסמכתת תאימות', [plan.source, plan.reviewed_on].filter(Boolean).join(' · '));
    if (job.plan_expires_at && job.status === 'draft') {
        add('תוקף התכנית', new Date(job.plan_expires_at * 1000).toLocaleString('he-IL'));
    }
}

export function renderJob(form, job, service, refresh) {
    form.innerHTML = `
        <dl></dl>
        <section class="sync" hidden><h3>סנכרון DCIM</h3><dl></dl></section>
        <div data-context></div>
        <div class="automation-actions"></div>
        <p role="alert"></p>
        <div class="journal" aria-live="polite"></div>
    `;
    const list = form.querySelector('dl');
    const add = (label, value) => appendDetail(list, label, value);
    const provider = job.isDell ? 'Dell iDRAC' : 'Cisco UCS';
    add('מצב השדרוג', job.statusText);
    add('מערכת ניהול', provider);
    if (job.write_enabled === false) add('גישה', 'קריאה בלבד. אישור וביצוע שדרוג מושבתים בסביבה זו.');
    add('מספר סידורי', job.serial_number);
    add('חבילת יעד', job.data);
    add('שלב נוכחי', job.phase);
    add('הודעה', job.message);
    add('שגיאה', job.error);
    if (job.heartbeat_at) add('עודכן', new Date(job.heartbeat_at * 1000).toLocaleString('he-IL'));
    if (job.campaign_id) add('קמפיין', 'האישור מתבצע ממסך קמפיינים');
    if (job.plan) addPlan(add, job);

    const sync = job.dcim_sync;
    if (sync) {
        const section = form.querySelector('.sync');
        section.hidden = false;
        section.classList.toggle('warning', job.syncFailed);
        const syncDetails = section.querySelector('dl');
        appendDetail(syncDetails, 'מצב הרשומה', job.syncText);
        appendDetail(syncDetails, 'מזהה נכס', sync.asset_id);
        appendDetail(syncDetails, 'ניסיונות', sync.attempts);
        appendDetail(syncDetails, 'פרטים', sync.message);
    }

    renderServerContext(form.querySelector('[data-context]'), job.serial_number, { jobId: job.instance_id });
    const actions = form.querySelector('.automation-actions');
    const error = form.querySelector('[role=alert]');
    const allowed = job.allowed_actions || [];
    const id = job.instance_id;

    function action(name, label, perform, style = '') {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = style;
        button.dataset.action = name;
        button.textContent = label;
        button.onclick = async () => {
            const buttons = actions.querySelectorAll('button');
            buttons.forEach(item => { item.disabled = true; });
            error.textContent = '';
            try {
                await perform();
            } catch (failure) {
                error.textContent = failure.payload?.response || failure.message;
            } finally {
                buttons.forEach(item => { item.disabled = false; });
            }
        };
        actions.append(button);
    }

    if (allowed.includes('preview')) {
        action('preview', 'רענון תכנית מול ' + provider, async () => refresh(await service.preview(id)));
    }
    if (allowed.includes('start') && job.plan && job.plan_fingerprint) {
        action('start', 'אישור התכנית והכנסה לתור', async () => {
            await service.initiateAutomation(job);
            refresh();
        }, 'primary');
    }
    if (allowed.includes('ack') && !job.isDell) {
        action('ack', 'אישור אתחול השרת כעת', async () => {
            await service.acknowledge(job);
            refresh();
        }, 'primary');
    }
    if (allowed.includes('stop')) {
        action('stop', 'עצירת אוטומציה', async () => {
            await service.stopAutomation(id);
            refresh();
        }, 'stop');
    }
    if (sync?.can_retry) {
        action('retry-dcim', 'ניסיון נוסף לעדכון DCIM בלבד', async () => {
            const dcim_sync = await service.retryDcim(id);
            refresh({...job, dcim_sync});
        }, 'primary');
    }
    action('events', 'יומן פעולות', async () => {
        const events = await service.events(id);
        const history = document.createElement('ol');
        for (const event of events) {
            const line = document.createElement('li');
            const date = new Date(event.created_at * 1000).toLocaleString('he-IL');
            line.textContent = [date, event.phase, event.message, event.actor].filter(Boolean).join(' · ');
            history.append(line);
        }
        const journal = form.querySelector('.journal');
        journal.replaceChildren(events.length ? history : 'טרם נרשמו פעולות.');
        journal.scrollIntoView({block: 'nearest'});
    });
    if (allowed.includes('untrack')) {
        action('untrack', 'הפסקת מעקב', async () => {
            await service.untrackAutomation(id);
            refresh();
        });
    }
}
