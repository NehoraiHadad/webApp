
class PowerChartsManager {
    constructor() {
        this.charts = new Map();
        this.currentType = 'bar';
        this.init();
    }

    init() {
        const canvases = document.querySelectorAll('[id^="powerChart_"]');
        canvases.forEach(canvas => {
            const assetId = canvas.id.slice('powerChart_'.length);
            this.createChart(canvas, assetId);
        });

        document.querySelectorAll('.chart-type-btn').forEach(btn => {
            btn.addEventListener('click', () => this.changeChartType(btn.dataset.type));
        });
    }

    createChart(canvas, assetId) {
        const powerData = this.getPowerData(assetId);
        if (!powerData) return;

        const ctx = canvas.getContext('2d');
        const config = this.getChartConfig(powerData);

        config.options = {
            ...config.options,
            animation: {
                duration: 750,
                easing: 'easeInOutQuart'
            }
        };

        const chart = new Chart(ctx, config);
        this.charts.set(assetId, chart);
    }

    getChartConfig(powerData) {
        const configs = {
            bar: {
                type: 'bar',
                data: this.getBarData(powerData),
                options: this.getBarOptions()
            },
            line: {
                type: 'line',
                data: this.getLineData(powerData),
                options: this.getLineOptions()
            },
            pie: {
                type: 'pie',
                data: this.getPieData(powerData),
                options: this.getPieOptions()
            }
        };

        return configs[this.currentType];
    }

    getBarData(powerData) {
        return {
            labels: powerData.labels,
            datasets: [
                {
                    label: 'עלות חשמל בלבד',
                    data: powerData.basicCosts,
                    backgroundColor: 'rgba(54, 162, 235, 0.5)',
                    borderColor: 'rgba(54, 162, 235, 1)',
                    borderWidth: 1
                },
                {
                    label: 'עלות כולל נלווים',
                    data: powerData.totalCosts,
                    backgroundColor: 'rgba(255, 99, 132, 0.5)',
                    borderColor: 'rgba(255, 99, 132, 1)',
                    borderWidth: 1
                }
            ]
        };
    }

    getLineData(powerData) {
        return {
            labels: powerData.labels,
            datasets: [
                {
                    label: 'עלות חשמל בלבד',
                    data: powerData.basicCosts,
                    borderColor: 'rgba(54, 162, 235, 1)',
                    tension: 0.4,
                    fill: false
                },
                {
                    label: 'עלות כולל נלווים',
                    data: powerData.totalCosts,
                    borderColor: 'rgba(255, 99, 132, 1)',
                    tension: 0.4,
                    fill: false
                }
            ]
        };
    }

    getPieData(powerData) {
        return {
            labels: ['עלות חשמל בלבד', 'עלות נלווים'],
            datasets: [{
                data: [
                    powerData.basicCosts[3],
                    powerData.totalCosts[3] - powerData.basicCosts[3]
                ],
                backgroundColor: [
                    'rgba(54, 162, 235, 0.8)',
                    'rgba(255, 99, 132, 0.8)'
                ]
            }]
        };
    }

    changeChartType(newType) {
        if (this.currentType === newType) return;

        this.currentType = newType;

        document.querySelectorAll('.chart-type-btn').forEach(btn => {
            btn.classList.toggle('active', btn.dataset.type === newType);
        });

        this.charts.forEach((chart, assetId) => {
            const powerData = this.getPowerData(assetId);
            const newConfig = this.getChartConfig(powerData);

            chart.destroy();
            const canvas = document.getElementById(`powerChart_${assetId}`);
            const ctx = canvas.getContext('2d');
            this.charts.set(assetId, new Chart(ctx, newConfig));
        });
    }

    getPowerData(assetId) {
        const canvas = document.getElementById(`powerChart_${assetId}`);
        return canvas?.dataset.estimate ? JSON.parse(canvas.dataset.estimate) : null;
    }

    updateVisibleChart() {
        const activeCard = document.querySelector('.result-card.active');
        if (activeCard) {
            const assetId = activeCard.dataset.assetId;
            const chart = this.charts.get(assetId);
            if (chart) {
                chart.update();
            }
        }
    }

    getBarOptions() {
        return {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                title: {
                    display: true,
                    text: 'השוואת עלויות לפי תקופה',
                    font: {
                        size: 16
                    }
                },
                legend: {
                    position: 'top',
                    align: 'center',
                    labels: {
                        font: {
                            size: 12
                        }
                    }
                },
                tooltip: {
                    callbacks: {
                        label: function (context) {
                            let label = context.dataset.label || '';
                            if (label) {
                                label += ': ';
                            }
                            label += new Intl.NumberFormat('he-IL', {
                                style: 'currency',
                                currency: 'ILS',
                                minimumFractionDigits: 2,
                                maximumFractionDigits: 2
                            }).format(context.raw);
                            return label;
                        }
                    }
                }
            },
            scales: {
                y: {
                    beginAtZero: true,
                    title: {
                        display: true,
                        text: 'עלות בש"ח'
                    },
                    ticks: {
                        callback: function (value) {
                            return new Intl.NumberFormat('he-IL', {
                                style: 'currency',
                                currency: 'ILS',
                                minimumFractionDigits: 0,
                                maximumFractionDigits: 0
                            }).format(value);
                        }
                    }
                }
            },
            layout: {
                padding: {
                    top: 40,
                    right: 10,
                    bottom: 10,
                    left: 10
                }
            }
        };
    }

    getLineOptions() {
        return {
            ...this.getBarOptions(),
            elements: {
                line: {
                    tension: 0.4
                }
            }
        };
    }

    getPieOptions() {
        return {
            ...this.getBarOptions(),
            plugins: {
                title: {
                    display: true,
                    text: 'התפלגות עלויות שנתית',
                    font: {
                        size: 16
                    }
                },
                legend: {
                    position: 'top',
                    padding: 20
                }
            }
        };
    }
}

document.addEventListener('DOMContentLoaded', () => {
    if (typeof Chart === 'function') window.powerChartsManager = new PowerChartsManager();
});
