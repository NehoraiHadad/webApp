const assert = require('node:assert/strict');
const fs = require('node:fs/promises');

module.exports = async function panelTable(page) {
    const sample = {
        dcim_id: 'full_asset_key_01', room: '<room>', rack: 'R1', name: '=demo,"שלום"',
        u: 0, size: 1, interface: 'RJ', destination: 'C', status: 'True', port_counts: { C: 2 }
    };
    await page.route('**/panels/get_panels', route => route.fulfill({
        json: { panelsData: [sample], filterData: ['R1'] }
    }));
    await page.reload({ waitUntil: 'networkidle' });
    const row = page.locator('#panels-table tr').first();
    assert.equal(await row.locator('td').nth(2).textContent(), '<room>');
    assert.equal(await row.locator('td').nth(3).textContent(), sample.name);
    assert.equal(await row.locator('td').nth(5).textContent(), '0');
    assert.equal(await row.locator('td').nth(10).textContent(), 'C: 2');
    assert.equal(await row.locator('button').getAttribute('data-row-id'), sample.dcim_id);
    const downloadEvent = page.waitForEvent('download');
    await page.getByRole('button', { name: 'הורד CSV' }).click();
    const download = await downloadEvent;
    const csv = await fs.readFile(await download.path(), 'utf8');
    assert.ok(csv.startsWith('\uFEFF'));
    assert.ok(csv.includes(`"'=demo,""שלום"""`));
    await page.locator('#panel-state').selectOption('inactive');
    await page.getByText('לא נמצאו פאנלים להצגה').waitFor();
    assert.equal(await page.locator('#panels-table tr').count(), 0);
    await page.locator('#panel-state').selectOption('low');
    await row.waitFor();
    await Promise.all([
        page.waitForResponse(response => response.url().endsWith('/panels/get_panels')),
        page.locator('#reset-panels').click(),
    ]);
    assert.equal(await page.locator('#panel-state').inputValue(), '');
    const size = page.viewportSize();
    await page.setViewportSize({width: 390, height: 820});
    await page.waitForFunction(() => document.body.scrollWidth <= innerWidth, null, {timeout: 2000});
    await page.setViewportSize(size);
    await page.unroute('**/panels/get_panels');
};
