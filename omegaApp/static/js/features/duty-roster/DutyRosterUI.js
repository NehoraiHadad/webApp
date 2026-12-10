import { RosterStateManager } from './services/RosterStateManager.js';
import { DialogManager } from './dialogs/DialogManager.js';
import { ConstraintDialog } from './dialogs/ConstraintDialog.js';
import { MemberDialog } from './dialogs/MemberDialog.js';
import { CalendarView } from './components/CalendarView.js';
import { MembersList } from './components/MembersList.js';
import { NotificationManager } from './utils/NotificationManager.js';
import { helpContent } from './help.js';

// Main Duty Roster UI Module
export class DutyRosterUI {
    static instance = null;

    constructor(containerId) {
        if (DutyRosterUI.instance) {
            return DutyRosterUI.instance;
        }
        DutyRosterUI.instance = this;

        this.container = document.getElementById(containerId);
        if (!this.container) {
            console.error(`Container with id ${containerId} not found`);
            return;
        }

        // Create modal container
        this.modalContainer = document.createElement('div');
        this.modalContainer.id = 'modal-container';
        document.body.appendChild(this.modalContainer);

        // Initialize managers and components
        this.stateManager = new RosterStateManager(this.container.dataset.apiRoot, this.container.dataset.timeZone);
        this.dialogManager = new DialogManager(this.modalContainer);
        this.memberDialog = new MemberDialog(this.dialogManager, this.stateManager);
        this.constraintDialog = new ConstraintDialog(this.dialogManager, this.stateManager);
        this.calendarView = new CalendarView(this.stateManager, this.dialogManager);
        this.membersList = new MembersList(this.stateManager, this.constraintDialog, this.memberDialog);

        // Set up state management
        this.stateManager.subscribe('main-ui', (state) => this.handleStateUpdate(state));

        this.initializeUI();
        this.setupEventListeners();
        this.loadData();

        // Start periodic updates
        this.refreshTimer = window.setInterval(() => this.loadData(), 5 * 60 * 1000);
    }

    async handleStateUpdate(state) {
        switch (state.type) {
            case 'members':
            case 'assignments':
            case 'constraints':
                this.renderUI();
                break;
        }
    }

    // Initialize UI with empty state
    initializeUI() {
        this.container.innerHTML = `
            <div class="duty-roster-container">
                <div class="duty-roster-header">
                    <div>
                        <h2>ניהול תורנויות</h2>
                        <button class="btn btn-secondary" id="help-btn" title="עזרה">!</button>
                    </div>
                    <div class="header-controls">
                        <button class="btn btn-auto-schedule" id="autoScheduleBtn">
                            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                <rect x="3" y="4" width="18" height="16" rx="2"/>
                                <path d="M16 2v4M8 2v4"/>
                                <path d="M3 10h18"/>
                                <circle cx="17" cy="17" r="2"/>
                                <path d="M17 15v2m0 2v2m2-2h-4"/>
                            </svg>
                            שיבוץ אוטומטי
                        </button>
                        <button class="btn btn-outlook" id="exportOutlookBtn">
                            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>
                                <polyline points="7,10 12,15 17,10"/>
                                <line x1="12" y1="15" x2="12" y2="3"/>
                            </svg>
                            ייצוא ל-Outlook
                        </button>
                        <button class="btn btn-danger" id="deleteAssignmentsBtn">
                            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                <path d="M3 6h18"/>
                                <path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>
                                <rect x="5" y="6" width="14" height="14" rx="2"/>
                                <line x1="10" y1="11" x2="10" y2="17"/>
                                <line x1="14" y1="11" x2="14" y2="17"/>
                            </svg>
                            מחק שיבוצים
                        </button>
                        <button class="btn btn-primary" id="addMemberBtn">
                            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                <path d="M12 5v14M5 12h14"/>
                            </svg>
                            הוסף חבר צוות
                        </button>
                        <div class="month-navigation">
                            <button class="btn-icon" id="prevMonth" aria-label="החודש הקודם">
                            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                            <path d="M9 18l6-6-6-6"/>
                            </svg>
                            </button>
                            <span id="currentMonth" aria-live="polite"></span>
                            <button class="btn-icon" id="nextMonth" aria-label="החודש הבא">
                            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                <path d="M15 18l-6-6 6-6"/>
                            </svg>
                            </button>
                            <button class="btn btn-secondary" id="todayBtn" title="היום">
                                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                    <circle cx="12" cy="12" r="10"/>
                                    <polyline points="12,6 12,12 16,14"/>
                                </svg>
                                היום
                            </button>
                        </div>
                    </div>
                </div>
                <p id="rosterLoadStatus" role="status"></p>
                <div class="roster-grid">
                    <div class="roster-sidebar">
                        <h3>חברי צוות</h3>
                        <div id="membersList" class="members-list"></div>
                    </div>
                    <div class="roster-calendar" id="rosterCalendar"></div>
                </div>
                <div id="constraintsPanel" class="constraints-panel hidden">
                    <h3>הגדרת אילוצים</h3>
                    <div class="constraints-content"></div>
                </div>
            </div>
        `;
    }

    setupEventListeners() {
        // Month navigation
        document.getElementById('prevMonth').addEventListener('click', () => this.navigateMonth(-1));
        document.getElementById('nextMonth').addEventListener('click', () => this.navigateMonth(1));
        document.getElementById('todayBtn').addEventListener('click', () => this.jumpToToday());

        // Add member button
        document.getElementById('addMemberBtn').addEventListener('click', () =>
            this.memberDialog.showAddMemberDialog());

        // Auto-schedule button
        document.getElementById('autoScheduleBtn').addEventListener('click', () =>
            this.showAutoScheduleDialog());

        // Export to Outlook button
        document.getElementById('exportOutlookBtn').addEventListener('click', () =>
            this.showExportOutlookDialog());

        // Delete assignments button
        document.getElementById('deleteAssignmentsBtn').addEventListener('click', () => this.showDeleteAssignmentsDialog());

        // Help button
        document.getElementById('help-btn')?.addEventListener('click', () => this.showHelpDialog());
    }

    async loadData() {
        try {
            await Promise.all([
                this.stateManager.updateMembers(),
                this.loadAssignments(),
                this.stateManager.updateConstraints()
            ]);

            this.renderUI();
        } catch (error) {
            console.error('Error loading duty roster data:', error);
            NotificationManager.showNotification('שגיאה בטעינת נתוני התורנות', 'error');
        }
    }

    async loadAssignments() {
        const request = Symbol();
        this.monthRequest = request;
        const status = document.getElementById('rosterLoadStatus');
        const calendar = document.getElementById('rosterCalendar');
        status.textContent = 'טוען שיבוצים…';
        calendar.setAttribute('aria-busy', 'true');
        calendar.inert = true;
        try {
            await this.stateManager.updateAssignments();
            if (this.monthRequest === request) {
                status.textContent = '';
                calendar.inert = false;
            }
        } catch (error) {
            if (this.monthRequest === request) {
                status.textContent = 'טעינת השיבוצים נכשלה. בחרו מחדש בחודש כדי לנסות שוב.';
            }
        } finally {
            if (this.monthRequest === request) calendar.removeAttribute('aria-busy');
        }
    }

    renderUI() {
        const previous = document.activeElement;
        this.membersList.render();
        this.calendarView.renderCalendar();
        this.calendarView.updateMonthDisplay();
        if (previous?.id && !previous.isConnected) {
            document.getElementById(previous.id)?.focus({ preventScroll: true });
        }
    }

    navigateMonth(delta) {
        this.stateManager.currentDate = new Date(
            this.stateManager.currentDate.getFullYear(),
            this.stateManager.currentDate.getMonth() + delta,
            1
        );
        this.renderUI();
        this.loadAssignments();
    }

    async showHelpDialog() {
        const content = `
            <div class="help-content">
                ${helpContent.sections.map(section => `
                    <section class="help-section">
                        <h3>${section.title}</h3>
                        <p>${section.content}</p>
                    </section>
                `).join('')}
            </div>
        `;
        await this.dialogManager.showModal(helpContent.title, content);
    }

    async changeAssignments(action) {
        const remove = action === 'delete';
        const title = remove ? 'מחיקת שיבוצים' : 'שיבוץ אוטומטי';
        const content = `<form>
            <label for="periodMonth">חודש התחלה</label>
            <input class="form-control" id="periodMonth" name="month" type="month" required value="${this.stateManager.formatDate(this.stateManager.currentDate).slice(0, 7)}">
            <label for="periodCount">מספר חודשים</label>
            <input class="form-control" id="periodCount" name="months" type="number" required min="1" max="24" value="1">
            ${remove ? '<p>כל השיבוצים בטווח הנבחר יימחקו.</p>' : ''}
            <div class="modal-actions"><button type="submit" class="btn btn-primary">${title}</button>
            <button type="button" class="btn btn-secondary" data-action="cancel">ביטול</button></div></form>`;
        const form = await this.dialogManager.showModal(title, content);
        if (!form) return;
        try {
            const path = remove ? 'assignments/delete-range' : 'roster/auto-schedule';
            const result = await this.stateManager.save(path, form);
            const missing = result.assignments?.filter(day => day.member_id === null).length;
            NotificationManager.showNotification(missing ? `השיבוץ הסתיים. ${missing} ימים נותרו ללא תורן זמין.` : result.message, missing ? 'warning' : 'success');
            await this.loadAssignments();
        } catch (error) {
            NotificationManager.showNotification(error.message, 'error');
        }
    }

    showAutoScheduleDialog() {
        return this.changeAssignments('schedule');
    }

    showDeleteAssignmentsDialog() {
        return this.changeAssignments('delete');
    }

    jumpToToday() {
        this.stateManager.currentDate = this.stateManager.today();
        this.renderUI();
        this.loadAssignments();
    }

    async showExportOutlookDialog() {
        const day = this.stateManager.currentDate;
        const month = this.stateManager.formatDate(day).slice(0, 7);
        const last = new Date(day.getFullYear(), day.getMonth() + 1, 0, 12);
        const content = `<form>
            <label for="exportPeriod">ייצוא לפי</label><select id="exportPeriod" name="period">
                <option value="months">חודשים</option><option value="dates">תאריכים</option>
            </select>
            <fieldset data-period="months">
                <label for="exportMonth">חודש התחלה</label><input type="month" id="exportMonth" name="month" required value="${month}">
                <label for="exportCount">מספר חודשים</label><input type="number" id="exportCount" name="months" required min="1" max="24" value="1">
            </fieldset>
            <fieldset data-period="dates" disabled hidden>
                <label for="exportStart">מתאריך</label><input type="date" id="exportStart" name="start_date" required value="${month}-01">
                <label for="exportEnd">עד תאריך</label><input type="date" id="exportEnd" name="end_date" required value="${this.stateManager.formatDate(last)}">
            </fieldset>
            <p>ניתן לפתוח את קובץ ה־ICS ב־Outlook או לייבא אותו ליומן.</p>
            <div class="modal-actions"><button class="btn btn-outlook" type="submit">ייצא</button>
            <button class="btn btn-secondary" type="button" data-action="cancel">ביטול</button></div></form>`;
        const form = await this.dialogManager.showModal('ייצוא ל-Outlook', content, wrapper => {
            const selector = wrapper.querySelector('#exportPeriod');
            selector.addEventListener('change', () => {
                wrapper.querySelectorAll('fieldset').forEach(group => {
                    group.hidden = group.disabled = group.dataset.period !== selector.value;
                });
            });
            const start = wrapper.querySelector('#exportStart');
            const end = wrapper.querySelector('#exportEnd');
            const setMinimum = () => { end.min = start.value; };
            start.addEventListener('change', setMinimum);
            setMinimum();
        });
        if (!form) return;
        const months = form.period === 'months';
        const query = months ? { month: form.month, months: form.months } : { start_date: form.start_date, end_date: form.end_date };
        try {
            const path = 'export/outlook' + (months ? '/month' : '') + '?' + new URLSearchParams(query);
            const response = await this.stateManager.request(path);
            if (!response.headers.get('content-type')?.startsWith('text/calendar')) throw new Error('השרת לא החזיר קובץ יומן');
            const url = URL.createObjectURL(await response.blob());
            const link = document.createElement('a');
            link.href = url;
            link.download = 'duty_roster_' + (months ? form.month : form.start_date) + '.ics';
            document.body.appendChild(link);
            link.click();
            link.remove();
            setTimeout(() => URL.revokeObjectURL(url), 1000);
        } catch (error) {
            NotificationManager.showNotification(error.message, 'error');
        }
    }
}
