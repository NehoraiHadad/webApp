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

for (const form of orders.querySelectorAll('form')) {
    form.addEventListener('submit', async event => {
        event.preventDefault();
        const button = form.querySelector('button');
        if (button.disabled) return;
        const error = form.querySelector('[role=alert]');
        error.textContent = '';
        button.disabled = true;
        try {
            const response = await fetch(form.action, {method:'POST', body:new FormData(form)});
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
