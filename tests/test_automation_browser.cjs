const assert = require('node:assert/strict');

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
    } finally {
        page.off('request', watch);
    }
};
