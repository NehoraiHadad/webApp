import { NotificationManager } from '../utils/NotificationManager.js';
import { DutyRosterModals } from '../modals.js';

export class ConstraintDialog {
    constructor(dialogManager, stateManager) {
        this.dialogManager = dialogManager;
        this.stateManager = stateManager;
    }

    async showConstraintDialog(memberId) {
        const member = this.stateManager.getMember(memberId);
        if (!member) return;
        const content = DutyRosterModals.editConstraints(member, this.stateManager.constraints);
        const form = await this.dialogManager.showModal('הגדרת אילוצים', content, wrapper => {
            const type = wrapper.querySelector('#constraintType');
            const selectKind = () => {
                for (const [kind, selector] of [['fixed', '#fixedConstraintFields'], ['date', '#dateConstraintFields']]) {
                    const section = wrapper.querySelector(selector);
                    const enabled = type.value === kind;
                    section.style.display = enabled ? 'block' : 'none';
                    const input = section.querySelector('input,select');
                    input.disabled = !enabled;
                    input.required = enabled;
                }
            };
            type.addEventListener('change', selectKind);
            selectKind();
            wrapper.addEventListener('click', async event => {
                const button = event.target.closest('[data-action="delete"]');
                if (!button || button.disabled) return;
                button.disabled = true;
                try {
                    await this.stateManager.deleteConstraint(button.dataset.constraintId);
                    button.closest('.constraint-item').remove();
                    type.focus();
                    NotificationManager.showNotification('האילוץ נמחק', 'success');
                } catch (error) {
                    button.disabled = false;
                    NotificationManager.showNotification(error.message, 'error');
                }
            });
        });
        if (!form) return;
        try {
            const { conflicts } = await this.stateManager.updateMemberConstraints(memberId, form);
            if (conflicts.total) {
                const dates = conflicts.dates.join(', ');
                NotificationManager.showNotification(
                    `האילוץ נשמר. נדרשת בדיקה של ${conflicts.total} שיבוצים. תאריכים לדוגמה: ${dates}. בחרו יום בלוח כדי לעדכן את התורן.`, 'warning');
            } else {
                NotificationManager.showNotification('האילוץ נשמר', 'success');
            }
        } catch (error) {
            NotificationManager.showNotification(error.message, 'error');
        }
    }
}
