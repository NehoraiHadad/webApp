import { appUrl, fetchJson } from '../../core/http.js';

class ServerDashboardService {
    constructor() {
        this.baseUrl = appUrl('api/servers');
    }

    async getAllServers(view = 'summary', version = null) {
        const rows = [];
        let snapshot;
        let total;
        do {
            const params = new URLSearchParams({view, offset: rows.length, limit: 100});
            if (version) params.set('version', version);
            const page = await fetchJson(`${this.baseUrl}?${params}`);
            if (!Array.isArray(page.data)) throw new Error('תבנית מלאי לא תקינה');
            if (view === 'summary') this.deferred = page.deferred_batches === true;
            snapshot = page.snapshot;
            version = snapshot?.version;
            total = page.total ?? page.data.length;
            rows.push(...page.data);
            if (!page.data.length && rows.length < total) throw new Error('חסרה מנת מלאי');
        } while (rows.length < total);
        return {rows, snapshot};
    }

    async getServer(mgmtIp) {
        const response = await fetchJson(`${this.baseUrl}/${encodeURIComponent(mgmtIp)}?view=detail`);
        return response.data;
    }

    async waitForBatch(batchId, onProgress) {
        const url = this.baseUrl + '/dcim/batches/' + batchId;
        let previousCounts;
        let lastChange = Date.now();
        while (true) {
            const receipt = await fetchJson(url);
            onProgress?.(receipt);
            if (receipt.complete) return receipt;
            const counts = JSON.stringify(receipt.counts);
            if (counts !== previousCounts) {
                lastChange = Date.now();
                previousCounts = counts;
            }
            if (Date.now() - lastChange > 120000) throw new Error('העבודה ממתינה לעיבוד');
            await new Promise(resolve => setTimeout(resolve, 1000));
        }
    }

    async bulkUpdateDCIM(updates, inventoryIds = [], onProgress) {
        const analyze = updates.analyze_all === true || Array.isArray(updates.mgmt_ips);
        const ids = analyze ? (updates.mgmt_ips ?? inventoryIds) : Object.keys(updates.updates);
        const results = Object.create(null);
        for (let index = 0; index < ids.length; index += 25) {
            const batch = ids.slice(index, index + 25);
            const body = analyze ? {mgmt_ips: batch} :
                {updates: Object.fromEntries(batch.map(ip => [ip, updates.updates[ip]]))};
            const batchId = crypto.randomUUID?.();
            if (batchId) body.batch_id = batchId;
            if (this.deferred) body.deferred = true;
            try {
                let data = await fetchJson(this.baseUrl + '/dcim/' + (analyze ? 'analyze' : 'update'), {
                    method: 'POST', json: body, allow: [502]
                });
                if (data.status === 'queued') data = await this.waitForBatch(data.batch_id, onProgress);
                if (!data.results) throw new Error(data.error || 'שגיאה בתקשורת עם DCIM');
                Object.assign(results, data.results);
            } catch (error) {
                // Do not replay a write whose outcome might have been lost in transit.
                const receipt = batchId ? await fetchJson(this.baseUrl + '/dcim/batches/' + batchId).catch(() => null) : null;
                for (const ip of batch) {
                    const saved = receipt?.results?.[ip];
                    results[ip] = saved ? {...saved, batch_id: batchId} :
                        {status: error.status < 500 ? 'error' : 'unknown', error: error.message, batch_id: batchId};
                }
                for (const ip of ids.slice(index + batch.length)) {
                    results[ip] = {status: 'error', error: 'הפעולה טרם נשלחה'};
                }
                break;
            }
        }
        return {results};
    }
}

export default new ServerDashboardService();
