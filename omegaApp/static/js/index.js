import { appUrl, fetchJson } from './core/http.js';
import { initializeSearch } from './search/search-manager.js';

const menu = document.querySelector('#main-nav');
const toggle = document.querySelector('#menu-toggle');


function setMenu(open) {
    menu.classList.toggle('is-open', open);
    toggle.setAttribute('aria-expanded', String(open));
    if (open) (menu.querySelector('[aria-current]') || menu.querySelector('a')).focus();
}

setMenu(false);
toggle.addEventListener('click', () => setMenu(!menu.classList.contains('is-open')));

for (const type of ['click', 'focusin']) {
    document.addEventListener(type, event => {
        if (!toggle.contains(event.target) && !menu.contains(event.target)) setMenu(false);
    });
}

function setupDialog(opener, dialog) {
    const open = () => {
        setMenu(false);
        dialog.showModal();
        dialog.querySelector('input')?.focus();
    };
    opener.addEventListener('click', open);
    dialog.querySelector('.dialog-heading button').addEventListener('click', () => dialog.close());
    dialog.addEventListener('click', event => {
        if (event.target !== dialog) return;
        const rect = dialog.getBoundingClientRect();
        if (event.clientX < rect.left || event.clientX > rect.right ||
            event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
    });
    return open;
}

const openSearch = setupDialog(document.querySelector('#openSearchBtn'), document.querySelector('#searchContainer'));
const openGuide = setupDialog(document.querySelector('#open-guide'), document.querySelector('#app-guide'));

document.addEventListener('keydown', event => {
    if (event.defaultPrevented || event.isComposing || event.repeat) return;
    if (event.key === 'Escape' && menu.classList.contains('is-open')) {
        setMenu(false);
        toggle.focus();
        return;
    }
    if (document.querySelector('dialog[open]') || event.altKey) return;
    if ((event.ctrlKey || event.metaKey) && event.code === 'KeyK') {
        event.preventDefault();
        openSearch();
    }
    if (event.shiftKey && !event.metaKey && !event.ctrlKey && event.code === 'KeyR' &&
        !event.target.closest('input, textarea, select, [contenteditable]')) openGuide();
});

initializeSearch();
for (const message of document.querySelectorAll('.flash-message')) {
    message.addEventListener('click', () => message.remove());
    setTimeout(() => message.remove(), 8000);
}

const themeButton = document.querySelector('#theme-toggle');
const root = document.documentElement;
themeButton.setAttribute('aria-pressed', String(root.dataset.theme === 'dark'));
themeButton.addEventListener('click', () => {
    const dark = root.dataset.theme !== 'dark';
    root.dataset.theme = dark ? 'dark' : 'light';
    themeButton.setAttribute('aria-pressed', String(dark));
    try {
        localStorage.setItem('omega-theme', root.dataset.theme);
    } catch { /* Keep this page's choice when storage is unavailable. */ }
});

const eventsLink = document.querySelector('#event-center');
function showUnread({unread}) {
    eventsLink.title = 'מרכז אירועים';
    const badge = eventsLink.querySelector('span');
    badge.hidden = !(unread > 0);
    badge.textContent = unread > 99 ? '99+' : String(unread);
    eventsLink.setAttribute('aria-label', unread ? `מרכז אירועים, ${unread} טרם נקראו` : 'מרכז אירועים');
}

let unreadRequest;
document.addEventListener('events:unread', event => {
    unreadRequest?.abort();
    showUnread(event.detail);
});
async function refreshUnread() {
    unreadRequest?.abort();
    if (document.hidden) return;
    const controller = new AbortController();
    unreadRequest = controller;
    try {
        const counts = await fetchJson(appUrl('events/unread'), {signal: controller.signal});
        if (!controller.signal.aborted) showUnread(counts);
    } catch {
        if (!controller.signal.aborted) eventsLink.title = 'מספר האירועים לא עודכן';
    }
}

refreshUnread();
document.addEventListener('visibilitychange', refreshUnread);
setInterval(refreshUnread, 60000);
