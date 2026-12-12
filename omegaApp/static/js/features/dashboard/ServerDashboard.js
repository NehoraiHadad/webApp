import ServerDashboardService from './ServerDashboardService.js';
import ServerCard from './components/ServerCard.js';
import ServerDetails from './components/ServerDetails.js';
import AnalyticsView from './components/AnalyticsView.js';
import TableView from './components/TableView.js';
import RackView from './components/RackView.js';
import { showNotification } from '../../core/notifications.js';
import {ErrorHandler} from '../../core/error-handler.js';

export default class ServerDashboard {
    constructor(containerId) {
        this.container = document.getElementById(containerId);
        this.servers = [];
        this.selectedServer = null;
        this.init();
    }

    async init() {
        this.createLayout();
        this.setupDCIMHandlers();
        await this.loadServers();
        this.setupRefreshInterval();
    }

    createLayout() {
        this.container.innerHTML = `
            <div class="dashboard-header">
                <h1>מלאי שרתים</h1>
                <div class="dashboard-stats">
                    <span>מוצגים <strong id="serverCount" dir="ltr" role="status">—</strong></span>
                    <span>צורכים חשמל <strong id="activeServers">—</strong></span>
                    <span>צריכה כוללת <strong id="totalPower" dir="ltr">—</strong></span>
                </div>
                <button type="button" id="refreshInventory">רענון מלאי</button>
            </div>
            <div class="inventory-controls">
                <input type="search" id="searchInput" aria-label="חיפוש שרתים" placeholder="חיפוש לפי שם, IP, מספר סידורי, דגם או מיקום">
                <select id="filterSelect" aria-label="אתר">
                    <option value="">כל האתרים</option>
                </select>
                <select id="vendorSelect" aria-label="יצרן">
                    <option value="">כל היצרנים</option>
                </select>
                <select id="viewSelect" aria-label="תצוגת מלאי">
                    <option value="cards">כרטיסים</option>
                    <option value="table">טבלה והשוואה ל־DCIM</option>
                    <option value="analytics">אנליטיקה</option>
                    <option value="rack">מפת ארון</option>
                </select>
                <button type="button" id="resetInventory">איפוס</button>
            </div>
            <p id="inventoryStatus"></p>
            <p id="inventoryBatchProgress" role="status"></p>
            <p id="inventoryError" role="alert"></p>
            <div class="dashboard-content">
                <p id="inventoryEmpty" hidden></p>
                <div id="serversGrid" class="servers-grid"></div>
                <div id="analyticsView" class="analytics-view hidden"></div>
                <div id="tableView" class="table-view hidden"></div>
                <div id="rackView" class="rack-view hidden"></div>
            </div>
        `;

        this.searchInput = document.getElementById('searchInput');
        const params = new URLSearchParams(location.search);
        this.serialFilter = params.get('serial')?.trim().toLowerCase();
        this.rackFilter = params.get('rack')?.trim().toLowerCase();
        this.searchInput.value = params.get('serial') || params.get('rack') || '';
        this.vendorSelect = document.getElementById('vendorSelect');
        this.refresh = document.getElementById('refreshInventory');
        this.reset = document.getElementById('resetInventory');
        this.filterSelect = document.getElementById('filterSelect');
        this.viewSelect = document.getElementById('viewSelect');
        this.serversGrid = document.getElementById('serversGrid');
        this.serverDetails = new ServerDetails();
        this.analyticsView = new AnalyticsView(document.getElementById('analyticsView'), this.servers);
        this.tableView = new TableView(document.getElementById('tableView'));
        this.rackView = new RackView(document.getElementById('rackView'));

        this.tableView.onServerSelect = (server) => this.showServerDetails(server);
        this.rackView.onServerSelect = (server) => this.showServerDetails(server);

        this.setupEventListeners();
    }

    setupEventListeners() {
        this.searchInput.addEventListener('input', () => {
            this.clearLinkedFilter();
            this.switchView();
        });
        for (const control of [this.filterSelect, this.vendorSelect, this.viewSelect]) {
            control.addEventListener('change', () => this.switchView());
        }
        this.refresh.addEventListener('click', () => this.loadServers());
        this.reset.addEventListener('click', () => {
            this.clearLinkedFilter();
            this.searchInput.value = '';
            this.filterSelect.value = '';
            this.vendorSelect.value = '';
            this.switchView();
            this.searchInput.focus();
        });
    }

    clearLinkedFilter() {
        if (!this.serialFilter && !this.rackFilter) return;
        this.serialFilter = '';
        this.rackFilter = '';
        const url = new URL(location.href);
        url.searchParams.delete('serial');
        url.searchParams.delete('rack');
        history.replaceState(history.state, '', url);
    }

    async loadServers() {
        if (this.refresh.disabled || this.tableView.isLoading) return;
        this.refresh.disabled = true;
        this.refresh.textContent = 'טוען מלאי…';
        const errorMessage = document.getElementById('inventoryError');
        try {
            const { rows, snapshot } = await ServerDashboardService.getAllServers();
            if (this.tableView.isLoading) return;
            this.snapshot = snapshot;
            this.analyticsData = null;
            this.tableView.selectedServers.clear();
            this.servers = rows;
            errorMessage.textContent = '';
            this.updateOptions(this.filterSelect, rows.map(s => s.location?.data_center));
            this.updateOptions(this.vendorSelect, rows.map(s => s.vendor));
            this.switchView();
        } catch (error) {
            errorMessage.textContent = this.servers.length ?
                'הרענון נכשל. הנתונים מהטעינה הקודמת עדיין מוצגים.' : 'טעינת המלאי נכשלה. נסו לרענן שוב.';
            ErrorHandler.handleAPIError(error);
        } finally {
            this.refresh.disabled = false;
            this.refresh.textContent = 'רענון מלאי';
        }
    }

    updateOptions(select, values) {
        const previous = select.value;
        const options = new Set(values.filter(Boolean));
        select.replaceChildren(select.options[0]);
        for (const value of [...options].sort()) select.add(new Option(value, value));
        if (options.has(previous)) select.value = previous;
    }

    renderServersGrid(servers) {
        const cards = servers.map(server => new ServerCard(server, item => this.showServerDetails(item)).render());
        this.serversGrid.replaceChildren(...cards);
    }

    async renderAnalytics() {
        this.analyticsData ??= ServerDashboardService.getAllServers('analytics', this.snapshot?.version);
        const pending = this.analyticsData;
        try {
            const {rows} = await pending;
            if (pending !== this.analyticsData || this.viewSelect.value !== 'analytics') return;
            const metrics = new Map(rows.map(row => [row.mgmt_ip, row]));
            this.analyticsView.updateServers(this.getFilteredServers().map(server => ({
                ...server, ...metrics.get(server.mgmt_ip)
            })));
        } catch (error) {
            if (pending === this.analyticsData) {
                this.analyticsData = null;
                ErrorHandler.handleAPIError(error);
            }
        }
    }

    async showServerDetails(server) {
        this.selectedServer = server;
        try {
            const detail = await ServerDashboardService.getServer(server.mgmt_ip);
            if (this.selectedServer === server) this.serverDetails.show(detail);
        } catch (error) {
            ErrorHandler.handleAPIError(error);
        }
    }

    switchView() {
        const view = this.viewSelect.value;
        const filteredServers = this.getFilteredServers();

        this.updateDashboardStats(filteredServers);
        this.reset.disabled = !(this.searchInput.value || this.filterSelect.value || this.vendorSelect.value);
        const empty = document.getElementById('inventoryEmpty');
        empty.hidden = filteredServers.length > 0;
        empty.textContent = this.servers.length ? 'לא נמצאו שרתים שמתאימים לסינון.' : 'אין שרתים במלאי.';
        this.selectedServer = null;
        this.serversGrid.classList.add('hidden');
        this.analyticsView.container.classList.add('hidden');
        this.tableView.hide();
        this.rackView.hide();

        if (!filteredServers.length) {
            this.tableView.selectedServers.clear();
            return;
        }
        switch (view) {
            case 'cards':
                this.serversGrid.classList.remove('hidden');
                this.renderServersGrid(filteredServers);
                break;
            case 'analytics':
                this.analyticsView.container.classList.remove('hidden');
                this.renderAnalytics();
                break;
            case 'table':
                this.tableView.show(filteredServers);
                break;
            case 'rack':
                this.rackView.show(filteredServers);
                break;
        }
    }

    getFilteredServers() {
        const terms = this.searchInput.value.trim().toLowerCase().split(/\s+/);
        const site = this.filterSelect.value;
        const vendor = this.vendorSelect.value;
        return this.servers.filter(server => {
            if (site && server.location?.data_center !== site) return false;
            if (vendor && server.vendor !== vendor) return false;
            if (this.serialFilter) return server.serial?.trim().toLowerCase() === this.serialFilter;
            if (this.rackFilter) return server.location?.rack?.trim().toLowerCase() === this.rackFilter;
            if (!terms[0]) return true;
            const fields = [server.hostname, server.mgmt_ip, server.serial, server.vendor, server.model,
                ...Object.values(server.location || {})].join(' ').toLowerCase();
            return terms.every(term => fields.includes(term));
        });
    }

    setupRefreshInterval() {
        // Refresh data every 5 minutes
        setInterval(() => this.loadServers(), 5 * 60 * 1000);
    }

    setupDCIMHandlers() {
        // Set up handler for DCIM updates in table view
        this.tableView.setUpdateDCIMHandler(async (updates) => {
            try {
                const result = await ServerDashboardService.bulkUpdateDCIM(updates, this.servers.map(s => s.mgmt_ip), receipt => {
                    const progress = document.getElementById('inventoryBatchProgress');
                    const count = Object.keys(receipt.results).length;
                    const pending = ['pending','in_progress','queued','processing'].reduce((n, state) => n + (receipt.counts[state] || 0), 0);
                    if (progress) progress.textContent = `מנה ${receipt.batch_id} · הושלמו ${count - pending}/${count}`;
                });
                const analyze = updates.analyze_all === true || Array.isArray(updates.mgmt_ips);
                const selected = new Set(analyze ? updates.mgmt_ips : Object.keys(updates.updates));
                let succeeded = 0;
                let failed = 0;
                let skipped = 0;
                let pending = 0;
                for (const server of this.servers) {
                    const ip = server.mgmt_ip;
                    if (!updates.analyze_all && !selected.has(ip)) continue;
                    const row = result.results[ip];
                    if (['queued','processing','in_progress','pending'].includes(row?.status)) {
                        server.dcim_status = 'pending';
                        server.dcim_error = 'ממתין לעיבוד · ' + row.batch_id;
                        pending++;
                        continue;
                    }
                    server.dcim_error = row?.error || '';
                    server.dcim_candidates = row?.candidates || [];
                    if (analyze) {
                        server.dcim_status = row?.status || 'error';
                        server.dcim_differences = row?.differences || [];
                    } else if (!row || row.status === 'unknown') {
                        server.dcim_status = 'unknown';
                        server.dcim_differences = [];
                    } else if (row.status === 'success') {
                        const written = new Set(row.updated_fields || []);
                        server.dcim_differences = (server.dcim_differences || []).filter(diff => !written.has(diff.field));
                        server.dcim_status = server.dcim_differences.length ? 'found_with_differences' : 'found_match';
                        this.tableView.selectedServers.delete(ip);
                    }
                    if (!row || ['error','unknown'].includes(row.status)) failed++;
                    else if (row.status === 'no_updates') skipped++;
                    else succeeded++;
                }
                this.switchView();
                if (!analyze || failed || pending) {
                    const action = analyze ? 'נבדקו' : 'עודכנו';
                    showNotification(failed || skipped || pending ? 'warning' : 'success',
                        action + ': ' + succeeded + ' · נכשלו: ' + failed + ' · ללא עדכון: ' + skipped + ' · ממתינים: ' + pending);
                }
            } catch (error) {
                console.error('Error updating DCIM:', error);
                showNotification('error', error.message);
            }
        });
    }

    updateDashboardStats(rows) {
        document.getElementById('serverCount').textContent = rows.length + ' / ' + this.servers.length;
        const power = rows.map(server => server.power?.avg).filter(Number.isFinite);
        const temperatureCount = rows.filter(server => Number.isFinite(server.temperature?.avg)).length;
        document.getElementById('activeServers').textContent = power.length ? power.filter(value => value > 0).length : '—';
        document.getElementById('totalPower').textContent = power.length ?
            Math.round(power.reduce((sum, value) => sum + value, 0)) + 'W' : 'אין מדידה';
        const status = this.snapshot;
        const notes = [`כיסוי מדידות: חשמל ${power.length}/${rows.length}, טמפרטורה ${temperatureCount}/${rows.length}`];
        if (status?.oldest_source_at) notes.push('קובץ המקור הוותיק ביותר: ' + new Date(status.oldest_source_at).toLocaleString('he-IL'));
        if (status?.loaded_at) notes.push('נטען ' + new Date(status.loaded_at).toLocaleString('he-IL'));
        if (status?.status === 'stale') notes.push('שגיאה בטעינה, מוצגת התמונה התקינה האחרונה');
        if (status?.status === 'unavailable') notes.push('המלאי אינו זמין');
        if (Object.keys(status?.duplicates || {}).length) notes.push('מזהים כפולים: ' + Object.keys(status.duplicates).join(', '));
        if (status?.diagnostics?.length || status?.field_warnings) notes.push('שגיאות בקלט: ' + ((status.diagnostics?.length || 0) + (status.field_warnings || 0)));
        document.getElementById('inventoryStatus').textContent = notes.join(' · ');
    }
}
