import { AutomationModel } from '../models/AutomationModel.js';
import { getBookmarkInstructionsHTML } from './templates/bookmarkTemplate.js';
import { renderJob } from './details.js';
import { renderUpgrade } from './serverUpgrade.js';
import { renderTextCheck } from './templates/textCheckTemplate.js';

export class AutomationUI {
    constructor(service, refresh, hasActiveJob) {
        this.service = service;
        this.refresh = refresh;
        this.hasActiveJob = hasActiveJob;
        this.modal = document.getElementById('modal');
        this.modal.querySelector('.modal-close').onclick = () => this.modal.close();
        this.modal.addEventListener('close', () => {
            if (!this.modal.open) {
                this.modal.querySelector('form').replaceWith(document.createElement('form'));
                this.selectedJob = null;
            }
        });
        document.querySelectorAll('.operations [data-id]').forEach(card => {
            card.onclick = () => this.openCard(card);
        });
        const query = new URLSearchParams(window.location.search);
        const provider = query.get('provider');
        const serial = query.get('serial')?.trim();
        if (serial && serial.length <= 64 && ['ucs', 'dell'].includes(provider)) {
            const id = provider === 'dell' ? 'dell' : '1';
            this.openCard(document.querySelector(`.operations [data-id="${id}"]`), serial);
        }
    }

    openForm(title) {
        this.selectedJob = null;
        this.modal.querySelector('h2').textContent = title;
        const form = document.createElement('form');
        form.id = 'modal-form';
        this.modal.querySelector('form').replaceWith(form);
        this.modal.showModal();
        this.modal.scrollTop = 0;
        this.modal.querySelector('.modal-close').focus();
        return form;
    }

    openCard(card, serial) {
        const form = this.openForm((card.querySelector('.card-title') || card).textContent.trim());
        const id = card.dataset.id;
        if (id === '2') {
            form.innerHTML = getBookmarkInstructionsHTML();
        } else if (id === '3') {
            renderTextCheck(form, this.service);
        } else {
            const provider = id === 'dell' ? 'dell' : 'ucs';
            renderUpgrade(form, this.service, provider, serial, this.hasActiveJob, data => {
                if (this.modal.open && form.isConnected) this.showJob(data);
                this.refresh();
            });
        }
    }

    updateSync(jobs) {
        const selected = this.selectedJob;
        if (!this.modal.open || !selected) return;
        const latest = jobs.find(job => job.instance_id === selected.instance_id);
        if (latest && (selected.status !== latest.status || selected.phase !== latest.phase ||
            selected.dcim_sync?.status !== latest.dcim_sync?.status ||
            selected.wait_event !== latest.wait_event ||
            selected.allowed_actions?.join() !== latest.allowed_actions?.join())) {
            this.showJob(latest);
        }
    }

    showJob(data) {
        const form = this.openForm(data.server_name);
        this.selectedJob = new AutomationModel(data);
        renderJob(form, this.selectedJob, this.service, updated => {
            if (this.modal.open && form.isConnected) {
                if (updated) this.showJob(updated);
                else this.modal.close();
            }
            this.refresh();
        });
    }
}
