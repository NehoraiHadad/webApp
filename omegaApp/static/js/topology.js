const root = document.querySelector('.topology');
const control = id => document.getElementById('map-' + id);
const query = control('query');
const room = control('room');
const filter = control('filter');
const compare = control('compare');
const list = control('list');
const elevations = control('elevations');
const status = control('status');
const warning = control('warning');
const params = new URLSearchParams(location.search);
const watts = n => n == null ? 'אין מדידה' : n.toLocaleString('he-IL', { maximumFractionDigits: 1 }) + ' W';
const locationName = rack => [rack.site, rack.room || 'חדר לא ידוע', rack.row].filter(Boolean).join(' / ');
const label = rack => rack.rack || 'ללא מסד';
const rackName = rack => locationName(rack) + ' · ' + label(rack);
let racks = [];
let selected;
let loaded = false;

function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text != null) element.textContent = text;
    if (className) element.className = className;
    return element;
}

function assetRow(item) {
    const line = node('li', null, 'map-item ' + item.kind);
    if (item.conflict) line.classList.add('overlap');
    const unit = item.unit ? 'U' + item.unit : 'U ?';
    const span = item.height > 1 && item.unit ? '–' + (item.unit + item.height - 1) : '';
    const unitLabel = node('bdi', unit + span, 'map-position');
    unitLabel.dir = 'ltr';
    const body = node('div');
    const name = node(item.url ? 'a' : 'strong', item.title);
    if (item.url) name.href = item.url;
    name.dir = 'auto';
    body.append(name);
    if (item.detail && item.detail !== item.title) body.append(node('bdi', item.detail, 'map-detail'));
    for (const flag of item.flags) body.append(node('span', flag, 'map-flag'));
    if (item.conflict) body.append(node('span', 'חפיפה', 'map-flag'));
    const info = node('div', item.kind === 'panel' ? 'פאנל' : 'שרת', 'map-reading');
    if (item.kind === 'server') info.append(node('bdi', watts(item.watts)));
    else if (item.ports != null) info.append(node('span', item.ports + ' פנויים'));
    line.append(unitLabel, body, info);
    return line;
}

function drawRack(rack) {
    const card = node('article', null, 'map-card');
    const header = node('header');
    const place = node('div');
    place.append(node('small', locationName(rack)), node('h2', label(rack)));
    const power = node('div', null, 'map-power');
    power.append(node('bdi', watts(rack.watts)),
        node('small', 'מדידה ב־' + rack.measured + ' מתוך ' + rack.servers + ' שרתים'));
    header.append(place, power);
    const impact = node('div', null, 'map-impact');
    impact.append(node('span', rack.servers + ' שרתים'), node('span', rack.panels + ' פאנלים'));
    if (rack.attention) impact.append(node('span', rack.attention + ' לבדיקה', 'map-flag'));
    card.append(header, impact);
    if (rack.conflicts.length) {
        card.append(node('p', 'מיקום חופף ביחידות ' + rack.conflicts.map(n => 'U' + n).join(', '), 'map-collision'));
    }
    const items = node('ol', null, 'map-items');
    let previous;
    for (const item of rack.items) {
        const top = item.unit + (item.height || 1) - 1;
        if (item.unit && previous > top + 1) {
            items.append(node('li', (previous - top - 1) + ' יחידות ללא דיווח', 'map-gap'));
        }
        items.append(assetRow(item));
        previous = item.unit;
    }
    card.append(items);
    return card;
}

function matches(rack) {
    if (room.value && rack.room !== room.value) return false;
    if (filter.value === 'attention' && !rack.attention) return false;
    if (filter.value === 'conflicts' && !rack.conflicts.length) return false;
    if (filter.value === 'power' && rack.servers === rack.measured) return false;
    if (filter.value === 'panels' && !rack.panels) return false;
    return rack.text.includes(query.value.trim().toLowerCase());
}

function showSelection() {
    const other = racks.find(rack => rack.key === compare.value);
    elevations.replaceChildren();
    if (selected) elevations.append(drawRack(selected));
    if (other && selected && selected !== other) elevations.append(drawRack(other));
    for (const button of list.children) {
        button.setAttribute('aria-pressed', String(button.dataset.key === selected?.key));
    }
}

function selectRack(rack) {
    selected = rack;
    const last = compare.value;
    compare.replaceChildren(new Option('ללא השוואה', ''));
    for (const option of racks) {
        if (option !== selected) compare.add(new Option(rackName(option), option.key));
    }
    compare.disabled = !selected || compare.length <= 1;
    compare.value = selected && selected.key !== last ? last : '';
    if (compare.selectedIndex < 0) compare.selectedIndex = 0;
    showSelection();
}

function render() {
    const visible = racks.filter(matches);
    list.replaceChildren();
    status.textContent = !racks.length ? 'אין כרגע שרתים או פאנלים במלאי' :
        visible.length ? 'מציג ' + visible.length + ' מתוך ' + racks.length + ' קבוצות מיקום' : 'לא נמצאו מסדים התואמים לסינון';
    for (const rack of visible) {
        const button = node('button');
        button.type = 'button';
        button.dataset.key = rack.key;
        const place = node('span');
        place.append(node('strong', label(rack)), node('small', locationName(rack)));
        button.append(place, node('bdi', watts(rack.watts)));
        if (rack.attention) button.append(node('small', rack.attention + ' לבדיקה', 'map-flag'));
        button.addEventListener('click', () => selectRack(rack));
        list.append(button);
    }
    selectRack(visible.includes(selected) ? selected : visible[0]);
}

function populate(data) {
    racks = data.racks;
    for (const rack of racks) {
        rack.key = JSON.stringify([rack.site, rack.room, rack.row, rack.rack]);
        rack.text = [rackName(rack), ...rack.items.flatMap(item => [item.title, item.detail])].join(' ').toLowerCase();
    }
    racks.sort((a, b) => rackName(a).localeCompare(rackName(b), 'he', {numeric:true}));
    const currentRoom = loaded ? room.value : params.get('room')?.toUpperCase();
    room.replaceChildren(new Option('כל החדרים', ''));
    for (const value of new Set(racks.map(r => r.room).filter(Boolean))) room.add(new Option(value, value));
    if (currentRoom && racks.some(r => r.room === currentRoom)) room.value = currentRoom;
    if (!loaded) {
        const rack = params.get('rack') || '';
        query.value = params.get('serial') || rack;
        selected = racks.find(r => r.rack === rack.toUpperCase() && matches(r));
    } else {
        selected = racks.find(r => r.key === selected?.key);
    }
    loaded = true;
    const date = text => new Date(text).toLocaleString('he-IL', {dateStyle:'short',timeStyle:'short'});
    const sources = [];
    if (data.newest) sources.push('קובץ שרתים אחרון ' + date(data.newest));
    if (data.panel_snapshot) sources.push('ייבוא פאנלים ' + date(data.panel_snapshot.finished_at));
    control('updated').textContent = sources.join(' · ');
    const warnings = [];
    if (data.inventory === 'stale') warnings.push('מוצג עותק קודם של מלאי השרתים');
    if (data.inventory === 'unavailable') warnings.push('מלאי השרתים אינו זמין');
    if (data.panel_snapshot?.coverage === 'partial') warnings.push('ייבוא הפאנלים האחרון היה חלקי');
    warning.hidden = !warnings.length;
    warning.textContent = warnings.join(' · ');
    render();
}

async function refresh() {
    control('refresh').disabled = true;
    try {
        const response = await fetch(root.dataset.source);
        if (!response.ok) throw new Error('Inventory unavailable');
        populate(await response.json());
    } catch {
        warning.hidden = false;
        warning.textContent = loaded ? 'הרענון נכשל. מוצגים נתונים קודמים' : 'טעינת המפה נכשלה. אפשר לנסות לרענן את הנתונים';
        if (!loaded) status.textContent = '';
    } finally {
        control('refresh').disabled = false;
    }
}

control('reset').addEventListener('click', () => {
    room.value = query.value = filter.value = compare.value = '';
    render();
});
query.addEventListener('input', render);
for (const input of [room, filter]) input.addEventListener('change', render);
compare.addEventListener('change', showSelection);
control('refresh').addEventListener('click', refresh);
refresh();
