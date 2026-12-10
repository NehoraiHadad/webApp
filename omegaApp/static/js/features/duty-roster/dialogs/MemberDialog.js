import { NotificationManager } from '../utils/NotificationManager.js';
import { DutyRosterModals } from '../modals.js';

export class MemberDialog {
    constructor(dialogManager, stateManager) {
        this.dialogManager = dialogManager;
        this.stateManager = stateManager;
    }

    async showAddMemberDialog() {
        return this.editMember();
    }

    async editMember(memberId) {
        const member = this.stateManager.getMember(memberId);
        const form = await this.dialogManager.showModal(member ? 'עריכת חבר צוות' : 'הוספת חבר צוות',
            member ? DutyRosterModals.editMember(member) : DutyRosterModals.addMember());
        if (!form) return;
        try {
            await this.stateManager.save(member ? `members/${memberId}` : 'members', {
                name: form.memberName, employee_number: form.employeeNumber, color: form.memberColor
            }, member ? 'PUT' : 'POST');
            await this.stateManager.updateMembers();
            NotificationManager.showNotification('פרטי חבר הצוות נשמרו', 'success');
        } catch (error) {
            NotificationManager.showNotification(error.message, 'error');
        }
    }

    async deleteMember(id) {
        const member = this.stateManager.getMember(id);
        if (!member) return;
        const confirmed = await this.dialogManager.showConfirmation('הסרת חבר צוות',
            `להשבית את ${member.name} ולמחוק את השיבוצים העתידיים שלו?`);
        if (!confirmed) return;
        try {
            await this.stateManager.request(`members/${id}`, { method: 'DELETE' });
            await Promise.all([this.stateManager.updateMembers(), this.stateManager.updateAssignments(), this.stateManager.updateConstraints()]);
            NotificationManager.showNotification('חבר הצוות הושבת', 'success');
        } catch (error) {
            NotificationManager.showNotification(error.message, 'error');
        }
    }
}
