import { escapeText } from '../modals.js';

export class DialogManager {
    constructor(modalContainer) {
        this.modalContainer = modalContainer;
    }

    showModal(title, content, configure) {
        const previous = document.activeElement;
        const wrapper = document.createElement('div');
        wrapper.className = 'modal show fade-in';
        wrapper.setAttribute('role', 'dialog');
        wrapper.setAttribute('aria-modal', 'true');
        wrapper.setAttribute('aria-label', title);
        wrapper.innerHTML = `<div class="modal-content">
            <div class="modal-header"><h3 class="modal-title"></h3>
                <button type="button" class="close-button" aria-label="סגור" data-action="cancel">&times;</button>
            </div><div class="modal-body">${content}</div></div>`;
        wrapper.querySelector('h3').textContent = title;
        this.modalContainer.appendChild(wrapper);

        return new Promise(resolve => {
            const close = value => {
                wrapper.remove();
                if (previous?.isConnected) previous.focus();
                else if (previous?.id) document.getElementById(previous.id)?.focus();
                resolve(value);
            };
            wrapper.addEventListener('click', event => {
                const action = event.target.closest('[data-action]')?.dataset.action;
                if (event.target === wrapper || action === 'cancel') close(null);
                else if (action === 'confirm') close(true);
            });
            wrapper.addEventListener('submit', event => {
                event.preventDefault();
                const form = event.target;
                if (!form.reportValidity()) return;
                const fields = {};
                for (const input of form.elements) {
                    const name = input.name || input.id;
                    if (name && !input.matches(':disabled')) fields[name] = input.value;
                }
                close(fields);
            });
            const controls = () => [...wrapper.querySelectorAll('button, input, select, textarea, a[href]')]
                .filter(el => !el.disabled && el.getClientRects().length);
            wrapper.addEventListener('keydown', event => {
                if (event.key === 'Escape') {
                    event.preventDefault();
                    close(null);
                } else if (event.key === 'Tab') {
                    const items = controls();
                    const first = items[0], last = items.at(-1);
                    if (event.shiftKey && document.activeElement === first) {
                        event.preventDefault();
                        last?.focus();
                    } else if (!event.shiftKey && document.activeElement === last) {
                        event.preventDefault();
                        first?.focus();
                    }
                }
            });
            configure?.(wrapper);
            controls()[0]?.focus();
        });
    }

    showConfirmation(title, message) {
        return this.showModal(title, `<p>${escapeText(message)}</p><div class="modal-actions">
            <button class="btn-secondary" data-action="cancel">ביטול</button>
            <button class="btn-danger" data-action="confirm">אישור</button></div>`);
    }
}
