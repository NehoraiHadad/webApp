import { initializeSearch } from './search/search-manager.js';

const menu = document.querySelector('#main-nav');
const toggle = document.querySelector('#menu-toggle');
const compact = matchMedia('(max-width: 1100px)');

function setMenu(open) {
    menu.classList.toggle('is-open', open);
    toggle.setAttribute('aria-expanded', String(open));
    if (open) (menu.querySelector('[aria-current]') || menu.querySelector('a')).focus();
}

setMenu(false);
toggle.addEventListener('click', () => setMenu(!menu.classList.contains('is-open')));
compact.addEventListener('change', () => setMenu(false));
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
