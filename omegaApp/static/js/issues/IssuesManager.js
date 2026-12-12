import { renderServerContext } from '../core/server-context.js';
import { appUrl, fetchJson } from '../core/http.js';
import { showNotification } from '../core/notifications.js';

export class IssuesManager {
    constructor() {
        
        const root = document.querySelector('.issues-container');
        this.canEdit = root.dataset.canEdit === 'true';
        this.canCreateJira = root.dataset.canCreateJira === 'true';
        this.jiraOwnsPriority = root.dataset.priorityOwner === 'jira';
        this.issues = [];
        this.issuesTable = root.querySelector('#issues-table');
        this.issueForm = root.querySelector('#issue-form');
        this.filterStatus = root.querySelector('#filter-status');
        this.priority = root.querySelector('#issue-priority');
        this.search = root.querySelector('#issue-search');
        this.attention = root.querySelector('#jira-attention');
        this.count = root.querySelector('#issue-count');
        this.cardsView = root.querySelector('#cards-view');
        this.tableView = root.querySelector('#table-view');
        this.viewButtons = root.querySelectorAll('.view-btn');
        this.modal = root.querySelector('#new-issue-modal');
        this.newIssueBtn = root.querySelector('.header-actions .btn-primary');
        this.issueForm.addEventListener('submit', event => this.handleIssueSubmit(event));
        this.issueForm.querySelector('.btn-secondary').onclick = () => this.closeModal();
        this.modal.querySelector('.modal-close').onclick = () => this.closeModal();
        this.modal.onclick = event => {
            if (event.target === this.modal) this.closeModal();
        };
        this.newIssueBtn.onclick = () => this.openModal();
        this.viewButtons.forEach(btn => btn.onclick = () => this.switchView(btn.dataset.view));
        root.querySelector('#sync-jira')?.addEventListener('click', () => this.syncJiraIssues());
        root.querySelector('#clear-issue-filters').onclick = () => this.clearFilters();
        root.querySelector('.filters-section').oninput = event => {
            if (event.target === this.search) this.exactSerial = '';
            this.applyFilters();
        };
        root.addEventListener('keydown', event => {
            if (event.key === 'Escape') {
                event.target.closest('.modal')?.querySelector('.modal-close')?.click();
            }
        });
        const params = new URLSearchParams(location.search);
        this.exactSerial = params.get('serial')?.trim() || '';
        this.search.value = this.exactSerial;
        this.switchView('cards');
        this.loadIssues();
        if (/^[1-9]\d*$/.test(params.get('issue'))) {
            this.showIssueDetails(Number(params.get('issue')));
        } else if (this.canEdit && params.get('create') === '1') {
            this.openModal();
        }
    }

    openModal() {
        if (!this.canEdit) return;
        if (this.exactSerial) this.issueForm.elements.serial_number.value = this.exactSerial;
        this.modal.style.display = 'flex';
        this.modal.classList.add('fade-in');
        this.issueForm.elements.server_name.focus();
    }

    closeModal() {
        this.modal.style.display = 'none';
        this.newIssueBtn.focus();
    }

    async loadIssues() {
        this.pendingLoad?.abort();
        this.pendingLoad = new AbortController();
        try {
            const rows = await fetchJson(appUrl('issues/list?status=all'), {
                signal: this.pendingLoad.signal
            });
            if (!Array.isArray(rows)) throw new Error('Invalid issue list');
            this.issues = rows;
            this.applyFilters();
        } catch (error) {
            if (error.name !== 'AbortError') {
                this.count.textContent = 'טעינת התקלות נכשלה';
                showNotification('error', 'שגיאה בטעינת התקלות');
            }
        }
    }

    clearFilters() {
        this.exactSerial = '';
        this.search.value = '';
        this.filterStatus.value = 'all';
        this.priority.value = '';
        this.attention.checked = false;
        this.applyFilters();
    }

    applyFilters() {
        const query = this.search.value.trim().toLowerCase();
        const status = this.filterStatus.value;
        const matches = this.issues.filter(issue => {
            if (status !== 'all' && issue.status !== status) return false;
            if (this.priority.value && issue.priority !== this.priority.value) return false;
            if (this.attention.checked && !['unknown', 'rejected'].includes(issue.jira_state)) return false;
            if (this.exactSerial) return issue.serial_number?.trim().toLowerCase() === query;
            return !query || [issue.server_name, issue.location, issue.serial_number, issue.id,
                issue.ticket_number, issue.jira_task_id, issue.description, issue.created_by,
                issue.resolution_notes].some(value => String(value ?? '').toLowerCase().includes(query));
        });
        this.count.textContent = matches.length ? 'תקלות · ' + matches.length : 'לא נמצאו תקלות';
        this.filtered = matches.map(issueForDisplay);
        this.renderCurrentView();
    }

    switchView(view) {
        this.viewButtons.forEach(btn => {
            btn.classList.toggle('active', btn.dataset.view === view);
            btn.setAttribute('aria-pressed', String(btn.dataset.view === view));
        });
        this.view = view;
        this.cardsView.style.display = view === 'cards' ? 'block' : 'none';
        this.tableView.style.display = view === 'table' ? 'block' : 'none';
        this.renderCurrentView();
    }

    renderCurrentView() {
        if (!this.filtered) return;
        if (this.view === 'table') this.renderTable(this.filtered);
        else this.renderCards(this.filtered);
    }

    renderTable(issues) {
        if (!this.issuesTable) return;
        
        this.issuesTable.innerHTML = issues.map(issue => `
            <tr class="clickable-row" onclick="if (!event.target.closest('select')) issuesManager.showIssueDetails(${issue.id})">
                <td data-label="מזהה"><button type="button" aria-label="פרטי תקלה ${issue.id}">#${issue.id}</button></td>
                <td data-label="שם שרת">${issue.server_name}</td>
                <td data-label="מיקום">${issue.location}</td>
                <td data-label="טמפליט">${issue.template || ''}</td>
                <td data-label="סריאל">${issue.serial_number || ''}</td>
                <td data-label="מספר קריאה">${issue.ticket_number || ''}</td>
                <td data-label="רשת">${issue.network || ''}</td>
                <td data-label="תיאור התקלה" class="truncate-cell" title="${issue.description}">
                    ${issue.description}
                </td>
                <td data-label="משימת JIRA">${issue.jira_task_id || ''}</td>
                <td data-label="סטטוס">
                    <select ${!this.canEdit || issue.jira_task_id ? "disabled" : ""} onclick="event.stopPropagation()" onchange="issuesManager.updateIssue(${issue.id}, {status: this.value})"
                            class="status-select status-${issue.status}">
                        <option value="open" ${issue.status === 'open' ? 'selected' : ''}>פתוח</option>
                        <option value="in_progress" ${issue.status === 'in_progress' ? 'selected' : ''}>בטיפול</option>
                        <option value="resolved" ${issue.status === 'resolved' ? 'selected' : ''}>נפתר</option>
                    </select>
                </td>
                <td data-label="עדיפות">
                    <select ${!this.canEdit || (issue.jira_task_id && this.jiraOwnsPriority) ? "disabled" : ""} onclick="event.stopPropagation()" onchange="issuesManager.updateIssue(${issue.id}, {priority: this.value})"
                            class="priority-select priority-${issue.priority}">
                        <option value="low" ${issue.priority === 'low' ? 'selected' : ''}>נמוך</option>
                        <option value="medium" ${issue.priority === 'medium' ? 'selected' : ''}>בינוני</option>
                        <option value="high" ${issue.priority === 'high' ? 'selected' : ''}>גבוה</option>
                    </select>
                </td>
                <td data-label="תאריך יצירה">${new Date(issue.created_at).toLocaleString('he-IL')}</td>
                <td data-label="פותח התקלה">${issue.created_by}</td>
                <td data-label="הערות פתרון" class="truncate-cell" title="${issue.resolution_notes || ''}">
                    ${issue.resolution_notes || ''}
                </td>
            </tr>
        `).join('');
    }

    renderCards(issues) {
        this.cardsView.querySelectorAll('.cards-container').forEach(container => {
            const status = container.dataset.status;
            const statusIssues = issues.filter(issue => issue.status === status);
            const column = container.closest('.cards-column');
            column.hidden = this.filterStatus.value !== 'all' && this.filterStatus.value !== status;
            column.querySelector('h3').dataset.count = statusIssues.length;
            container.innerHTML = statusIssues.map(issue => `
                <article class="issue-card" onclick="issuesManager.showIssueDetails(${issue.id})">
                    <div class="issue-card-header">
                        <h4 class="issue-card-title"><button type="button">${issue.server_name}</button></h4>
                        <span class="issue-card-priority ${issue.priority}">
                            ${this.getPriorityLabel(issue.priority)}
                        </span>
                    </div>
                    <div class="issue-card-meta">
                        <span>${issue.location}</span>
                        ${issue.ticket_number ? `<span>| קריאה: ${issue.ticket_number}</span>` : ''}
                        <span>| פותח: ${issue.created_by}</span>
                    </div>
                    <div class="issue-card-description">
                        ${issue.description}
                    </div>
                    <div class="issue-card-footer">
                        <span class="issue-card-date">
                            ${new Date(issue.created_at).toLocaleString('he-IL')}
                        </span>
                        ${issue.jira_task_id ? `<span class="jira-link">${issue.jira_task_id}</span>` : ''}
                    </div>
                    ${issue.jira_state && !issue.jira_task_id ? `<p class="jira-state">${jiraStateText(issue)}</p>` : ''}
                </article>
            `).join('');
        });
    }

    getPriorityLabel(priority) {
        const labels = {
            low: 'נמוך',
            medium: 'בינוני',
            high: 'גבוה'
        };
        return labels[priority] || priority;
    }

    async showIssueDetails(issueId) {
        try {
            const raw = await fetchJson(appUrl(`issues/${issueId}`));
            const issue = issueForDisplay(raw);
            const modalContent = `
                <div class="modal-header">
                    <div class="modal-title-group">
                        <h2 class="modal-title">פרטי תקלה #${issue.id}</h2>
                        <div class="issue-status-badges">
                            <span class="status-badge status-${issue.status}">
                                ${this.getStatusLabel(issue.status)}
                            </span>
                            <span class="priority-badge priority-${issue.priority}">
                                ${this.getPriorityLabel(issue.priority)}
                            </span>
                        </div>
                    </div>
                    <div class="modal-actions-group">
                        <button ${this.canEdit ? "" : "hidden disabled"} class="edit-button" onclick="issuesManager.toggleEditMode(${issue.id})">
                            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"></path>
                                <path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"></path>
                            </svg>
                            ערוך
                        </button>
                        <button type="button" class="modal-close" aria-label="סגירה">&times;</button>
                    </div>
                </div>
                <div class="modal-body">
                    <form id="edit-issue-form" class="issue-details" style="display: none;">
                        <div class="details-grid">
                            <div class="detail-group">
                                <h3>פרטי שרת</h3>
                                <div class="details-subgrid">
                                    <div class="detail-item">
                                        <label>שם שרת</label>
                                        <input type="text" name="server_name" value="${issue.server_name}" required>
                                    </div>
                                    <div class="detail-item">
                                        <label>מיקום</label>
                                        <input type="text" name="location" value="${issue.location}" required>
                                    </div>
                                    <div class="detail-item">
                                        <label>טמפליט</label>
                                        <input type="text" name="template" value="${issue.template || ''}">
                                    </div>
                                    <div class="detail-item">
                                        <label>סריאל</label>
                                        <input type="text" name="serial_number" value="${issue.serial_number || ''}">
                                    </div>
                                </div>
                            </div>
                            
                            <div class="detail-group">
                                <h3>פרטי תקלה</h3>
                                <div class="details-subgrid">
                                    <div class="detail-item">
                                        <label>מספר קריאה</label>
                                        <input type="text" name="ticket_number" value="${issue.ticket_number || ''}">
                                    </div>
                                    <div class="detail-item">
                                        <label>רשת</label>
                                        <input type="text" name="network" value="${issue.network || ''}">
                                    </div>
                                    <div class="detail-item">
                                        <label>סטטוס</label>
                                        <select ${issue.jira_task_id ? "disabled" : ""} name="status" class="status-select status-${issue.status}">
                                            <option value="open" ${issue.status === 'open' ? 'selected' : ''}>פתוח</option>
                                            <option value="in_progress" ${issue.status === 'in_progress' ? 'selected' : ''}>בטיפול</option>
                                            <option value="resolved" ${issue.status === 'resolved' ? 'selected' : ''}>נפתר</option>
                                        </select>
                                    </div>
                                    <div class="detail-item">
                                        <label>עדיפות</label>
                                        <select ${issue.jira_task_id && this.jiraOwnsPriority ? "disabled" : ""} name="priority" class="priority-select priority-${issue.priority}">
                                            <option value="low" ${issue.priority === 'low' ? 'selected' : ''}>נמוך</option>
                                            <option value="medium" ${issue.priority === 'medium' ? 'selected' : ''}>בינוני</option>
                                            <option value="high" ${issue.priority === 'high' ? 'selected' : ''}>גבוה</option>
                                        </select>
                                    </div>
                                </div>
                            </div>

                            <div class="detail-group">
                                <h3>אינטגרציות</h3>
                                <p>${jiraStateText(issue)}</p>
                                ${issue.jira_synced_at ? `<p>סנכרון אחרון (UTC) ${issue.jira_synced_at}</p>` : ''}
                                ${issue.can_transition && issue.jira_task_id ? '<div data-jira-workflow><button type="button">הצג מעברי סטטוס זמינים ב־Jira</button></div>' : ''}
                                <div class="details-subgrid">
                                    <div class="detail-item">
                                        <label>משימת JIRA</label>
                                        ${issue.jira_task_id ? `
                                            <div class="jira-link-container">
                                                <a href="${issue.jira_url}" target="_blank" rel="noopener noreferrer" class="jira-link">
                                                    ${issue.jira_task_id}
                                                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor">
                                                        <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"></path>
                                                        <polyline points="15 3 21 3 21 9"></polyline>
                                                        <line x1="10" y1="14" x2="21" y2="3"></line>
                                                    </svg>
                                                </a>
                                            </div>
                                        ` : `
                                            <div class="create-jira-container">
                                                <button type="button" ${this.canCreateJira ? "" : "hidden disabled"} class="btn btn-primary create-jira-btn" onclick="issuesManager.createJiraTicket(${issue.id})">
                                                    צור משימת JIRA
                                                </button>
                                            </div>
                                        `}
                                    </div>
                                </div>
                            </div>

                            <div class="detail-group full-width">
                                <h3>תיאור ופתרון</h3>
                                <div class="details-subgrid">
                                    <div class="detail-item full-width">
                                        <label>תיאור התקלה</label>
                                        <textarea name="description" required>${issue.description}</textarea>
                                    </div>
                                    <div class="detail-item full-width">
                                        <label>הערות פתרון</label>
                                        <textarea name="resolution_notes">${issue.resolution_notes || ''}</textarea>
                                    </div>
                                </div>
                            </div>
                        </div>
                        <div class="form-actions">
                            <button type="submit" class="btn btn-primary">
                                <span class="button-text">שמור שינויים</span>
                                <div class="spinner" style="display: none;"></div>
                            </button>
                            <button type="button" class="btn btn-secondary" onclick="issuesManager.toggleEditMode(${issue.id})">ביטול</button>
                        </div>
                    </form>

                    <div id="view-issue-details">
                        <div data-server-context></div>
                        <div class="details-grid">
                            <div class="detail-group">
                                <h3>פרטי שרת</h3>
                                <div class="details-subgrid">
                                    <div class="detail-item">
                                        <label>שם שרת</label>
                                        <span>${issue.server_name}</span>
                                    </div>
                                    <div class="detail-item">
                                        <label>מיקום</label>
                                        <span>${issue.location}</span>
                                    </div>
                                    <div class="detail-item">
                                        <label>טמפליט</label>
                                        <span>${issue.template || '-'}</span>
                                    </div>
                                    <div class="detail-item">
                                        <label>סריאל</label>
                                        <span>${issue.serial_number || '-'}</span>
                                    </div>
                                </div>
                            </div>

                            <div class="detail-group">
                                <h3>פרטי תקלה</h3>
                                <div class="details-subgrid">
                                    <div class="detail-item">
                                        <label>מספר קריאה</label>
                                        <span>${issue.ticket_number || '-'}</span>
                                    </div>
                                    <div class="detail-item">
                                        <label>רשת</label>
                                        <span>${issue.network || '-'}</span>
                                    </div>
                                    <div class="detail-item">
                                        <label>פותח התקלה</label>
                                        <span>${issue.created_by}</span>
                                    </div>
                                    <div class="detail-item">
                                        <label>תאריך יצירה</label>
                                        <span>${new Date(issue.created_at).toLocaleString('he-IL')}</span>
                                    </div>
                                    ${issue.resolved_at ? `
                                        <div class="detail-item">
                                            <label>תאריך פתרון</label>
                                            <span>${new Date(issue.resolved_at).toLocaleString('he-IL')}</span>
                                        </div>
                                    ` : ''}
                                </div>
                            </div>

                            <div class="detail-group">
                                <h3>אינטגרציות</h3>
                                <p>${jiraStateText(issue)}</p>
                                ${issue.jira_synced_at ? `<p>סנכרון אחרון (UTC) ${issue.jira_synced_at}</p>` : ''}
                                ${issue.can_transition && issue.jira_task_id ? '<div data-jira-workflow><button type="button">הצג מעברי סטטוס זמינים ב־Jira</button></div>' : ''}
                                <div class="details-subgrid">
                                    <div class="detail-item">
                                        <label>משימת JIRA</label>
                                        ${issue.jira_task_id ? `
                                            <a href="${issue.jira_url}" target="_blank" rel="noopener noreferrer" class="jira-link">
                                                ${issue.jira_task_id} 
                                                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor">
                                                    <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"></path>
                                                    <polyline points="15 3 21 3 21 9"></polyline>
                                                    <line x1="10" y1="14" x2="21" y2="3"></line>
                                                </svg>
                                            </a>
                                        ` : `
                                            <button ${this.canCreateJira ? "" : "hidden disabled"} class="btn btn-primary create-jira-btn" onclick="issuesManager.createJiraTicket(${issue.id})">
                                                צור משימת JIRA
                                            </button>
                                        `}
                                    </div>
                                </div>
                            </div>

                            <div class="detail-group full-width">
                                <h3>תיאור ופתרון</h3>
                                <div class="details-subgrid">
                                    <div class="detail-item full-width">
                                        <label>תיאור התקלה</label>
                                        <p class="description-text">${issue.description}</p>
                                    </div>
                                    <div class="detail-item full-width">
                                        <label>הערות פתרון</label>
                                        <p class="description-text">${issue.resolution_notes || '-'}</p>
                                    </div>
                                </div>
                            </div>
                        </div>
                    </div>
                </div>
            `;
            
            // Get the existing modal and update its content
            const modal = document.getElementById('issue-details-modal');
            if (!modal) {
                console.error('Modal element not found');
                return;
            }

            const modalContentElement = modal.querySelector('.modal-content');
            if (!modalContentElement) {
                console.error('Modal content element not found');
                return;
            }

            if (modal.style.display !== 'flex') this.previousFocus = document.activeElement;
            modalContentElement.innerHTML = modalContent;
            renderServerContext(modal.querySelector('[data-server-context]'), raw.serial_number, {
                source: 'issues', issueId: issue.id
            });
            modalContentElement.querySelectorAll('[data-jira-workflow]').forEach(group => {
                group.querySelector('button').onclick = () => this.loadWorkflow(issue.id, group);
            });

            // Add form submit handler
            const editForm = modal.querySelector('#edit-issue-form');
            if (editForm) {
                editForm.addEventListener('submit', (e) => this.handleIssueEdit(e, issue.id, issue.version));
            }

            // Open modal
            modal.style.display = 'flex';
            modal.classList.add('fade-in');
            
            const closeBtn = modal.querySelector('.modal-close');
            closeBtn.focus();
            closeBtn.onclick = () => {
                modal.style.display = 'none';
                this.previousFocus?.focus();
            };
            modal.onclick = event => {
                if (event.target === modal) closeBtn.click();
            };
        } catch (error) {
            console.error('Error showing issue details:', error);
            showNotification('שגיאה בטעינת פרטי התקלה', 'error');
        }
    }

    async loadWorkflow(issueId, group) {
        const path = appUrl(`issues/${issueId}/jira-transitions`);
        try {
            const workflow = await fetchJson(path);
            if (['unknown', 'dispatching', 'accepted'].includes(workflow.state)) {
                group.replaceChildren(document.createTextNode('ממתין לאישור המעבר ב־Jira'));
                return;
            }
            const select = document.createElement('select');
            select.setAttribute('aria-label', 'מעבר סטטוס ב־Jira');
            workflow.transitions.forEach(item => select.add(new Option(item.name, item.id)));
            if (!select.length) {
                group.replaceChildren(document.createTextNode('אין מעברי סטטוס זמינים'));
                return;
            }
            const apply = document.createElement('button');
            apply.type = 'button';
            apply.textContent = 'בצע מעבר ב־Jira';
            apply.onclick = async () => {
                apply.disabled = true;
                try {
                    const result = await fetchJson(path, { method: 'POST', json: {
                        request_id: crypto.randomUUID(), transition_id: select.value, expected_updated: workflow.updated
                    }});
                    showNotification('info', result.state === 'confirmed' ? 'מעבר הסטטוס אושר' : 'ממתין לאישור המעבר ב־Jira');
                } catch (error) {
                    showNotification('error', error.message);
                } finally {
                    await this.loadIssues();
                    await this.showIssueDetails(issueId);
                }
            };
            group.replaceChildren(select, apply);
        } catch (error) {
            showNotification('error', error.message);
        }
    }

    async createJiraTicket(issueId) {
        try {
            await fetchJson(appUrl(`issues/${issueId}/create-jira`), { method: 'POST', json: {} });
            showNotification('success', 'משימת Jira קושרה לתקלה');
        } catch (error) {
            showNotification('error', error.message);
        } finally {
            await this.loadIssues();
            await this.showIssueDetails(issueId);
        }
    }

    async syncJiraIssues() {
        const button = document.getElementById('sync-jira');
        if (button) button.disabled = true;
        try {
            const result = await fetchJson(appUrl('issues/sync-jira'), { method: 'POST', json: {} });
            showNotification('info', `הסנכרון הסתיים. עובדו ${result.synced_issues.length} תקלות`);
            await this.loadIssues();
        } catch (error) {
            showNotification('error', error.message);
        } finally {
            if (button) button.disabled = false;
        }
    }

    toggleEditMode(issueId) {
        const modal = document.getElementById('issue-details-modal');
        const viewForm = modal.querySelector('#view-issue-details');
        const editForm = modal.querySelector('#edit-issue-form');
        const editButton = modal.querySelector('.edit-button');

        if (viewForm.style.display !== 'none') {
            // Switch to edit mode
            viewForm.style.display = 'none';
            editForm.style.display = 'block';
            editButton.innerHTML = '<i class="fas fa-times"></i> ביטול עריכה';
        } else {
            // Switch back to view mode
            viewForm.style.display = 'grid';
            editForm.style.display = 'none';
            editButton.innerHTML = '<i class="fas fa-edit"></i> ערוך';
        }
    }

    async handleIssueEdit(event, issueId, expectedVersion) {
        event.preventDefault();
        const form = event.target;
        const submitBtn = form.querySelector('button[type="submit"]');
        const buttonText = submitBtn.querySelector('.button-text');
        const spinner = submitBtn.querySelector('.spinner');

        try {
            // Start loading state
            submitBtn.classList.add('loading');
            buttonText.style.opacity = '0';
            spinner.style.display = 'block';
            submitBtn.disabled = true;

            const formData = new FormData(form);
            const issueData = Object.fromEntries(formData.entries());

            await fetchJson(appUrl(`issues/${issueId}/update`), {
                method: 'PUT', json: { ...issueData, expected_updated_at: expectedVersion }
            });
            showNotification('התקלה עודכנה בהצלחה', 'success');
            await this.loadIssues();
            
            // Refresh the modal content with updated data
            await this.showIssueDetails(issueId);
        } catch (error) {
            console.error('Error updating issue:', error);
            showNotification('error', error.message);
        } finally {
            // Reset loading state
            submitBtn.classList.remove('loading');
            buttonText.style.opacity = '1';
            spinner.style.display = 'none';
            submitBtn.disabled = false;
        }
    }

    // Helper methods
    getStatusLabel(status) {
        const labels = {
            open: 'פתוח',
            in_progress: 'בטיפול',
            resolved: 'נפתר'
        };
        return labels[status] || status;
    }

    async handleIssueSubmit(event) {
        event.preventDefault();
        const submitBtn = event.target.querySelector('button[type="submit"]');
        const buttonText = submitBtn.querySelector('.button-text');
        const spinner = submitBtn.querySelector('.spinner');

        try {
            // Start loading state
            submitBtn.classList.add('loading');
            buttonText.style.opacity = '0';
            spinner.style.display = 'block';
            submitBtn.disabled = true;

            const formData = new FormData(event.target);
            const issueData = Object.fromEntries(formData.entries());
            
            issueData.queue_jira = formData.has('queue_jira');

            const result = await fetchJson(appUrl('issues/create'), { method: 'POST', json: issueData });
            showNotification('success', result.jira_state === 'pending' ? 'התקלה נשמרה וממתינה ליצירה ב־Jira' : 'התקלה נשמרה');
            this.issueForm.reset();
            await this.loadIssues();
            this.closeModal();
        } catch (error) {
            console.error('Error in handleIssueSubmit:', error);
            showNotification('error', error.message);
        } finally {
            // Reset loading state
            submitBtn.classList.remove('loading');
            buttonText.style.opacity = '1';
            spinner.style.display = 'none';
            submitBtn.disabled = false;
        }
    }

    async updateIssue(issueId, updates) {
        try {
            const current = this.issues.find(row => row.id === issueId);
            await fetchJson(appUrl(`issues/${issueId}/update`), {
                method: 'PUT', json: { ...updates, expected_updated_at: current.updated_at }
            });
            showNotification('התקלה עודכנה בהצלחה', 'success');
            await this.loadIssues();
            
            // If the details modal is open, refresh its content
            const modal = document.getElementById('issue-details-modal');
            if (modal && modal.style.display === 'flex') {
                await this.showIssueDetails(issueId);
            }
        } catch (error) {
            showNotification('error', error.message);
            await this.loadIssues();
        }
    }

}

function issueForDisplay(raw) {
    const entities = {'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'};
    const issue = {...raw, id: Number(raw.id)};
    if (typeof issue.jira_url !== 'string' || !/^https?:\/\//i.test(issue.jira_url)) issue.jira_url = '';
    for (const [key,value] of Object.entries(issue)) {
        if (typeof value === 'string') issue[key] = value.replace(/[&<>"']/g, c => entities[c]);
    }
    return issue;
}

function jiraStateText(issue) {
    if (issue.jira_task_id) return 'מקושר ל־Jira';
    if (issue.jira_retry_at > Date.now() / 1000) return 'ניתן לנסות שוב לאחר ' + new Date(issue.jira_retry_at * 1000).toLocaleTimeString('he-IL');
    const labels = {pending:'ממתין ליצירת משימה', dispatching:'ממתין לתשובת Jira', unknown:'תוצאת היצירה אינה ידועה. ניתן לבדוק שוב כדי לאתר את המשימה.', rejected:'Jira דחה את הבקשה. ניתן לנסות שוב לאחר הטיפול בשגיאה.'};
    return [labels[issue.jira_state], issue.jira_error_code].filter(Boolean).join(' · ');
}
