const assert = require('node:assert/strict');

module.exports = async function checkTopology(page) {
    const server = {
        kind: 'server', title: 'Sample <b>host</b>', detail: 'ABC',
        flags: [], unit: 1, watts: 0, url: '/assets/ABC'
    };
    const sample = {
        rack: 'A', site: 'One', room: 'X', row: '', servers: 1, panels: 0,
        measured: 1, watts: 0, attention: 0, items: [server], conflicts: []
    };
    const comparison = {
        ...sample, rack: 'B', room: 'Y', watts: null, measured: 0, attention: 1,
        items: [{...server, title:'Second', detail:'DEF', watts:null, flags:['לבדיקה']}]
    };
    await page.route('**/topology/data', route => route.fulfill({
        json: {racks:[sample, comparison], inventory:'stale'}
    }));
    await page.reload({waitUntil:'networkidle'});
    await page.locator('#map-warning').waitFor();
    assert.equal(await page.locator('#map-list button').count(), 2);
    assert.equal(await page.locator('.map-item a').innerText(), server.title);
    assert.equal(await page.locator('.map-power bdi').innerText(), '0 W');
    await page.locator('#map-compare').selectOption({index:1});
    assert.equal(await page.locator('.map-card').count(), 2);
    await page.locator('#map-filter').selectOption('power');
    assert.equal(await page.locator('.map-card h2').innerText(), 'B');
    await page.locator('#map-query').fill('ABC');
    assert.equal(await page.locator('.map-card').count(), 0);
    await page.locator('#map-reset').click();
    await page.locator('#map-room').selectOption('Y');
    assert.equal(await page.locator('.map-card h2').innerText(), 'B');
    await page.setViewportSize({width:360,height:740});
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 360);
    await page.setViewportSize({width:1280,height:720});
};
