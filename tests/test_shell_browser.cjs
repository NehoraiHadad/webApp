const assert = require('node:assert/strict');

module.exports = async function testShell(page) {
    const home = page.url();
    await page.locator('#theme-toggle').click();
    await page.reload({waitUntil:'networkidle'});
    assert.equal(await page.locator('#theme-toggle').getAttribute('aria-pressed'), 'true');
    await page.keyboard.press('Control+k');
    await page.locator('#searchForm input').fill('unmatched-lookup-query');
    await page.getByText('לא נמצאו נכסים או תקלות מתאימים').waitFor();
    await page.keyboard.press('Escape');

    await page.locator('#menu-toggle').click();
    await page.locator('#main-nav a[href$="/handoff/"]').click();
    await page.locator('#handoff-note').fill('הערה לבדיקת המשמרת');
    await page.locator('#note-form button').click();
    await page.getByText('הערה לבדיקת המשמרת', {exact:true}).waitFor();
    const download = page.waitForEvent('download');
    await page.locator('a[href*="export.csv"]').click();
    assert.match((await download).suggestedFilename(), /^handoff-\d{4}-\d{2}-\d{2}\.csv$/);
    await page.setViewportSize({width:360, height:740});
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 360);
    await page.locator('#theme-toggle').click();
    await page.setViewportSize({width:1280, height:720});
    await page.goto(home, {waitUntil:'networkidle'});
};
