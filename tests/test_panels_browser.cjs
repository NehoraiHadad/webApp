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
    await page.unroute('**/panels/get_panels');
};
