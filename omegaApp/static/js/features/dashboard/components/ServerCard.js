import { escapeHtml } from '../utils/DomUtils.js';
import { firmwareLink } from '../utils/FirmwareLink.js';

function metric(value, unit) {
    return Number.isFinite(value) ? `<bdi dir="ltr">${value} ${unit}</bdi>` : 'אין מדידה';
}

export default class ServerCard {
    constructor(server, onServerClick) {
        this.server = server;
        this.onServerClick = onServerClick;
    }

    render() {
        const server = this.server;
        const card = document.createElement('article');
        card.className = 'server-card';
        card.dataset.mgmtIp = server.mgmt_ip;
        const location = server.location || {};
        const fields = [
            ['דגם', [server.vendor, server.model].filter(Boolean).join(' ')],
            ['מספר סידורי', server.serial],
            ['מיקום', [location.data_center, location.room, location.rack].filter(Boolean).join(' / ')],
            ['מעבדים', server.processors?.count],
            ['זיכרון', server.memory?.total == null ? null : server.memory.total + ' GiB']
        ];
        card.innerHTML = `
            <div class="server-card-heading">
                <h2><button type="button" aria-haspopup="dialog">${escapeHtml(server.hostname || 'פרטי שרת')}</button></h2>
                <bdi>${escapeHtml(server.mgmt_ip)}</bdi>
            </div>
            <dl>${fields.map(([label, value]) => `
                <dt>${label}</dt><dd><bdi>${escapeHtml(value ?? '—') || '—'}</bdi></dd>
            `).join('')}</dl>
            <div class="server-card-metrics">
                <span>צריכה <strong>${metric(server.power?.avg, 'W')}</strong></span>
                <span>טמפרטורה <strong>${metric(server.temperature?.avg, '°C')}</strong></span>
            </div>
            <div class="server-card-actions"><span aria-hidden="true">פרטי שרת</span>${firmwareLink(server)}</div>
        `;
        card.querySelector('button').addEventListener('click', () => this.onServerClick(server));
        return card;
    }
}
