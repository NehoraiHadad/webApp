import { appUrl, fetchJson } from '../../core/http.js';

function request(path, options) {
    return fetchJson(appUrl('/api/automations/' + path), options);
}

function post(path, json = {}) {
    return request(path, {method: 'POST', json});
}

export class ServerService {
    findServer(searchType, searchTerm, provider, signal) {
        return request('search_server', {
            method: 'POST',
            json: {search_type: searchType, search_term: searchTerm, provider},
            signal,
            allow: [400, 404, 502, 503],
        });
    }

    async pullFWList(provider) {
        const response = await request('pull-fw-list-package?provider=' + provider);
        return response.data;
    }

    async prepareAutomation(params) {
        const response = await post('prepare-automation', {automation_type: 'server_upgrade', params});
        return response.data;
    }

    preview(id) {
        return post(encodeURIComponent(id) + '/preview');
    }

    initiateAutomation(job) {
        return post('start-automation', {
            automation_type: job.automation_type,
            instance_id: job.instance_id,
            fingerprint: job.plan_fingerprint,
        });
    }

    acknowledge(job) {
        return post(encodeURIComponent(job.instance_id) + '/ack', {
            fingerprint: job.plan_fingerprint, attempt: job.attempt, wait_event: job.wait_event,
        });
    }

    retryDcim(id) {
        return post(encodeURIComponent(id) + '/dcim/retry');
    }

    events(id) {
        return request(encodeURIComponent(id) + '/events');
    }

    fetchAutomations() {
        return request('list');
    }

    untrackAutomation(id) {
        return post('unTrack_automation', {instance_id: id});
    }

    stopAutomation(id) {
        return post('stop-automation', {instance_id: id});
    }

    checkText(text) {
        return post('check-text', {text});
    }
}
