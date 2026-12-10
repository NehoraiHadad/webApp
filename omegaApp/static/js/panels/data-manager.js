import { elements } from './panels-main.js';
import { showNotification, handleError, formatDate } from './ui-utils.js';
import { handleEditClick } from './modal.js';

const { roomSelect, rackSelect, filterInput, spinnerContainer } = elements;


export async function loadData(howChange) {
    try {
        spinnerContainer.style.display = 'flex';
        const userFilters = buildFilters(howChange);

        const response = await fetch('get_panels', {
            method: "POST",
            headers: {
                'Content-Type': 'application/json',
                'Accept': 'application/json'
            },
            body: JSON.stringify(userFilters)
        });

        if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
        }

        const data = await response.json();

        if (howChange === "room" || !howChange && !rackSelect.value) {
            updateFilterForm(data.filterData);
        }
        updatePanelsTable(data.panelsData);

        
    } catch (error) {
        handleError(error, 'שגיאה בטעינת הנתונים');
    } finally {
        spinnerContainer.style.display = 'none';
    }
}

function buildFilters(howChange) {
    if (howChange === "room") rackSelect.value = "";
    return { filterRoom: roomSelect.value, filterRack: rackSelect.value, filterTextInput: filterInput.value.trim() };
}

function updateFilterForm(racks) {
    rackSelect.replaceChildren(new Option('כל המסדים', ''));
    for (const rack of racks || []) rackSelect.add(new Option(rack, rack));
}

function updatePanelsTable(panels) {
    const table = document.getElementById('panels-table');
    const fragment = document.createDocumentFragment();
    const syncLabels = { pending: 'ממתין לסנכרון', paused: 'סנכרון מושהה', conflict: 'נדרשת בדיקת התנגשות', terminal: 'שגיאת סנכרון' };
    for (const panel of panels) {
        const row = document.createElement('tr');
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'edit-btn';
        button.dataset.rowId = panel.dcim_id;
        button.textContent = '🖊';
        button.setAttribute('aria-label', 'עריכת ' + (panel.name || panel.dcim_id));
        button.addEventListener('click', handleEditClick);
        const actionCell = row.insertCell();
        if (table.dataset.canEdit === "1") actionCell.append(button);
        const status = { '1': '✔', true: '✔', '0': '❌', false: '❌' }[String(panel.status).toLowerCase()] || '';
        const counts = Object.entries(panel.port_counts || {}).map(([dest, n]) => dest + ': ' + n);
        const availability = counts.length ? counts.join(', ') : panel.measurement_state === 'invalid' ? 'נתון לא תקין' : 'לא ידוע';
        const sync = panel.inventory_missing ? 'חסר במלאי האחרון' : syncLabels[panel.sync_state] || '';
        const values = [panel.dcim_id, panel.room, panel.name, panel.rack, panel.u, panel.interface, panel.size,
            panel.destination, status, availability, panel.classification, formatDate(panel.date_created),
            formatDate(panel.date_updated), sync, formatDate(panel.last_seen_at)];
        for (const value of values) row.insertCell().textContent = value ?? '';
        fragment.append(row);
    }
    table.replaceChildren(fragment);
}

function csvCell(cell) {
    let value = cell.textContent;
    if (/^[\t\r\n]|^\s*[=+@-]/.test(value)) value = "'" + value;
    return '"' + value.replaceAll('"', '""') + '"';
}

export function downloadAsCSV() {
    const table = document.getElementById('panels-table').closest('table');
    const csv = Array.from(table.rows, row => Array.from(row.cells).slice(1).map(csvCell).join(','));
    const blob = new Blob(['\uFEFF', csv.join('\r\n')], { type: 'text/csv;charset=utf-8' });
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = 'panels.csv';
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
