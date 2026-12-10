export class ApiError extends Error {
    constructor(response, payload) {
        const message = payload?.message || payload?.error || `HTTP ${response.status}`;
        super(typeof message === 'string' ? message : `HTTP ${response.status}`);
        this.name = 'ApiError';
        this.status = response.status;
        this.code = payload?.code;
        this.requestId = payload?.request_id || response.headers.get('X-Request-ID');
        this.payload = payload;
    }
}

export function can(capability) {
    const capabilities = document.documentElement.dataset.capabilities;
    return capabilities ? JSON.parse(capabilities).includes(capability) : false;
}

export function appUrl(path) {
    const root = document.documentElement.dataset.appRoot || '';
    return root + '/' + path.replace(/^\/+/, '');
}

export async function fetchJson(path, { json, allow = [], ...options } = {}) {
    const headers = new Headers(options.headers);
    headers.set('Accept', 'application/json');
    if (json !== undefined) {
        headers.set('Content-Type', 'application/json');
        options.body = JSON.stringify(json);
    }
    const response = await fetch(path, { ...options, headers });
    if (response.status === 204) return null;
    const payload = await response.json().catch(() => null);
    if ((!response.ok && !allow.includes(response.status)) || payload === null) {
        throw new ApiError(response, payload);
    }
    return payload;
}
