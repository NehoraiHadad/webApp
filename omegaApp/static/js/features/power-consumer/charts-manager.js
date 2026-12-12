const currency = new Intl.NumberFormat('he-IL', {style: 'currency', currency: 'ILS'});
const colors = ['#0c756c', '#4677b9'];

function chartConfig(type, estimate) {
    const {labels, basicCosts, totalCosts} = estimate;
    const annual = type === 'pie';
    const data = annual ? {
        labels: ['חשמל בלבד', 'נלווים'],
        datasets: [{
            data: [basicCosts[3], Number((totalCosts[3] - basicCosts[3]).toFixed(2))],
            backgroundColor: colors
        }]
    } : {
        labels,
        datasets: [basicCosts, totalCosts].map((values, index) => ({
            label: ['חשמל בלבד', 'כולל נלווים'][index],
            data: values,
            backgroundColor: colors[index],
            borderColor: colors[index],
            borderRadius: 4
        }))
    };
    return {
        type,
        data,
        options: {
            maintainAspectRatio: false,
            animation: false,
            locale: 'he-IL',
            scales: annual ? {} : {y: {beginAtZero: true, ticks: {callback: value => currency.format(value)}}},
            plugins: {
                legend: {position: 'bottom', rtl: true, labels: {usePointStyle: true, pointStyle: 'circle'}},
                tooltip: {
                    rtl: true,
                    callbacks: {
                        label: ctx => [annual ? ctx.label : ctx.dataset.label, currency.format(ctx.raw)].join(' · ')
                    }
                }
            }
        }
    };
}

class PowerChartsManager {
    charts = new Map();
    type = 'bar';

    updateVisibleChart() {
        // A single active canvas avoids retaining a chart per DCIM search hit.
        for (const chart of this.charts.values()) chart.destroy();
        this.charts.clear();
        const canvas = document.querySelector('canvas[data-estimate]:not([hidden] *)');
        if (!canvas) return;
        const card = canvas.closest('.result-card');
        card?.querySelectorAll('.chart-type-btn').forEach(button => {
            button.setAttribute('aria-pressed', String(button.dataset.type === this.type));
        });
        const chart = new Chart(canvas, chartConfig(this.type, JSON.parse(canvas.dataset.estimate)));
        this.charts.set(canvas.id.slice('powerChart_'.length), chart);
    }
}

document.addEventListener('DOMContentLoaded', () => {
    if (typeof Chart !== 'function') return;
    const manager = new PowerChartsManager();
    window.powerChartsManager = manager;
    manager.updateVisibleChart();
    document.querySelector('.power-consumer-container')?.addEventListener('click', event => {
        const button = event.target.closest('.chart-type-btn');
        if (!button || button.dataset.type === manager.type) return;
        manager.type = button.dataset.type;
        manager.updateVisibleChart();
    });
});
