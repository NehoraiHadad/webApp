import { fetchJson } from './core/http.js';
import { showNotification } from './core/notifications.js';

const editor = document.getElementById('new-campaign');
if (editor?.elements.localStart) {
    editor.addEventListener('change', event => {
        if (event.target.name === 'trial') {
            event.target.closest('tr').querySelector('[name=jobs]').checked = true;
        }
    });
    editor.addEventListener('submit', () => {
        editor.elements.starts.value = Date.parse(editor.elements.localStart.value) / 1000;
        editor.elements.ends.value = Date.parse(editor.elements.localEnd.value) / 1000;
    });
}
for (const stamp of document.querySelectorAll('time[data-epoch]')) {
    stamp.textContent = new Date(Number(stamp.dataset.epoch) * 1000).toLocaleString('he-IL');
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
for (const form of document.querySelectorAll('.work-screen form')) {
    form.addEventListener('submit', async event => {
        event.preventDefault();
        const button = form.querySelector('button');
        button.disabled = true;
        try {
            const response = await fetch(form.action, {method:'POST', body:new FormData(form)});
            if (!response.ok) throw new Error((await response.json()).error);
            location.reload();
        } catch (error) {
            showNotification('error', error.message);
            button.disabled = false;
        }
    });
}
