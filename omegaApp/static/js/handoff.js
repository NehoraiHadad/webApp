import { fetchJson } from './core/http.js';

document.querySelector('#print-shift').addEventListener('click', () => window.print());

const form = document.querySelector('#note-form');
form?.addEventListener('submit', async event => {
    event.preventDefault();
    const button = form.querySelector('button');
    const status = form.querySelector('[role="status"]');
    if (button.disabled) return;
    const json = Object.fromEntries(new FormData(form));
    if (!json.body.trim()) {
        status.textContent = 'יש לכתוב הערה לפני השמירה';
        return;
    }
    button.disabled = true;
    form.elements.body.readOnly = true;
    status.textContent = 'שומר את ההערה…';
    try {
        await fetchJson(form.action, { method: 'POST', json, signal: AbortSignal.timeout(20000) });
        form.reset();
        location.replace('?'+ new URLSearchParams({date: json.date}));
    } catch (error) {
        status.textContent = error.status === 409 ? error.message : 'השמירה לא אושרה. אפשר לנסות שוב.';
        button.disabled = false;
        form.elements.body.readOnly = false;
    }
});
