import { DateUtils } from '../utils/DateUtils.js';

export class RosterStateManager {
    constructor(apiRoot = '/duty-roster/api/', timeZone = 'Asia/Jerusalem') {
        this.apiRoot = apiRoot;
        this.timeZone = timeZone;
        this.members = [];
        this.assignments = [];
        this.constraints = [];
        this.currentDate = this.today();
        this.subscribers = new Map();
        this.requests = new Map();
    }

    today() {
        const parts = new Intl.DateTimeFormat('en', {
            year: 'numeric', month: '2-digit', day: '2-digit', timeZone: this.timeZone
        }).formatToParts(new Date());
        const part = type => parts.find(item => item.type === type).value;
        return DateUtils.localDay(`${part('year')}-${part('month')}-${part('day')}`);
    }

    subscribe(id, callback) {
        this.subscribers.set(id, callback);
    }

    async request(path, options) {
        const response = await fetch(this.apiRoot + path, options);
        if (!response.ok) {
            const body = await response.json().catch(() => ({}));
            throw new Error(typeof body.error === 'string' ? body.error : 'הבקשה נכשלה');
        }
        return response;
    }

    async refresh(key, path = key) {
        this.requests.get(key)?.abort();
        const controller = new AbortController();
        this.requests.set(key, controller);
        try {
            const response = await this.request(path, { signal: controller.signal });
            const rows = await response.json();
            if (!Array.isArray(rows) || rows.some(row => !row || typeof row !== 'object' || Array.isArray(row))) {
                throw new Error('התקבלו נתונים לא תקינים מהשרת');
            }
            if (this.requests.get(key) === controller) {
                this[key] = rows;
                this.subscribers.forEach(callback => callback({ type: key, data: rows }));
            }
        } catch (error) {
            if (!controller.signal.aborted) throw error;
        } finally {
            if (this.requests.get(key) === controller) this.requests.delete(key);
        }
        return this[key];
    }

    updateMembers() {
        return this.refresh('members');
    }

    updateConstraints() {
        return this.refresh('constraints');
    }

    updateAssignments(startDate, endDate) {
        const year = this.currentDate.getFullYear();
        const month = this.currentDate.getMonth();
        const first = new Date(year, month, 1, 12);
        const last = new Date(year, month + 1, 0, 12);
        first.setDate(1 - first.getDay());
        last.setDate(last.getDate() + 6 - last.getDay());
        const query = new URLSearchParams({ start_date: this.formatDate(startDate ?? first), end_date: this.formatDate(endDate ?? last) });
        return this.refresh('assignments', 'assignments?' + query);
    }

    async save(path, body, method = 'POST') {
        const response = await this.request(path, {
            method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
        });
        return response.json();
    }

    async updateMemberConstraints(memberId, data) {
        const result = await this.save('constraints', {
            member_id: memberId,
            constraint_type: data.constraint_type,
            day_of_week: data.constraint_type === 'fixed' ? Number(data.day_of_week) : null,
            specific_date: data.constraint_type === 'date' ? data.specific_date : null,
            is_available: data.is_available === '1',
            reason: data.reason || ''
        });
        await Promise.all([this.updateConstraints(), this.updateAssignments()]);
        return result;
    }

    async deleteConstraint(id) {
        await this.request(`constraints/${id}`, { method: 'DELETE' });
        await Promise.all([this.updateConstraints(), this.updateAssignments()]);
    }

    async deleteAssignment(date) {
        await this.request(`assignments/${date}`, { method: 'DELETE' });
        await this.updateAssignments();
    }

    async updateAssignment(date, memberId, notes = '') {
        await this.save('assignments', { member_id: Number(memberId), date, notes });
        await this.updateAssignments();
    }

    formatDate(date) {
        const day = DateUtils.localDay(date);
        return [String(day.getFullYear()).padStart(4, '0'),
            String(day.getMonth() + 1).padStart(2, '0'), String(day.getDate()).padStart(2, '0')].join('-');
    }

    getMember(id) {
        return this.members.find(member => member.id === id);
    }

    getDateConstraints(date) {
        const day = DateUtils.localDay(date);
        const key = this.formatDate(day);
        const matching = this.constraints.filter(rule => rule.constraint_type === 'date'
            ? rule.specific_date === key : rule.constraint_type === 'fixed' && rule.day_of_week === day.getDay());
        return { positive: matching.filter(rule => rule.is_available), negative: matching.filter(rule => !rule.is_available) };
    }

    isMemberAvailable(id, date) {
        return !this.getDateConstraints(date).negative.some(rule => rule.member_id === id);
    }
}
