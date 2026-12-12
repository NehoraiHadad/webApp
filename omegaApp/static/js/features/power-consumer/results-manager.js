import './charts-manager.js';

const cards = document.querySelectorAll('.result-card');
const previous = document.getElementById('prev-result');
const next = document.getElementById('next-result');
const picker = document.getElementById('choose-result');
const current = document.getElementById('current-result');
let index = 0;

function showResult(target) {
    if (target === index || !cards[target]) return;
    cards[index].hidden = true;
    cards[target].hidden = false;
    index = target;
    picker.selectedIndex = index;
    current.textContent = index + 1;
    previous.disabled = index === 0;
    next.disabled = index === cards.length - 1;
    window.powerChartsManager?.updateVisibleChart();
}

if (picker) {
    previous.addEventListener('click', () => showResult(index - 1));
    next.addEventListener('click', () => showResult(index + 1));
    picker.addEventListener('change', () => showResult(picker.selectedIndex));
    document.addEventListener('keydown', event => {
        if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey ||
            event.target.closest('dialog, input, select, textarea, [contenteditable]')) return;
        if (event.key === 'ArrowLeft') showResult(index + 1);
        if (event.key === 'ArrowRight') showResult(index - 1);
    });
}
