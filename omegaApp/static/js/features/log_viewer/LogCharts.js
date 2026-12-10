import { ChartContainer } from '../dashboard/charts/components/ChartContainer.js';
export const logHeader = /^(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}):[\d:,.]+)? - [^\n]+? - ([A-Z]+) - /;

export class LogCharts {
    constructor() {
        this.initializeCharts();
    }

    initializeCharts() {
        // Initialize severity distribution chart
        this.severityChart = new ChartContainer('severityChart', {
            title: 'התפלגות חומרת הלוגים',
            allowedTypes: ['pie', 'doughnut', 'bar'],
            defaultType: 'doughnut',
            metric: 'severity'
        });

        // Initialize timeline chart
        this.timelineChart = new ChartContainer('timelineChart', {
            title: 'תדירות לוגים לאורך זמן',
            allowedTypes: ['line', 'bar'],
            defaultType: 'line',
            metric: 'timeline'
        });

        // Listen for log updates
        document.addEventListener('logsUpdated', (event) => {
            this.updateCharts(event.detail);
        });
    }

    updateCharts(logData) {
        if (!logData) return;

        // Update severity chart
        const severityData = this.prepareSeverityData(logData);
        this.severityChart.updateChart(severityData);

        // Update timeline chart
        const timelineData = this.prepareTimelineData(logData);
        this.timelineChart.updateChart(timelineData);
    }

    prepareSeverityData(logData) {
        const severityCounts = {
            ERROR: 0,
            WARNING: 0,
            INFO: 0,
            DEBUG: 0
        };

        for (const log of Object.values(logData).flat()) {
            const severity = log.match(logHeader)?.[3];
            if (Object.hasOwn(severityCounts, severity)) severityCounts[severity]++;
        }

        return {
            labels: Object.keys(severityCounts),
            datasets: [{
                data: Object.values(severityCounts),
                backgroundColor: [
                    '#dc3545', // ERROR - Red
                    '#ffc107', // WARNING - Yellow
                    '#17a2b8', // INFO - Blue
                    '#6c757d'  // DEBUG - Gray
                ]
            }]
        };
    }

    prepareTimelineData(logData) {
        const counts = new Map();
        const daily = Object.keys(logData).length > 1;
        for (const log of Object.values(logData).flat()) {
            const parsed = log.match(logHeader);
            if (!parsed) continue;
            const [, day, hour] = parsed;
            const bucket = daily || !hour ? day : `${day} ${hour}:00`;
            counts.set(bucket, (counts.get(bucket) || 0) + 1);
        }
        const labels = [...counts.keys()].sort();
        return {
            labels,
            datasets: [{
                label: 'מספר אירועים בתוצאות החיפוש (UTC)',
                data: labels.map(label => counts.get(label)),
                fill: true,
                tension: 0.4,
                borderColor: '#3182ce',
                backgroundColor: 'rgba(49, 130, 206, 0.1)'
            }]
        };
    }

    destroy() {
        if (this.severityChart) {
            this.severityChart.destroy();
        }
        if (this.timelineChart) {
            this.timelineChart.destroy();
        }
    }
} 