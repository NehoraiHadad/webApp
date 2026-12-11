const assert = require('node:assert/strict');

async function checkDellInventory(page) {
    const searches = [];
    const url = '**/api/automations/search_server';
    const handler = async route => {
        const body = route.request().postDataJSON();
        if (body.provider !== 'dell') return route.fallback();
        searches.push(body);
        await route.fulfill({json: {
            status: 'success',
            response: 'נמצא שרת Dell',
            data: {
                id: 'rack-01', name: 'lab-host', serial: 'LAB1234', model: 'PowerEdge R760',
                health: 'Warning', state: 'Enabled', power_state: 'On', bios_version: '1.2',
                firmware_status: 'complete',
                firmware: [{name: '<b>iDRAC</b>', version: '7.0', scope: 'installed'}],
            },
        }});
    };
    await page.route(url, handler);
    try {
        await page.getByRole('button', {name: /שרתי Dell/}).click();
        const modal = page.getByRole('dialog');
        await modal.getByLabel('חיפוש לפי').selectOption('serial_number');
        await modal.getByLabel('ערך לחיפוש').fill('LAB1234');
        await modal.getByRole('button', {name: 'חיפוש', exact: true}).click();
        await modal.getByText('PowerEdge R760', {exact: true}).waitFor();
        assert.match(await modal.locator('ul').innerText(), /<b>iDRAC<\/b> · 7\.0/);
        assert.equal(await modal.locator('ul b').count(), 0);
        assert.equal(await modal.getByRole('button', {name: 'בדיקת תכנית'}).count(), 0);
        assert.deepEqual(searches, [{provider: 'dell', search_type: 'serial_number', search_term: 'LAB1234'}]);
        await modal.getByLabel('ערך לחיפוש').fill('OTHER');
        await modal.getByText('PowerEdge R760', {exact: true}).waitFor({state: 'hidden'});
        await page.keyboard.press('Escape');
        await modal.waitFor({state: 'hidden'});
    } finally {
        await page.unroute(url, handler);
    }
}

module.exports = async function checkFirmwarePreview(page) {
    const starts = [];
    const watch = request => {
        if (request.url().endsWith('/start-automation')) starts.push(request);
    };
    page.on('request', watch);
    try {
        await page.locator('button.card').first().click();
        await page.locator('#firmware_version').selectOption('4.2.2');
        await page.locator('#search_type').selectOption('serial_number');
        await page.locator('#search_term').fill('SN123');
        await page.locator('#search_button').click();
        await page.locator('#server_data.visible').waitFor();
        await page.locator('#fw-update-button').click();
        await page.getByText('נדרשת בדיקת תכנית', {exact: true}).waitFor();
        assert.equal(await page.locator('[data-action=start]').count(), 0);
        await page.locator('[data-action=events]').click();
        await page.locator('#modal-form ol li').first().waitFor();
        assert.match(await page.locator('#modal-form ol').innerText(), /preview/);
        assert.equal(starts.length, 0);
        await page.keyboard.press('Escape');
        await page.locator('#modal').waitFor({state: 'hidden'});
        await checkDellInventory(page);
        assert.equal(starts.length, 0);
    } finally {
        page.off('request', watch);
    }
};
