import { appUrl, fetchJson } from '../core/http.js';

function enableLookup(form) {
    const input = form.elements.query;
    const type = form.elements.type;
    const results = document.querySelector('#lookup-results');
    const status = document.querySelector('#lookup-status');
    let timer;
    let controller;

    function clear() {
        clearTimeout(timer);
        controller?.abort();
        results.replaceChildren();
        status.textContent = '';
    }

    function group(label, items, format) {
        if (!items.length) return;
        const heading = document.createElement('h3');
        heading.textContent = label;
        results.append(heading);
        for (const item of items) {
            const link = document.createElement('a');
            link.href = item.url;
            link.textContent = format(item);
            link.dir = 'auto';
            results.append(link);
        }
    }

    async function lookup(query) {
        const request = new AbortController();
        controller = request;
        status.textContent = 'מתבצע חיפוש…';
        try {
            const data = await fetchJson(appUrl('lookup?') + new URLSearchParams({q: query}), {
                signal: request.signal
            });
            if (request.signal.aborted) return;
            const count = data.assets.length + data.issues.length;
            status.textContent = count ? 'תוצאות מובילות · ' + count : 'לא נמצאו נכסים או תקלות מתאימים';
            group('נכסים', data.assets, asset => [...new Set([asset.name, asset.serial])].join(' · '));
            group('תקלות', data.issues, issue => issue.key + ' · ' + issue.name);
        } catch {
            if (!request.signal.aborted) status.textContent = 'החיפוש נכשל. אפשר לנסות שוב.';
        }
    }

    function update(immediate = false) {
        clear();
        const all = type.value === 'all';
        input.placeholder = all ? 'נכס או תקלה' : 'שם או סריאל';
        input.setAttribute('aria-label', all ? 'שם, מספר סידורי או תקלה' : 'שם או מספר סידורי');
        if (!all) return;
        const query = input.value.trim();
        if (query.length < 2 || query.length > 128) {
            status.textContent = 'לחיפוש בנכסים ובתקלות יש להזין בין 2 ל־128 תווים. לחיפוש ב־DCIM בחרו שרת או מסד.';
            return;
        }
        timer = setTimeout(() => lookup(query), immediate ? 0 : 260);
    }

    input.addEventListener('input', () => update());
    type.addEventListener('change', () => update());
    form.addEventListener('submit', event => {
        if (type.value !== 'all') return;
        event.preventDefault();
        update(true);
    });
    const dialog = form.closest('dialog');
    input.addEventListener('keydown', event => {
        if (event.key === 'Escape' && !event.isComposing) {
            event.preventDefault();
            dialog.close();
        }
    });
    dialog.addEventListener('close', () => {
        form.reset();
        input.setCustomValidity('');
        update();
    });
    update();
}

export function initializeSearch() {
    for (const form of document.querySelectorAll('.asset-search')) {
        const input = form.elements.query;
        input.addEventListener('input', () => input.setCustomValidity(''));
        form.addEventListener('submit', event => {
            input.value = input.value.trim();
            if (!input.value) {
                event.preventDefault();
                input.setCustomValidity('יש להזין ערך לחיפוש');
                input.reportValidity();
            }
        });
    }
    enableLookup(document.querySelector('#searchForm'));
}
