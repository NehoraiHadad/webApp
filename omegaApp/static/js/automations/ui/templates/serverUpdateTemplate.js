export function getServerUpdateFormHTML(dell) {
    return `
        <div class="server-search">
            <label>חיפוש לפי
                <select id="search_type">
                    <option value="name">${dell ? 'כינוי iDRAC' : 'שם השרת'}</option>
                    <option value="serial_number">${dell ? 'Service Tag' : 'מספר סידורי'}</option>
                    ${dell ? '' : '<option value="location">מיקום</option>'}
                </select>
            </label>
            <label>ערך לחיפוש
                <input id="search_term" required dir="ltr" maxlength="${dell ? 64 : 256}">
            </label>
            <button type="submit" class="primary" id="search_button">חיפוש</button>
        </div>
        <p role="status" id="search-status"></p>
        <div id="matching-servers"></div>
        <div id="server_data" hidden>
            <h3>פרטי השרת</h3>
            <dl></dl>
            ${dell ? '<h3>מלאי קושחה</h3><p data-firmware-note></p><ul></ul>' : ''}
            <div data-context></div>
        </div>
        <div class="firmware-choice">
            <label>חבילת קושחה
                <select id="firmware_version" disabled dir="ltr"></select>
            </label>
            <button type="button" class="primary" id="fw-update-button" disabled>בדיקת תכנית</button>
        </div>
        <p role="status" id="package-note"></p>
        <p role="alert"></p>
    `;
}
