import { firmwareLink } from '../utils/FirmwareLink.js';
import { can } from '../../../core/http.js';
import { escapeHtml } from '../utils/DomUtils.js';
import { showNotification } from '../../../core/notifications.js';
export default class TableView {
    constructor(container) {
        this.container = container;
        this.selectedServers = new Set();
        this.isLoading = false;
        this.lastServers = null;
        this.onUpdateDCIM = null;
    }

    show(servers) {
        const visibleIps = new Set(servers.map(server => server.mgmt_ip));
        this.selectedServers = new Set([...this.selectedServers].filter(ip => visibleIps.has(ip)));
        this.lastServers = servers;
        this.container.classList.remove('hidden');
        this.render(servers);
    }

    hide() {
        this.container.classList.add('hidden');
    }

    render(servers) {
        this.container.innerHTML = `
            <div class="table-wrapper" tabindex="0" role="region" aria-label="טבלת שרתים">
                <table class="servers-table">
                    <thead>
                        <tr>
                            <th><input type="checkbox" id="selectAllServers" aria-label="בחירת כל השרתים המוצגים" ${this.isLoading ? 'disabled' : ''}></th>
                            <th>שם שרת</th>
                            <th>IP</th>
                            <th>מספר סידורי</th>
                            <th>יצרן</th>
                            <th>דגם</th>
                            <th>מיקום</th>
                            <th>זיכרון</th>
                            <th>מעבדים</th>
                            <th>צריכת חשמל</th>
                            <th>סטטוס DCIM</th>
                        </tr>
                    </thead>
                    <tbody>
                        ${servers.map(server => this.renderServerRow(server)).join('')}
                    </tbody>
                </table>
                ${this.isLoading ? '<div class="loading-overlay"><div class="spinner"></div></div>' : ''}
            </div>
            <div class="floating-action-buttons ${this.selectedServers.size === 0 ? 'single-button' : ''}">
                <button class="btn-refresh-dcim">
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                        <path d="M21 12a9 9 0 01-9 9m9-9a9 9 0 00-9-9m9 9H3m9 9a9 9 0 01-9-9m9 9c1.657 0 3-4.03 3-9s-1.343-9-3-9m0 18c-1.657 0-3-4.03-3-9s1.343-9 3-9m-9 9a9 9 0 019-9"/>
                    </svg>
                    <span class="analyze-label">השווה את השרתים המוצגים ל־DCIM</span>
                </button>
                <div class="floating-action-button ${this.selectedServers.size === 0 ? 'hidden' : ''}" id="updateDcimBtn">
                    <span class="selected-count">${this.selectedServers.size} נבחרו</span>
                    <button class="btn-update">
                        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                            <path d="M21 12a9 9 0 01-9 9m9-9a9 9 0 00-9-9m9 9H3m9 9a9 9 0 01-9-9m9 9c1.657 0 3-4.03 3-9s-1.343-9-3-9m0 18c-1.657 0-3-4.03-3-9s1.343-9 3-9m-9 9a9 9 0 019-9"/>
                        </svg>
                        עדכן DCIM
                    </button>
                </div>
            </div>
        `;

        this.setupEventListeners();
        this.updateSelectionControls();
    }

    renderServerRow(server) {
        return `
            <tr data-mgmt-ip="${escapeHtml(server.mgmt_ip)}" class="${this.isLoading ? 'loading' : ''}">
                <td>
                    <input type="checkbox" class="server-select" aria-label="בחירת ${escapeHtml(server.mgmt_ip)}"
                           data-mgmt-ip="${escapeHtml(server.mgmt_ip)}"
                           ${this.selectedServers.has(server.mgmt_ip) ? 'checked' : ''}
                           ${this.isLoading ? 'disabled' : ''}>
                </td>
                <td><button class="server-details-btn" aria-haspopup="dialog">${escapeHtml(server.hostname || server.mgmt_ip)}</button></td>
                <td>${escapeHtml(server.mgmt_ip ?? 'N/A')}</td>
                <td><bdi>${escapeHtml(server.serial || '—')}</bdi>${firmwareLink(server)}</td>
                <td>${escapeHtml(server.vendor ?? '—')}</td>
                <td>${escapeHtml(server.model ?? 'N/A')}</td>
                <td>${escapeHtml(server.location?.data_center ?? 'N/A')}</td>
                <td>
                    <div class="specs-cell">
                        <span class="specs-primary">${escapeHtml(server.memory?.total ?? 'N/A')} GiB</span>
                    </div>
                </td>
                <td>
                    <div class="specs-cell">
                        <span class="specs-primary">${escapeHtml(server.processors?.count ?? 'N/A')} CPU</span>
                        <span class="specs-secondary">${escapeHtml(server.processors?.total_cores ?? 'N/A')} ליבות</span>
                    </div>
                </td>
                <td>
                    <div class="power-cell">
                        <span class="power-value">${server.power?.avg == null ? 'אין מדידה' : escapeHtml(server.power.avg) + 'W'}</span>
                        ${server.power?.min != null && server.power?.max != null ?
                            `<span class="power-range">${escapeHtml(server.power.min)}–${escapeHtml(server.power.max)}W</span>` : ''}
                    </div>
                </td>
                <td>
                    ${this.renderDCIMStatus(server)}
                </td>
            </tr>
            ${this.renderDifferencesRow(server)}
        `;
    }

    renderDCIMStatus(server) {
        const statusClasses = {
            'not_found': 'dcim-not-found',
            'found_with_differences': 'dcim-differences',
            'found_match': 'dcim-match',
            'error': 'dcim-error'
        };

        const statusText = {
            'not_found': 'לא נמצא',
            'found_with_differences': 'נמצאו פערים',
            'found_match': 'תואם',
            'error': 'שגיאה',
            'unknown': 'התוצאה דורשת אימות',
            'pending': 'בתהליך',
            'not_analyzed': 'טרם נבדק',
            'not_available': 'DCIM אינו זמין'
        };

        const status = server.dcim_status || 'not_analyzed';
        const statusClass = Object.hasOwn(statusClasses, status) ? statusClasses[status] : '';
        const text = Object.hasOwn(statusText, status) ? statusText[status] : 'לא ידוע';

        return `
            <div class="dcim-status ${statusClass} ${this.isLoading ? 'loading' : ''}">
                <span class="status-text">${text}</span>
                ${server.dcim_error ? '<span class="dcim-message">' + escapeHtml(server.dcim_error) + '</span>' : ''}
                ${server.dcim_candidates?.length ? '<ul>' + server.dcim_candidates.map(asset =>
                    '<li>' + escapeHtml(asset.name || asset.id) + ' (' + escapeHtml(asset.id) + ')</li>').join('') + '</ul>' : ''}
                ${status === 'found_with_differences' && !this.isLoading && server.dcim_differences?.length > 0 ? 
                    '<button class="btn-show-differences" aria-expanded="false">הצג פערים</button>' :
                    ''}
            </div>
        `;
    }

    renderDifferencesRow(server) {
        if (!server.dcim_differences?.length) return '';

        const differences = server.dcim_differences.map(diff => `
            <div class="difference-item">
                <span class="difference-field">${escapeHtml(diff.label || diff.field)}:</span>
                <span class="server-value">בשרת · ${escapeHtml(diff.server_value)}</span>
                <span class="dcim-value">ב־DCIM · ${escapeHtml(diff.dcim_value)}</span>
            </div>
        `).join('');

        return `
            <tr class="differences-row hidden" data-mgmt-ip="${escapeHtml(server.mgmt_ip)}">
                <td colspan="11">
                    <div class="differences-container">
                        <h4>פערים מול DCIM:</h4>
                        ${differences}
                    </div>
                </td>
            </tr>
        `;
    }

    setupEventListeners() {
        this.container.querySelectorAll('.server-details-btn').forEach((button, index) => {
            button.addEventListener('click', () => this.onServerSelect?.(this.lastServers[index]));
        });

        // Select all checkbox
        const selectAllCheckbox = this.container.querySelector('#selectAllServers');
        if (selectAllCheckbox) {
            selectAllCheckbox.addEventListener('change', (e) => {
                const checkboxes = Array.from(this.container.querySelectorAll('.server-select'));
                checkboxes.forEach(checkbox => {
                    checkbox.checked = e.target.checked;
                    const mgmtIp = checkbox.dataset.mgmtIp;
                    if (e.target.checked) {
                        this.selectedServers.add(mgmtIp);
                    } else {
                        this.selectedServers.delete(mgmtIp);
                    }
                });

                this.updateSelectionControls();
            });
        }

        // Individual server checkboxes
        const serverCheckboxes = this.container.querySelectorAll('.server-select');
        serverCheckboxes.forEach(checkbox => {
            checkbox.addEventListener('change', (e) => {
                const mgmtIp = e.target.dataset.mgmtIp;
                this.toggleServerSelection(mgmtIp, e.target.checked);
            });
        });

        // Show differences buttons
        const diffButtons = this.container.querySelectorAll('.btn-show-differences');
        diffButtons.forEach(button => {
            button.addEventListener('click', (e) => {
                const row = e.target.closest('tr');
                const differences = row.nextElementSibling;
                if (differences?.classList.contains('differences-row')) {
                    const hidden = differences.classList.toggle('hidden');
                    button.setAttribute('aria-expanded', String(!hidden));
                    button.textContent = hidden ? 'הצג פערים' : 'הסתר פערים';
                }
            });
        });

        // Update DCIM floating button
        const updateButton = this.container.querySelector('.btn-update');
        updateButton?.addEventListener('click', () => {
            if (!this.isLoading && this.selectedServers.size > 0) {
                this.updateDCIM(this.getSelectedUpdates());
            }
        });

        // Add refresh DCIM status button handler
        const refreshButton = this.container.querySelector('.btn-refresh-dcim');
        refreshButton?.addEventListener('click', async () => {
            if (!this.isLoading) {
                try {
                    this.setLoading(true);
                    const selected = [...this.selectedServers];
                    const visible = this.lastServers.map(server => server.mgmt_ip);
                    await this.onUpdateDCIM({mgmt_ips: selected.length ? selected : visible});
                } finally {
                    this.setLoading(false);
                }
            }
        });
    }

    toggleServerSelection(mgmtIp, selected) {
        if (selected) {
            this.selectedServers.add(mgmtIp);
        } else {
            this.selectedServers.delete(mgmtIp);
        }
        
        this.updateSelectionControls();
    }

    updateSelectionControls() {
        const count = this.selectedServers.size;
        const writable = can('dcim.asset_write');
        const compare = this.container.querySelector('.btn-refresh-dcim');
        compare.hidden = !can('dcim.search');
        compare.disabled = this.isLoading || !this.lastServers.length;
        this.container.querySelector('.btn-update').disabled =
            this.isLoading || !Object.keys(this.getSelectedUpdates().updates).length;
        this.container.querySelector('.analyze-label').textContent = count ?
            'השווה את השרתים שנבחרו ל־DCIM' : 'השווה את השרתים המוצגים ל־DCIM';
        this.container.querySelector('.floating-action-buttons').classList.toggle('single-button', count === 0);
        this.container.querySelector('#updateDcimBtn').classList.toggle('hidden', count === 0 || !writable);
        this.container.querySelector('.selected-count').textContent = count + ' נבחרו';
        const selectAll = this.container.querySelector('#selectAllServers');
        const total = this.lastServers?.length || 0;
        selectAll.checked = count > 0 && count === total;
        selectAll.indeterminate = count > 0 && count < total;
    }

    getSelectedUpdates() {
        const updates = Object.create(null);
        for (const server of this.lastServers || []) {
            if (!this.selectedServers.has(server.mgmt_ip) || server.dcim_status !== 'found_with_differences') continue;
            const fields = (server.dcim_differences || [])
                .filter(diff => diff.field && diff.server_value != null)
                .map(diff => diff.field);
            if (fields.length) updates[server.mgmt_ip] = [...new Set(fields)];
        }
        return { updates };
    }

    setUpdateDCIMHandler(handler) {
        this.onUpdateDCIM = handler;
    }

    async updateDCIM(updates) {
        try {
            this.setLoading(true);
            
            if (!Object.keys(updates.updates).length) {
                showNotification('info', 'לא נמצאו פערים לעדכון בשרתים שנבחרו');
                return;
            }
            await this.onUpdateDCIM?.(updates);
        } catch (error) {
            showNotification('error', error.message);
        } finally {
            this.setLoading(false);
        }
    }

    setLoading(loading) {
        this.isLoading = loading;
        this.render(this.lastServers || []);
    }
}
