import { DateUtils } from '../utils/DateUtils.js';
import { NotificationManager } from '../utils/NotificationManager.js';
import { DutyRosterModals, escapeText, memberColor } from '../modals.js';

export class CalendarView {
    constructor(stateManager, dialogManager) {
        this.stateManager = stateManager;
        this.dialogManager = dialogManager;
    }

    async renderCalendar() {
        const calendar = document.getElementById('rosterCalendar');
        const year = this.stateManager.currentDate.getFullYear();
        const month = this.stateManager.currentDate.getMonth();
        const firstDay = new Date(year, month, 1);
        const firstDayOfWeek = firstDay.getDay();

        let calendarHtml = '';

        // Add day headers
        DateUtils.getDayNames().forEach(day => {
            calendarHtml += `<div class="calendar-header">${day}</div>`;
        });

        // Calculate the first day to display in the calendar (start of the first week)
        const firstDayOfCalendar = new Date(year, month, 1 - firstDayOfWeek);

        // Calculate the last day of the month
        const lastDay = new Date(year, month + 1, 0);
        const lastDayOfWeek = lastDay.getDay();
        // Calculate the last day to display in the calendar (end of the last week)
        const lastDayOfCalendar = new Date(lastDay);
        lastDayOfCalendar.setDate(lastDay.getDate() + (6 - lastDayOfWeek));

        // Calculate total days to display
        const totalDays = Math.round((lastDayOfCalendar - firstDayOfCalendar) / (1000 * 60 * 60 * 24)) + 1;

        const today = this.stateManager.formatDate(this.stateManager.today());
        for (let i = 0; i < totalDays; i++) {
            const date = new Date(firstDayOfCalendar);
            date.setDate(firstDayOfCalendar.getDate() + i);
            const className = (date.getMonth() === month) ? 'current-month' : 'adjacent-month';
            calendarHtml += this.renderDay(date, className, today);
        }

        calendar.innerHTML = calendarHtml;
        this.setupEventListeners(calendar);
    }

    renderDay(date, className, today) {
        // נרמול התאריך לשעה 12 בצהריים כדי להימנע מבעיות אזור זמן
        const normalizedDate = new Date(date);
        normalizedDate.setHours(12, 0, 0, 0);
        const dateStr = this.stateManager.formatDate(normalizedDate);
        const { positive, negative } = this.stateManager.getDateConstraints(normalizedDate);
        
        const assignment = this.stateManager.assignments.find(row => row.date === dateStr);
        const assignedMember = assignment && (this.stateManager.getMember(assignment.member_id) || {
            id: assignment.member_id,
            name: assignment.member_name
        });

        const isToday = dateStr === today;
        const conflict = assignment?.has_conflict;
        const isPositiveConstraint = !conflict && assignedMember && positive.some(c => c.member_id === assignedMember.id);
        const isAdjacentMonth = className === 'adjacent-month';
        
        // Prepare tooltip text
        const tooltipText = this.getConstraintsTooltip(positive, negative);

        return `
            <div class="calendar-day ${isToday ? 'today' : ''} 
                 ${assignedMember ? 'has-duty' : ''} 
                 ${isPositiveConstraint ? 'positive-constraint' : ''} 
                 ${negative.length ? 'negative-constraint' : ''} ${className ? ` ${className}` : ''}"
                 data-date="${dateStr}" data-weekday="${DateUtils.getDayNames()[date.getDay()]}"
                 ${tooltipText ? `title="${escapeText(tooltipText)}"` : ''}>
                ${isAdjacentMonth ? `<span class="day-number">${date.getDate()}</span>` : `
                <button type="button" class="day-number edit-assignment" id="edit-duty-${dateStr}"
                    aria-label="עריכת שיבוץ ליום ${dateStr}${conflict ? ', התורן אינו זמין' : ''}">${date.getDate()}</button>`}
                ${conflict ? '<span class="assignment-conflict">התורן אינו זמין · נדרש עדכון</span>' : ''}
                ${assignedMember ? `
                    <div class="day-member ${isPositiveConstraint ? 'positive-constraint' : ''}" 
                         style="background-color: ${memberColor(assignedMember.color)}; color: white;">
                        ${escapeText(assignedMember.name)}
                        ${isPositiveConstraint ? '<span class="positive-badge">✓</span>' : ''}
                        ${!isAdjacentMonth ? `
                            <button class="btn-icon delete-assignment" id="delete-duty-${dateStr}" aria-label="מחיקת שיבוץ ליום ${dateStr}" title="מחק שיבוץ" data-date="${dateStr}">
                                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="white" stroke-width="2">
                                    <path d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16"/>
                                </svg>
                            </button>
                        ` : ''}
                    </div>
                ` : ''}
                ${negative.length > 0 ? `
                    <div class="negative-indicator">
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                            <path d="M18 6L6 18M6 6l12 12"/>
                        </svg>
                    </div>
                ` : ''}
            </div>`;
    }

    getConstraintsTooltip(positive, negative) {
        const tooltipParts = [];
        if (positive.length) {
            const members = positive
                .map(c => this.stateManager.getMember(c.member_id)?.name)
                .filter(Boolean);
            tooltipParts.push(`מעדיפים תורנות: ${members.join(', ')}`);
        }
        if (negative.length) {
            const members = negative
                .map(c => this.stateManager.getMember(c.member_id)?.name)
                .filter(Boolean);
            tooltipParts.push(`לא זמינים: ${members.join(', ')}`);
        }
        return tooltipParts.join('\n');
    }

    setupEventListeners(calendar) {
        // Only add event listeners to current month days
        calendar.querySelectorAll('.calendar-day.current-month[data-date]').forEach(day => {
            day.addEventListener('click', (event) => {
                // אם לחצו על כפתור המחיקה, לא נפתח את הדיאלוג
                if (!event.target.closest('.delete-assignment')) {
                    this.showDayAssignments(DateUtils.localDay(day.dataset.date));
                }
            });
        });

        // Only add event listeners to delete buttons in current month
        calendar.querySelectorAll('.calendar-day.current-month .delete-assignment').forEach(btn => {
            btn.addEventListener('click', async (event) => {
                event.stopPropagation(); // מונע פתיחת דיאלוג השיבוץ
                const date = btn.dataset.date;
                const dateObj = DateUtils.localDay(date);
                const memberName = this.stateManager.assignments.find(a => a.date === date)?.member_name || 'התורן';
                
                const confirmed = await this.dialogManager.showModal(
                    'מחיקת שיבוץ',
                    `<div class="confirmation-dialog">
                        <p>האם אתה בטוח שברצונך למחוק את השיבוץ של ${escapeText(memberName)} מתאריך ${dateObj.toLocaleDateString('he-IL')}?</p>
                        <div class="form-actions">
                            <button type="button" class="btn btn-secondary" data-action="cancel">ביטול</button>
                            <button type="button" class="btn btn-danger" data-action="confirm">מחק</button>
                        </div>
                    </div>`
                );

                if (confirmed) {
                    try {
                        await this.stateManager.deleteAssignment(date);
                        await this.renderCalendar();
                        NotificationManager.showNotification('השיבוץ נמחק בהצלחה', 'success');
                    } catch (error) {
                        console.error('Error deleting assignment:', error);
                        NotificationManager.showNotification(error.message, 'error');
                    }
                }
            });
        });
    }

    async showDayAssignments(date) {
        // נרמול התאריך לשעה 12 בצהריים כדי להימנע מבעיות אזור זמן
        const normalizedDate = new Date(date);
        normalizedDate.setHours(12, 0, 0, 0);

        // Check if this date is in the current month
        const currentYear = this.stateManager.currentDate.getFullYear();
        const currentMonth = this.stateManager.currentDate.getMonth();
        const dateYear = normalizedDate.getFullYear();
        const dateMonth = normalizedDate.getMonth();
        
        if (dateYear !== currentYear || dateMonth !== currentMonth) {
            // This is an adjacent month day, don't allow editing
            return;
        }

        const members = this.stateManager.members.map(member => ({
            ...member,
            isAvailable: this.stateManager.isMemberAvailable(member.id, normalizedDate)
        }));

        const dateStr = this.stateManager.formatDate(normalizedDate);
        const assignment = this.stateManager.assignments.find(row => row.date === dateStr);
        const result = await this.dialogManager.showModal(
            'שיבוץ תורן',
            DutyRosterModals.assignDuty(normalizedDate, members, assignment)
        );

        if (result) {
            try {
                if (result.memberId) {
                    // אם נבחר תורן חדש
                    await this.stateManager.updateAssignment(dateStr, result.memberId, result.notes);
                    NotificationManager.showNotification('השיבוץ נשמר בהצלחה', 'success');
                } else if (assignment) {
                    // אם לא נבחר תורן (מחיקת שיבוץ)
                    await this.stateManager.deleteAssignment(dateStr);
                    NotificationManager.showNotification('השיבוץ נמחק בהצלחה', 'success');
                }
                // מרענן את התצוגה של הלוח שנה
                await this.renderCalendar();
            } catch (error) {
                console.error('Error updating assignment:', error);
                NotificationManager.showNotification(error.message, 'error');
            }
        }
    }

    updateMonthDisplay() {
        document.getElementById('currentMonth').textContent = 
            `${DateUtils.getMonthNames()[this.stateManager.currentDate.getMonth()]} ${this.stateManager.currentDate.getFullYear()}`;
    }
}
