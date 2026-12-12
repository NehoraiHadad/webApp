const assert = require('node:assert/strict');

module.exports = async function checkAssetLifecycle(page, origin) {
    const serial = 'SRV2023001';
    await page.getByRole('link', {name: serial, exact: true}).click();
    const detail = page.locator('.asset-page');
    const form = detail.locator('#asset-edit');
    await detail.getByText('עריכת מחזור חיים').click();
    await form.getByLabel('מצב השרת').selectOption('active');
    await form.getByLabel('כניסה לשירות').fill('2023-05-02');
    await form.getByLabel('תום אחריות').fill('2024-05-02');
    await form.getByLabel('סוף חיי מוצר').fill('2032-05-02');
    await form.getByLabel('הערה לשינוי').fill('קליטת שרת לבדיקה');
    await form.getByRole('button', {name:'שמירת שינויים'}).click();
    await detail.getByText('קליטת שרת לבדיקה', {exact:true}).waitFor();
    assert.equal(await form.getAttribute('data-revision'), '1');
    assert.equal(await detail.locator('.expired').count(), 1);
    const issues = detail.getByRole('link', {name:'תקלות בשרת'});
    assert.equal(new URL(await issues.getAttribute('href'), origin).searchParams.get('serial'), serial);

    const api = '**/api/providers/*';
    const providerResponse = route => route.fulfill({json: {providers: [
        {provider:'zabbix', status:'ok', data:{monitored:true, alerts:0}},
        {provider:'vmware', status:'unavailable'},
    ]}});
    await page.route(api, providerResponse);
    const viewport = page.viewportSize();
    try {
        await page.setViewportSize({width:375, height:740});
        await detail.locator('#asset-inspect').click();
        await detail.getByText('המערכת אינה זמינה').waitFor();
        const readings = await detail.locator('#asset-telemetry dd').allTextContents();
        assert.ok(readings.includes('0'));
        assert.equal(await page.evaluate(() => document.body.scrollWidth > innerWidth), false);
    } finally {
        await page.unroute(api, providerResponse);
        await page.setViewportSize(viewport);
    }
};
