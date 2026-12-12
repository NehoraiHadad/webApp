import { renderServerContext } from '../../core/server-context.js';
import { can } from '../../core/http.js';
import { getServerUpdateFormHTML } from './templates/serverUpdateTemplate.js';
import { appendDetail } from './details.js';

function renderInventory(section, server, dell) {
    const list = section.querySelector('dl');
    list.replaceChildren();
    const fields = dell ? [
        ['כינוי iDRAC', server.id], ['שם השרת', server.name], ['Service Tag', server.serial],
        ['דגם', server.model], ['בריאות', server.health], ['מצב', server.state],
        ['מצב חשמל', server.power_state], ['גרסת BIOS', server.bios_version],
    ] : [
        ['שם השרת', server.usr_lbl || server.name], ['מספר סידורי', server.serial],
        ['גרסה נוכחית', server.version], ['מיקום', server.name],
        ['דומיין', server.domain], ['מזהה שרת (DN)', server.dn],
    ];
    for (const [label, value] of fields) appendDetail(list, label, value || 'לא ידוע');
    if (dell) {
        const firmware = section.querySelector('ul');
        const scopes = {installed: 'מותקנת', previous: 'קודמת', available: 'זמינה'};
        firmware.replaceChildren();
        for (const part of server.firmware || []) {
            const item = document.createElement('li');
            item.dir = 'auto';
            item.textContent = [part.name, part.version || 'גרסה לא ידועה', scopes[part.scope]]
                .filter(Boolean).join(' · ');
            firmware.append(item);
        }
        const notes = {
            partial: 'התקבלה רשימת רכיבים חלקית.',
            unsupported: 'מלאי רכיבי קושחה אינו זמין בדגם או בגרסה הזו.',
            unavailable: 'קריאת מלאי רכיבי הקושחה נכשלה.',
        };
        section.querySelector('[data-firmware-note]').textContent =
            notes[server.firmware_status] || (firmware.children.length ? '' : 'רשימת הרכיבים ריקה.');
    }
    section.hidden = false;
    section.classList.add('visible');
}

export function renderUpgrade(form, service, provider, serial, hasActiveJob, onPrepared) {
    const dell = provider === 'dell';
    form.innerHTML = getServerUpdateFormHTML(dell);
    const type = form.querySelector('#search_type');
    const term = form.querySelector('#search_term');
    const version = form.querySelector('#firmware_version');
    const prepare = form.querySelector('#fw-update-button');
    const status = form.querySelector('#search-status');
    const note = form.querySelector('#package-note');
    const details = form.querySelector('#server_data');
    const matches = form.querySelector('#matching-servers');
    const error = form.querySelector('[role=alert]');
    const choice = form.querySelector('.firmware-choice');
    const canPrepare = can('automation.prepare');
    let server;
    let pending;
    let catalog;
    let catalogFailed = false;

    function checkSelection() {
        const blocked = server?.serial && hasActiveJob(server.serial);
        prepare.disabled = !version.value || !server?.serial || blocked;
        note.textContent = blocked ? 'קיימת עבודת שדרוג פעילה או ממתינה לבדיקת מפעיל עבור השרת.' : '';
    }

    function showPackages() {
        choice.hidden = !canPrepare || catalogFailed || (dell && (!server || !catalog));
        if (choice.hidden || !catalog) return;
        const items = catalog.filter(item => !dell || item.model === server.model);
        const selected = version.value;
        version.replaceChildren(new Option('בחירת חבילה', ''));
        for (const item of items) {
            const label = dell
                ? `${item.component} · ${item.source_version} → ${item.version} (${item.name})`
                : item.name;
            version.add(new Option(label, item.name));
        }
        if (items.some(item => item.name === selected)) version.value = selected;
        version.disabled = !items.length;
        choice.hidden = !items.length;
        checkSelection();
        if (!items.length) note.textContent = 'אין חבילות קושחה מוגדרות שמתאימות לשרת.';
    }

    function clearSearch() {
        pending?.abort();
        server = null;
        details.hidden = true;
        details.classList.remove('visible');
        matches.replaceChildren();
        status.textContent = '';
        error.textContent = '';
        prepare.disabled = true;
        if (canPrepare && (dell ? catalog : catalog?.length)) note.textContent = '';
        if (dell) {
            choice.hidden = true;
            version.value = '';
        }
    }

    function selectServer(result) {
        server = result;
        matches.replaceChildren();
        renderInventory(details, server, dell);
        renderServerContext(details.querySelector('[data-context]'), server.serial);
        showPackages();
    }

    type.addEventListener('change', clearSearch);
    term.addEventListener('input', clearSearch);
    version.addEventListener('change', checkSelection);
    form.onsubmit = async event => {
        event.preventDefault();
        clearSearch();
        const query = term.value.trim();
        if (!query) {
            error.textContent = 'יש להזין ערך לחיפוש.';
            return;
        }
        pending = new AbortController();
        const {signal} = pending;
        status.textContent = 'מחפש שרת…';
        try {
            const response = await service.findServer(type.value, query, provider, signal);
            if (signal.aborted || !form.isConnected) return;
            if (response.status !== 'success') {
                status.textContent = response.response || 'לא נמצא שרת.';
                return;
            }
            const results = Array.isArray(response.data) ? response.data : [response.data];
            status.textContent = '';
            if (results.length === 1) return selectServer(results[0]);
            status.textContent = results.length ? 'יש לבחור שרת מהרשימה' : 'לא נמצא שרת.';
            for (const result of results) {
                const button = document.createElement('button');
                button.type = 'button';
                button.textContent = [result.usr_lbl, result.name, result.serial].filter(Boolean).join(' · ');
                button.onclick = () => {
                    status.textContent = '';
                    selectServer(result);
                };
                matches.append(button);
            }
        } catch {
            if (!signal.aborted) status.textContent = 'שגיאה בחיפוש השרת. אפשר לנסות שוב.';
        }
    };

    prepare.onclick = async () => {
        if (!server?.serial || !version.value || prepare.disabled) return;
        const params = {
            provider, serial_number: server.serial, firmware_version: version.value,
            server_name: dell ? server.id : server.usr_lbl || server.name || server.serial,
        };
        const controls = [...form.elements];
        controls.forEach(control => { control.disabled = true; });
        error.textContent = '';
        status.textContent = 'בודק את תכנית השדרוג…';
        let draft;
        try {
            draft = await service.prepareAutomation(params);
            const preview = await service.preview(draft.instance_id);
            onPrepared(preview);
        } catch (failure) {
            status.textContent = '';
            if (draft) {
                error.textContent = 'הטיוטה נשמרה. אפשר לרענן את התכנית דרך מעקב השדרוגים.';
                return;
            }
            error.textContent = failure.payload?.response || failure.message;
            controls.forEach(control => { control.disabled = false; });
        }
    };

    showPackages();
    if (canPrepare) {
        version.add(new Option('טוען חבילות…', ''));
        service.pullFWList(provider).then(items => {
            catalog = items;
            showPackages();
        }).catch(() => {
            catalogFailed = true;
            choice.hidden = true;
            note.textContent = 'טעינת חבילות הקושחה נכשלה. חיפוש שרתים עדיין זמין.';
        });
    } else {
        note.textContent = 'הרשאות קריאה בלבד.';
    }
    if (serial) {
        type.value = 'serial_number';
        term.value = serial;
    }
    term.focus();
}
