const states = {
    running: 'בתהליך',
    completed: 'הושלם',
    failed: 'נכשל',
    review_required: 'נדרשת בדיקת תכנית',
    recovery_required: 'נדרשת בדיקת מפעיל',
    stopped: 'נעצר',
    stopping: 'התקבלה בקשת עצירה',
    draft: 'ממתין לאישור',
    queued: 'בתור',
    pending: 'ממתין',
};

const syncStates = {
    disabled: 'סנכרון כבוי',
    pending: 'ממתין לסנכרון',
    syncing: 'מעדכן רשומה',
    failed: 'העדכון נכשל',
    conflict: 'נדרשת בדיקה',
    synced: 'הרשומה עודכנה',
    superseded: 'קיים עדכון חדש יותר',
};

export class AutomationModel {
    constructor(data) {
        Object.assign(this, data);
    }

    get isDell() {
        return this.provider === 'dell' || this.automation_type === 'dell_upgrade';
    }

    get statusText() {
        if (this.status === 'running') {
            if (this.phase === 'awaiting_ack') return 'ממתין לאישור אתחול';
            if (this.phase === 'dell_waiting_reset') return 'ממתין לאתחול ידני';
        }
        return states[this.status] || this.status;
    }

    get syncText() {
        return syncStates[this.dcim_sync?.status] || '—';
    }

    get syncFailed() {
        return ['failed', 'conflict'].includes(this.dcim_sync?.status);
    }

    get category() {
        if (this.syncFailed || ['failed', 'review_required', 'recovery_required'].includes(this.status)) {
            return 'attention';
        }
        if (['completed', 'stopped'].includes(this.status)) return this.status;
        if (this.status === 'draft' || ['awaiting_ack', 'dell_waiting_reset'].includes(this.phase)) {
            return 'attention';
        }
        return 'active';
    }

    get holdsServer() {
        return ['queued', 'running', 'stopping', 'recovery_required'].includes(this.status);
    }
}
