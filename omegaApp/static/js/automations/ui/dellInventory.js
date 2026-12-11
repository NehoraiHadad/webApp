const fields = [
    ['id', 'כינוי iDRAC'],
    ['name', 'שם השרת'],
    ['serial', 'Service Tag'],
    ['model', 'דגם'],
    ['health', 'בריאות'],
    ['state', 'מצב'],
    ['power_state', 'מצב חשמל'],
    ['bios_version', 'גרסת BIOS'],
];

const inventoryMessages = {
    partial: 'התקבלה רשימת רכיבים חלקית.',
    unsupported: 'מלאי רכיבי קושחה אינו זמין בדגם או בגרסה הזו.',
    unavailable: 'קריאת מלאי רכיבי הקושחה נכשלה.',
};

const firmwareScope = {
    installed: 'מותקנת',
    previous: 'קודמת',
    available: 'זמינה',
};

function renderDetails(details, data) {
    const list = details.querySelector('dl');
    list.replaceChildren();
    for (const [key, label] of fields) {
        const term = document.createElement('dt');
        term.textContent = label;
        const value = document.createElement('dd');
        const isolated = document.createElement('bdi');
        isolated.textContent = data[key] ?? 'לא ידוע';
        value.append(isolated);
        list.append(term, value);
    }

    const firmware = details.querySelector('ul');
    firmware.replaceChildren();
    for (const version of data.firmware) {
        const item = document.createElement('li');
        const scope = firmwareScope[version.scope];
        item.textContent = [version.name, version.version ?? 'גרסה לא ידועה', scope]
            .filter(Boolean).join(' · ');
        firmware.append(item);
    }
    details.querySelector('[data-firmware-note]').textContent =
        inventoryMessages[data.firmware_status] ||
        (data.firmware.length ? '' : 'רשימת הרכיבים ריקה.');
    details.hidden = false;
}

export function renderDellInventory(form, service) {
    form.innerHTML = `
        <section class="server-update-form" data-dell-inventory>
            <div class="form-group search-section">
                <label for="dell-search-type">חיפוש לפי</label>
                <select id="dell-search-type" class="form-control-text">
                    <option value="name">כינוי iDRAC</option>
                    <option value="serial_number">Service Tag</option>
                </select>
                <label for="dell-search-term">ערך לחיפוש</label>
                <input id="dell-search-term" class="form-control-text" maxlength="64" required dir="ltr">
                <button type="submit" class="btn-primary btn">חיפוש</button>
            </div>
            <p role="status" data-dell-status></p>
            <div data-dell-details hidden>
                <h3>פרטי השרת</h3>
                <dl></dl>
                <h3>מלאי קושחה</h3>
                <p data-firmware-note></p>
                <ul></ul>
            </div>
        </section>
    `;
    const root = form.querySelector('[data-dell-inventory]');
    const searchType = root.querySelector('#dell-search-type');
    const term = root.querySelector('#dell-search-term');
    const status = root.querySelector('[data-dell-status]');
    const details = root.querySelector('[data-dell-details]');
    let pending;

    const clear = () => {
        pending?.abort();
        pending = null;
        details.hidden = true;
        status.textContent = '';
    };
    searchType.addEventListener('change', clear);
    term.addEventListener('input', clear);
    form.onsubmit = async event => {
        event.preventDefault();
        clear();
        const query = term.value.trim();
        if (!query) {
            status.textContent = 'יש להזין ערך לחיפוש.';
            return;
        }
        const request = new AbortController();
        pending = request;
        status.textContent = 'קורא נתונים מ־iDRAC…';
        try {
            const response = await service.findServer(
                searchType.value, query, {provider: 'dell', signal: request.signal}
            );
            if (request !== pending || !root.isConnected) return;
            status.textContent = response.response;
            if (response.status === 'success') renderDetails(details, response.data);
        } catch (error) {
            if (request === pending && root.isConnected) {
                status.textContent = 'קריאת המלאי מ־Dell iDRAC נכשלה.';
            }
        } finally {
            if (request === pending) pending = null;
        }
    };
}
