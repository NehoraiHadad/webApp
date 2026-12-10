import { showNotification } from '../../core/notifications.js';
import { getServerUpdateFormHTML } from './templates/serverUpdateTemplate.js';
import { getBookmarkInstructionsHTML } from './templates/bookmarkTemplate.js';
import { getTextCheckFormHTML } from './templates/textCheckTemplate.js';

export class AutomationUI {
    constructor() {
        this.initializeElements();
    }

    initializeElements() {
        this.modal = document.getElementById('modal');
        this.modalTitle = document.querySelector('.modal-title');
        this.modalForm = document.getElementById('modal-form');
        document.addEventListener('keydown', event => {
            if (event.key === 'Escape' && this.modal.classList.contains('fade-in')) {
                this.hideModal();
            }
        });
    }

    
    initializeServerUpdateForm() {
        const searchButton = document.getElementById('search_button');
        const modalForm = document.getElementById('modal-form');
        if (!modalForm || !searchButton) return;

        let searchSequence = 0;
        const clearResult = () => {
            searchSequence += 1;
            const details = modalForm.querySelector('#server_data');
            details.classList.add('hidden');
            details.classList.remove('visible');
            modalForm.querySelector('#serial').textContent = '';
        };
        modalForm.querySelector('#search_term').addEventListener('input', clearResult);
        modalForm.querySelector('#search_type').addEventListener('change', clearResult);
        modalForm.onsubmit = async e => {
            e.preventDefault();
            
            const searchType = document.getElementById('search_type').value;
            const searchTerm = document.getElementById('search_term').value;
            const firmwareVersion = document.getElementById('firmware_version').value;

           
            if (!searchTerm) {
                this.showError('נא להזין ערך לחיפוש');
                return;
            }

            if (!firmwareVersion) {
                this.showError('נא לבחור גרסת קושחה');
                return;
            }

            clearResult();
            const sequence = searchSequence;
            this.showSpinner();
            this.hideError();

            try {
                const response = await window.automationManager.serverService.findServer(
                    searchType,
                    searchTerm
                );
                if (sequence !== searchSequence || !searchButton.isConnected) return;
                if (response.status === "success") {
                    this.updateServerDetails(response.data);
                } else {
                    this.showError(response.response || 'שגיאה בחיפוש השרת');
                }
            } catch (error) {
                console.error('Search error:', error);
                this.showError('שגיאה בחיפוש השרת');
            } finally {
                this.hideSpinner();
            }
        };

        searchButton.addEventListener('click', () => {
            modalForm.dispatchEvent(new Event('submit'));
        });
    }

    updateServerDetails(serverData) {
        const serverDetails = document.getElementById('server_data');
        if (!serverDetails) return;

        // עדכון פרטי השרת
        document.getElementById('domain').textContent = serverData.domain;
        document.getElementById('name').textContent = serverData.usr_lbl || serverData.name || serverData.serial;
        document.getElementById('server_dn').textContent = serverData.dn;
        document.getElementById('serial').textContent = serverData.serial;
        document.getElementById('location').textContent = serverData.name;
        document.getElementById('existing_version').textContent = serverData.version;

        this.updateSelectedVersion(serverData);

        serverDetails.classList.remove('hidden');
        serverDetails.classList.add('visible');
        document.getElementById('error_message').classList.remove('visible');
    }

    updateSelectedVersion(serverData) {
        const firmwareVersion = document.getElementById('firmware_version');
        const selectedVersionSpan = document.getElementById('selected_version');
        const updateButton = document.getElementById('fw-update-button');

        const serial = String(serverData.serial || '').trim().toUpperCase();
        const hasActiveUpgrade = serial && Array.from(window.automationManager.automations.values())
            .some(job => job.holdsServer && String(job.serial_number).trim().toUpperCase() === serial);

        if (hasActiveUpgrade) {
            selectedVersionSpan.innerHTML = `
                <div class="version-error">
                    קיימת עבודת שדרוג פעילה או ממתינה לבדיקת מפעיל עבור השרת
                </div>`;
            updateButton.disabled = true;
        } else {
            selectedVersionSpan.textContent = firmwareVersion.value;
            updateButton.disabled = !serial || !firmwareVersion.value;
        }
    }

    // Modal Methods
    showModal() {
        if (!this.modal.classList.contains('fade-in')) {
            this.previousFocus = document.activeElement;
        }
        clearTimeout(this.hideTimer);
        this.modal.style.display = "flex";
        this.modal.classList.add("fade-in");
        this.modal.querySelector(".modal-close")?.focus();
        this.modal.classList.remove("fade-out");
        this.modal.style.pointerEvents = "auto";
        document.body.style.overflow = 'hidden';
    }

    hideModal() {
        this.previousFocus?.focus();
        this.modal.classList.remove("fade-in");
        this.modal.classList.add("fade-out");
        this.modal.style.pointerEvents = "none";
        document.body.style.overflow = '';
        
        this.hideTimer = setTimeout(() => {
            this.modal.style.display = "none";
            this.modal.classList.remove("fade-out");
        }, 300);
    }

    // UI Update Methods
    updateFWSelectOptions(FWOptionsList) {
        const firmwareVersion = document.getElementById('firmware_version');
        if (!firmwareVersion) return;

        firmwareVersion.innerHTML = '<option value="">בחר גרסה</option>';
        if (FWOptionsList) {
            FWOptionsList.forEach(FW => {
                const option = new Option(FW.name, FW.name);
                option.dataset.blade = FW.blade_bundle_version;
                option.dataset.rack = FW.rack_bundle_version;
                firmwareVersion.appendChild(option);
            });
        }
        firmwareVersion.classList.remove("hidden");
    }

    // Loading States
    showSpinner() {
        const spinnerSearch = document.getElementById("spinner-search");
        if (spinnerSearch) spinnerSearch.classList.remove("hidden");
    }

    hideSpinner() {
        const spinnerSearch = document.getElementById("spinner-search");
        if (spinnerSearch) spinnerSearch.classList.add("hidden");
    }

    showFWSpinner() {
        const spinnerFW = document.getElementById("spinner-fw");
        const firmwareVersion = document.getElementById('firmware_version');
        if (spinnerFW) {
            spinnerFW.classList.remove("hidden");
            if (firmwareVersion) firmwareVersion.classList.add("hidden");
        }
    }

    hideFWSpinner() {
        const spinnerFW = document.getElementById("spinner-fw");
        const firmwareVersion = document.getElementById('firmware_version');
        if (spinnerFW) {
            spinnerFW.classList.add("hidden");
            if (firmwareVersion) firmwareVersion.classList.remove("hidden");
        }
    }

    // Error Handling
    showError(message) {
        const errorElement = document.getElementById('text-check-error');
        errorElement.textContent = message;
        errorElement.classList.add('visible');
    }

    hideError() {
        const errorElement = document.getElementById('text-check-error');
        errorElement.classList.remove('visible');
    }

    // Templates
    getServerUpdateTemplate() {
        return getServerUpdateFormHTML();
    }

    getBookmarkTemplate() {
        return `
            <div class="bookmark-instructions">
                ${getBookmarkInstructionsHTML()}
            </div>
        `;
    }

    getTextCheckTemplate() {
        return `
            <form class="text-check-form">
                ${getTextCheckFormHTML()}
            </form>
        `;
    }

    showAutomationModal(job) {
        this.modalTitle.textContent = job.server_name;
        this.modalForm.replaceChildren();
        const details = document.createElement('dl');
        const add = (label, value) => {
            if (value == null || value === '') return;
            const term = document.createElement('dt');
            const description = document.createElement('dd');
            term.textContent = label;
            description.textContent = value;
            details.append(term, description);
        };
        add('מצב', job.statusText);
        if (job.write_enabled === false) add('גישה ל־UCS', 'קריאה בלבד. אישור וביצוע שדרוג מושבתים בסביבה זו.');
        add('מספר סידורי', job.serial_number);
        add('גרסה מבוקשת', job.data);
        add('שלב נוכחי', job.phase);
        add('הודעה', job.message);
        if (job.heartbeat_at) add('עודכן', new Date(job.heartbeat_at * 1000).toLocaleString());
        const plan = job.plan;
        if (plan) {
            add('שרת פיזי ודגם', `${plan.server_dn} · ${plan.model}`);
            add('דומיין וגרסתו', `${plan.domain} · ${plan.domain_version}`);
            add('פרופיל שירות', plan.profile_dn);
            add('תבנית לשחזור', plan.template || 'ללא תבנית');
            add('מדיניות קושחה של התבנית', plan.template_policy?.effective_policy);
            add('מצב שרת ופרופיל', [plan.server_health, plan.profile_health, plan.domain_connection].join(' · '));
            add('מדיניות תחזוקה', plan.maintenance_policy);
            add('גרסה קיימת', plan.source_version);
            add('סדר התקנה', (plan.steps || []).map(step => `${step.package} (${step.version})`).join(' → '));
            for (const component of plan.components || []) {
                add(component.relative_dn, `${component.observed} → ${component.target_version}`);
            }
            add('השבתה צפויה', plan.outage);
            if (plan.source) add('אסמכתת תאימות', `${plan.source} · ${plan.reviewed_on}`);
            if (job.plan_expires_at) add('תוקף התכנית', new Date(job.plan_expires_at * 1000).toLocaleString());
        }
        this.modalForm.appendChild(details);
        const actions = document.createElement('div');
        actions.className = 'automation-actions';
        const button = (action, label) => {
            const element = document.createElement('button');
            element.type = 'button';
            element.className = 'btn';
            element.dataset.action = action;
            element.textContent = label;
            actions.appendChild(element);
            return element;
        };
        const available = job.allowed_actions || [];
        if (available.includes('preview')) button('preview', 'רענון תכנית מול UCS');
        if (available.includes('start')) button('start', 'אישור התכנית והכנסה לתור');
        if (available.includes('ack')) button('ack', 'אישור אתחול השרת כעת');
        if (available.includes('stop')) button('stop', 'עצור אוטומציה');
        button('events', 'יומן פעולות');
        if (available.includes('untrack')) button('untrack', 'הפסק מעקב');
        this.modalForm.appendChild(actions);
        this.showModal();
    }

    async handleFWUpdate(serverService, onSuccess) {
        const button = document.getElementById('fw-update-button');
        const firmware = document.getElementById('firmware_version').value;
        const serial = document.getElementById('serial').textContent;
        const name = document.getElementById('name').textContent;
        if (!firmware || !serial) return;
        button.disabled = true;
        try {
            const draft = await serverService.prepareAutomation({
                automation_type: 'server_upgrade',
                params: {server_name: name, serial_number: serial, data: firmware}
            });
            const preview = await serverService.preview(draft.instance_id);
            onSuccess(preview);
        } catch (error) {
            showNotification(error.message || 'שגיאה בבדיקת התכנית', 'error');
        } finally {
            button.disabled = false;
        }
    }

    initializeTextCheckForm() {
        const checkButton = document.getElementById('check-text-button');
        const copyButton = document.getElementById('copy-result-btn');
        const spinner = document.getElementById('spinner-text-check');
        const resultContainer = document.getElementById('result-container');
        const errorElement = document.getElementById('text-check-error');
        
        if (!checkButton) return;

        checkButton.addEventListener('click', async () => {
            const inputText = document.getElementById('input-text').value;

            if (!inputText.trim()) {
                this.showError('נא להזין טקסט לבדיקה');
                return;
            }

            try {
                spinner.classList.remove('hidden');
                checkButton.disabled = true;
                errorElement.classList.remove('visible');
                resultContainer.classList.remove('visible');
                checkButton.getElementsByTagName('span')[0].classList.add('hidden');

                const response = await fetch('/api/automations/check-text', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                    },
                    body: JSON.stringify({ text: inputText })
                });

                const data = await response.json();

                if (data.status === 'success' && data.result) {
                    const resultText = document.getElementById('result-text');
                    resultText.value = data.result;
                    
                    setTimeout(() => {
                        resultContainer.classList.add('visible');
                        resultContainer.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
                    }, 100);
                    
                    errorElement.classList.remove('visible');
                } else {
                    throw new Error(data.message || 'שגיאה בבדיקת הטקסט');
                }
            } catch (error) {
                console.error('Text check error:', error);
                errorElement.textContent = error.message || 'שגיאה בבדיקת הטקסט';
                errorElement.classList.add('visible');
                resultContainer.classList.remove('visible');
            } finally {
                spinner.classList.add('hidden');
                checkButton.getElementsByTagName('span')[0].classList.remove('hidden');
                checkButton.disabled = false;
            }
        });

        if (copyButton) {
            copyButton.addEventListener('click', () => {
                const resultText = document.getElementById('result-text');
                resultText.select();
                document.execCommand('copy');
                
                // עדכון ויזואלי לפעולת ההעתקה
                const originalText = copyButton.textContent;
                copyButton.textContent = 'הועתק! ✓';
                copyButton.classList.add('success');
                
                setTimeout(() => {
                    copyButton.textContent = originalText;
                    copyButton.classList.remove('success');
                }, 2000);
            });
        }

        // טיפול בכפתור ניקוי
        const clearInputBtn = document.getElementById('clear-input-btn');
        if (clearInputBtn) {
            clearInputBtn.addEventListener('click', () => {
                const inputText = document.getElementById('input-text');
                inputText.value = '';
                inputText.focus();
            });
        }

        // טיפול בכפתורי הרחבה/כיווץ
        const expandInputBtn = document.getElementById('expand-input-btn');
        const expandResultBtn = document.getElementById('expand-result-btn');
        
        if (expandInputBtn) {
            expandInputBtn.addEventListener('click', () => {
                const container = expandInputBtn.closest('.textarea-container');
                const textarea = container.querySelector('textarea');
                if (container.classList.contains('expanded')) {
                    container.classList.remove('expanded');
                    textarea.style.height = '150px';
                    expandInputBtn.querySelector('span').textContent = '⤢';
                    expandInputBtn.title = 'הרחב';
                } else {
                    container.classList.add('expanded');
                    textarea.style.height = '400px';
                    expandInputBtn.querySelector('span').textContent = '⤡';
                    expandInputBtn.title = 'כווץ';
                }
            });
        }

        if (expandResultBtn) {
            expandResultBtn.addEventListener('click', () => {
                const container = expandResultBtn.closest('.textarea-container');
                const textarea = container.querySelector('textarea');
                if (container.classList.contains('expanded')) {
                    container.classList.remove('expanded');
                    textarea.style.height = '150px';
                    expandResultBtn.querySelector('span').textContent = '⤢';
                    expandResultBtn.title = 'הרחב';
                } else {
                    container.classList.add('expanded');
                    textarea.style.height = '400px';
                    expandResultBtn.querySelector('span').textContent = '⤡';
                    expandResultBtn.title = 'כווץ';
                }
            });
        }
    }
}
