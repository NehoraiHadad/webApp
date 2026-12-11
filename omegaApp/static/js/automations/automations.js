import { AutomationModel } from './models/AutomationModel.js';
import { ServerService } from './services/ServerService.js';
import { AutomationUI } from './ui/AutomationUI.js';
import { renderDellInventory } from './ui/dellInventory.js';
import { AutomationCircle } from './components/AutomationCircle.js';
import { showNotification } from '../core/notifications.js';

class AutomationManager {
    constructor() {
        this.automations = new Map();
        this.circles = new Map();
        this.userId = document.documentElement.dataset.user;
        this.serverService = new ServerService(window.location.origin);
        this.ui = new AutomationUI();

        this.initializeEventListeners();
        this.startAutomationPolling();
    }

    initializeEventListeners() {
        document.querySelectorAll('.card').forEach(card => {
            card.addEventListener('click', () => {
                this.ui.showModal();
                this.handleCardClick(card.dataset.id);
            });
        });

        document.querySelector('.modal-close')?.addEventListener('click', () => {
            this.ui.hideModal();
        });

        window.addEventListener('click', (event) => {
            if (event.target === this.ui.modal) {
                this.ui.hideModal();
            }
        });
    }

    async handleCardClick(cardId) {
        try {
            const cardTitle = document.querySelector(`.card[data-id="${cardId}"] .card-title`).textContent;
            this.ui.modalTitle.textContent = cardTitle;
            this.ui.modalForm.onsubmit = null;

            if (cardId === "1") {
                this.ui.modalForm.innerHTML = this.ui.getServerUpdateTemplate();
                await this.initServerUpdateForm();
            } else if (cardId === "2") {
                this.ui.modalForm.innerHTML = this.ui.getBookmarkTemplate();
            } else if (cardId === "3") {
                this.ui.modalForm.innerHTML = this.ui.getTextCheckTemplate();
                this.ui.initializeTextCheckForm();
            } else if (cardId === 'dell') {
                renderDellInventory(this.ui.modalForm, this.serverService);
            }
        } catch (error) {
            console.error('Error handling card click:', error);
            showNotification('שגיאה בטעינת הנתונים', 'error');
        }
    }

    async initServerUpdateForm() {
        const form = this.ui.modalForm.querySelector('.server-update-form');
        this.ui.showFWSpinner();

        try {
            const fwList = await this.serverService.pullFWList();
            if (!form.isConnected) return;
            if (!fwList) {
                throw new Error('לא התקבלה רשימת גרסאות');
            }

            this.ui.updateFWSelectOptions(fwList);
            this.ui.initializeServerUpdateForm();

            document.getElementById('firmware_version')?.addEventListener('change', () => {
                const serverData = {
                    version: document.getElementById('existing_version').textContent,
                    serial: document.getElementById('serial').textContent
                };
                this.ui.updateSelectedVersion(serverData);
            });

            const updateButton = document.getElementById('fw-update-button');
            if (updateButton) {
                updateButton.addEventListener('click', () => {
                    this.ui.handleFWUpdate(this.serverService, (automation) => {
                        const newAutomation = new AutomationModel(
                            automation.instance_id,
                            automation.server_name
                        );
                        newAutomation.update(automation);
                        newAutomation.display = true;
                        this.automations.set(newAutomation.id, newAutomation);
                        this.showJob(newAutomation);
                    });
                });
            }
        } catch (error) {
            if (!form.isConnected) return;
            console.error('Error initializing server update form:', error);
            showNotification(error.message || 'שגיאה בטעינת רשימת הגרסאות', 'error');
        } finally {
            if (form.isConnected) this.ui.hideFWSpinner();
        }
    }

    async startAutomationPolling() {
        this.cleanup();
        try {
            await this.fetchExistingAutomations();
            setTimeout(() => this.startAutomationPolling(), 10000);
        } catch (error) {
            console.error('Polling error:', error);
            setTimeout(() => this.startAutomationPolling(), 30000);
        }
    }

    async fetchExistingAutomations() {
        const loadingMessage = document.getElementById('loadingMessage');
        if (loadingMessage) loadingMessage.style.display = 'block';

        try {
            const automations = await this.serverService.fetchAutomations(this.userId);

            for (const [id, data] of Object.entries(automations)) {
                if (this.automations.has(id)) {
                    const existingAutomation = this.automations.get(id);
                    data.display = existingAutomation.display;
                } else {
                    data.display = true;  // Only set display=true for new automations
                }

                const automation = this.automations.get(id) || new AutomationModel(id, data.server_name);
                automation.update(data);
                this.automations.set(id, automation);

                if (automation.display) {
                    if (!this.circles.has(id)) {
                        this.createAutomationCircle(automation);
                    }
                    const circle = this.circles.get(id);
                    circle.update(automation.progress, automation.status);
                }
            }

        } catch (error) {
            console.error('Error fetching automations:', error);
            showNotification('שגיאה בטעינת האוטומציות הפעילות', 'error');
            throw error;
        } finally {
            if (loadingMessage) loadingMessage.style.display = 'none';
        }
    }

    createAutomationCircle(automation) {
        const circle = new AutomationCircle(
            automation,
            (id) => this.hideAutomation(id),
            (automation) => this.showJob(automation)
        );

        this.circles.set(automation.id, circle);
        document.getElementById('automation-circles-container')
            .appendChild(circle.element);
    }

    showJob(job) {
        this.ui.showAutomationModal(job);
        const root = this.ui.modalForm;
        const reviewedFingerprint = job.plan_fingerprint;
        const pendingAck = {id: job.id, plan_fingerprint: reviewedFingerprint, attempt: job.attempt, wait_event: job.wait_event};
        root.querySelectorAll('[data-action]').forEach(button => {
            button.addEventListener('click', async () => {
                button.disabled = true;
                try {
                    switch (button.dataset.action) {
                        case 'preview':
                            job.update(await this.serverService.preview(job.id));
                            this.showJob(job);
                            return;
                        case 'start':
                            await this.serverService.initiateAutomation('server_upgrade', job.id, reviewedFingerprint);
                            break;
                        case 'ack':
                            await this.serverService.acknowledge(pendingAck);
                            break;
                        case 'stop':
                            await this.serverService.stopAutomation(job.id);
                            break;
                        case 'untrack':
                            await this.untrackAutomation(job.id);
                            break;
                        case 'events': {
                            const events = await this.serverService.events(job.id);
                            const history = document.createElement('ol');
                            for (const event of events) {
                                const line = document.createElement('li');
                                line.textContent = [new Date(event.created_at * 1000).toLocaleString(), event.phase, event.message, event.actor].filter(Boolean).join(' · ');
                                history.appendChild(line);
                            }
                            root.querySelector('ol')?.remove();
                            root.appendChild(history);
                            return;
                        }
                    }
                    this.ui.hideModal();
                    await this.fetchExistingAutomations();
                } catch (error) {
                    showNotification(error.message, 'error');
                } finally {
                    button.disabled = false;
                }
            });
        });
    }

    async handleAutomationUpdate(id, updateData) {
        const automation = this.automations.get(id);
        if (!automation?.display) return;

        automation.update(updateData);
        const circle = this.circles.get(id);

        if (circle) {
            // If the automation was stopped by user, set status to stopped
            if (automation.status === 'failed' && automation.error?.includes('stopped by user')) {
                automation.status = 'stopped';
            }
            
            circle.update(automation.progress, automation.status);

            if (automation.status === 'completed') {
                showNotification(`העדכון הושלם בהצלחה: ${automation.server_name}`, 'success');
            } else if (automation.status === 'failed') {
                showNotification(`שגיאה בעדכון: ${automation.error || 'שגיאה לא ידועה'}`, 'error');
            } else if (automation.status === 'stopped') {
                showNotification(`האוטומציה נעצרה: ${automation.server_name}`, 'warning');
            }
        }
    }

    hideAutomation(id) {
        const circle = this.circles.get(id);
        if (circle) {
            circle.remove();
            this.circles.delete(id);
        }

        const automation = this.automations.get(id);
        if (automation) {
            automation.display = false;
        }
    }

    async untrackAutomation(id) {
        try {
            await this.serverService.untrackAutomation(id);
            this.hideAutomation(id);
            showNotification('המעקב הוסר בהצלחה', 'success');
        } catch (error) {
            console.error('Failed to untrack automation:', error);
            showNotification('שגיאה בהסרת המעקב', 'error');
        }
    }

    cleanup() {
        const now = Date.now();
        const SEVEN_DAYS = 24 * 60 * 60 * 1000 * 7;

        for (const [id, automation] of this.automations.entries()) {
            const automationDate = new Date(automation.created_at).getTime();
            if (now - automationDate > SEVEN_DAYS && !automation.isActive) {
                this.hideAutomation(id);
            }
        }
    }
}

// Initialize
document.addEventListener('DOMContentLoaded', () => {
    window.automationManager = new AutomationManager();
});

// Global copy function
window.copyCode = function () {
    const code = document.getElementById("pre-code");
    if (!code) return;

    try {
        code.select();
        document.execCommand("copy");
        document.getElementById("code-btn").innerText = "מעתיקן 🤡";
    } catch (error) {
        console.error('Copy failed:', error);
        showNotification('שגיאה בהעתקת הקוד', 'error');
    }
};
