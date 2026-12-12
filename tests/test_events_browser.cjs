const assert = require('node:assert/strict');

module.exports = async function testEvents(page) {
    const result = await page.request.post(new URL('/issues/create', page.url()).href, {
        data: {server_name:'event-lab', location:'Lab', description:'Smoke test', priority:'high'}
    });
    assert.equal(result.status(), 201);
    await page.locator('#refresh-events').click();
    const item = page.locator('#activity-list li').filter({hasText:'event-lab'}).first();
    await item.locator('button').click();
    await page.locator('#activity-list li:not([data-unread])').filter({hasText:'event-lab'}).first().waitFor();
    await page.locator('#event-settings [value=urgent]').uncheck();
    await page.locator('#event-settings button').click();
    await page.getByText('ההגדרות נשמרו', {exact:true}).waitFor();
    await page.reload({waitUntil: 'networkidle'});
    assert.equal(await page.locator('#event-settings [value=urgent]').isChecked(), false);
    await page.setViewportSize({width: 360, height: 740});
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 360);
};
