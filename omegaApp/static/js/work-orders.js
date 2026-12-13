const orders = document.querySelector('.orders');
const search = orders.querySelector('#wo-search');
const mine = orders.querySelector('#wo-mine');
const attention = orders.querySelector('#wo-attention');
const status = orders.querySelector('#wo-status');
const groups = [...orders.querySelectorAll('.wo-order')].map(group => ({
    group,
    root: group.querySelector('.wo-task'),
    children: [...group.querySelectorAll('.wo-children .wo-task')],
    disclosure: group.querySelector('.wo-children')
}));

function filterOrders() {
    const query = search.value.trim().toLowerCase();
    const textMatch = item => item.dataset.search.toLowerCase().includes(query);
    const matches = item =>
        (!mine.checked || item.dataset.mine === '1') &&
        (!attention.checked || item.dataset.attention === '1') &&
        (!status.value || status.value === item.dataset.status);
    let count = 0;
    for (const {group, root, children, disclosure} of groups) {
        // Retain the order heading when only a subtask matches the filters.
        const parentText = textMatch(root);
        const parentMatch = parentText && matches(root);
        let shown = 0;
        for (const child of children) {
            child.hidden = !(matches(child) && (parentText || textMatch(child)));
            if (!child.hidden) shown++;
        }
        group.hidden = !parentMatch && !shown;
        group.classList.toggle('has-match', !parentMatch && shown > 0);
        if (disclosure) {
            disclosure.hidden = !shown;
            if (shown && (query || mine.checked || attention.checked || status.value)) disclosure.open = true;
        }
        count += shown + Number(parentMatch);
    }
    orders.querySelector('.wo-count').textContent = 'משימות תואמות כולל תתי־משימות · ' + count;
    orders.querySelector('#wo-no-results').hidden = count > 0;
}

if (search) {
    search.value = new URLSearchParams(location.search).get('q') || '';
    orders.querySelector('.wo-filters').addEventListener('input', filterOrders);
    orders.querySelector('#wo-clear').addEventListener('click', () => {
        search.value = status.value = '';
        mine.checked = attention.checked = false;
        filterOrders();
        search.focus();
    });
    filterOrders();
}

const clock = new Intl.DateTimeFormat('he-IL', {dateStyle:'short', timeStyle:'short'});
for (const stamp of orders.querySelectorAll('time[data-epoch]')) {
    const date = new Date(Number(stamp.dataset.epoch) * 1000);
    stamp.dateTime = date.toISOString();
    stamp.textContent = clock.format(date);
}

function setupPlanner(form) {
    form.append(document.querySelector('#wo-planner').content.cloneNode(true));
    const preset = form.elements.namedItem('template');
    if (form.dataset.server !== '1') preset.querySelector('[value=decommission]').remove();
    const sequence = form.elements.namedItem('sequence');
    const list = form.querySelector('ol');
    const add = form.querySelector('.wo-add');
    const confirmPlan = form.elements.namedItem('confirm');
    for (const option of preset.querySelectorAll('[data-checks]')) {
        const kinds = JSON.parse(option.dataset.checks);
        const available = document.querySelector('#wo-step').content.querySelector('[name=check]').options;
        if (kinds.some(kind => (kind === 'inventory' && form.dataset.asset !== '1') ||
            ![...available].some(item => item.value === kind))) {
            option.disabled = true;
            option.textContent += ' · בדיקה לא זמינה';
        }
    }
    let previous = preset.value;
    let dirty = false;

    function refresh() {
        confirmPlan.checked = false;
        add.disabled = list.children.length >= Number(list.dataset.max);
        [...list.children].forEach((row, index) => {
            row.querySelector('input').setAttribute('aria-label', 'שם שלב ' + (index + 1));
            row.querySelector('select').setAttribute('aria-label', 'אחראי לשלב ' + (index + 1));
            const check = row.querySelector('[name=check]');
            check.setAttribute('aria-label', 'אימות שלב ' + (index + 1));
            check.required = sequence.checked && index > 0;
            const remove = row.querySelector('button');
            remove.setAttribute('aria-label', 'הסרת שלב ' + (index + 1));
            remove.disabled = list.children.length === 1;
        });
    }

    function addStep(title, kind = '') {
        const row = document.querySelector('#wo-step').content.firstElementChild.cloneNode(true);
        row.querySelector('input').value = title;
        const check = row.querySelector('[name=check]');
        if (form.dataset.asset !== '1') check.querySelector('[value=inventory]').remove();
        check.value = kind;
        row.querySelector('select').value = form.dataset.owner;
        row.querySelector('button').addEventListener('click', () => {
            row.remove();
            dirty = true;
            refresh();
            add.focus();
        });
        list.append(row);
    }

    preset.addEventListener('change', () => {
        if (dirty && !window.confirm('להחליף את השלבים שערכת בשלבי התבנית?')) {
            preset.value = previous;
            return;
        }
        previous = preset.value;
        list.replaceChildren();
        const data = preset.selectedOptions[0].dataset;
        const checks = JSON.parse(data.checks || '[]');
        sequence.checked = data.sequence === '1';
        JSON.parse(data.steps).forEach((title, index) => addStep(title, checks[index]));
        dirty = false;
        refresh();
    });
    sequence.addEventListener('change', () => {
        dirty = true;
        refresh();
    });
    list.addEventListener('input', () => {
        dirty = true;
        confirmPlan.checked = false;
    });
    add.addEventListener('click', () => {
        addStep('');
        dirty = true;
        refresh();
        list.lastElementChild.querySelector('input').focus();
    });
    addStep('');
    refresh();
}

for (const plan of orders.querySelectorAll('.wo-plan')) {
    plan.addEventListener('toggle', () => setupPlanner(plan.querySelector('form')), {once:true});
}

for (const form of orders.querySelectorAll('form')) {
    form.addEventListener('submit', async event => {
        event.preventDefault();
        const button = event.submitter || form.querySelector('button:not([type=button])');
        if (button.disabled) return;
        const error = form.querySelector('[role=alert]');
        error.textContent = '';
        button.disabled = true;
        try {
            const response = await fetch(form.getAttribute('action'), {method:'POST', body:new FormData(form)});
            if (!response.ok) {
                const data = await response.json().catch(() => null);
                throw new Error(data?.error || 'הפעולה נכשלה. יש לרענן ולבדוק את מצב המשימה.');
            }
            location.reload();
        } catch (failure) {
            error.textContent = failure.message;
            button.disabled = false;
        }
    });
}
