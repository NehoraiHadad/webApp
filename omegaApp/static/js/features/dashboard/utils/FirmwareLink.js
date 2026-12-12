import { appUrl, can } from '../../../core/http.js';
import { escapeHtml } from './DomUtils.js';

export function firmwareLink(server) {
    const serial = String(server.serial || '').trim();
    if (!serial || serial.length > 64 || /^(?:unknown|n\/?a|none|null|[-—]+)$/i.test(serial) ||
        server.duplicate_sources?.length || !can('automation.read')) return '';

    const identity = [server.vendor, server.model].join(' ');
    const dell = /\b(?:Dell|PowerEdge)\b/i.test(identity);
    const cisco = /\b(?:Cisco|UCS)/i.test(identity);
    if (dell === cisco) return '';

    const params = new URLSearchParams({ provider: dell ? 'dell' : 'ucs', serial });
    return `<a class="firmware-link" href="${escapeHtml(appUrl('automations/') + '?' + params)}"
        aria-label="בדיקת קושחה עבור ${escapeHtml(serial)}">בדיקת קושחה</a>`;
}
