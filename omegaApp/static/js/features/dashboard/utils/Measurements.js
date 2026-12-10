export function summarize(values) {
    const measured = values.filter(Number.isFinite);
    if (!measured.length) return {count: 0, total: null, average: null, maximum: null};
    const total = measured.reduce((sum, value) => sum + value, 0);
    return {count: measured.length, total, average: total / measured.length,
        maximum: measured.reduce((max, value) => Math.max(max, value), -Infinity)};
}

export function displayMetric(value, unit = '') {
    return Number.isFinite(value) ? Math.round(value) + unit : 'אין מדידה';
}

export function storageCapacity(server) {
    const drives = Object.values(server.storage?.disks || {}).flat();
    if (!drives.length || !drives.every(drive => Number.isFinite(drive.capacity_gb))) return null;
    return summarize(drives.map(drive => drive.capacity_gb)).total;
}
