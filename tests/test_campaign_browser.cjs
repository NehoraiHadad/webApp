const assert = require('node:assert/strict');

function localTime(offset) {
    const stamp = new Date(Date.now() + offset);
    return new Date(stamp.getTime() - stamp.getTimezoneOffset() * 60000).toISOString().slice(0,16);
}

async function prepare(page, origin, serials, name) {
    for (const serial of serials) {
        const result = await page.request.post(origin + '/api/automations/prepare-automation', {
            data: {automation_type:'server_upgrade', params:{
                server_name:serial, serial_number:serial, firmware_version:'example'
            }}
        });
        assert.ok(result.ok());
    }
    await page.reload({waitUntil:'networkidle'});
    const form = page.locator('#new-campaign');
    await form.getByLabel('ניסיון על ' + serials[0]).check();
    assert.ok(await form.getByLabel('הכללת ' + serials[0]).isChecked());
    for (const serial of serials.slice(1)) {
        await form.getByLabel('הכללת ' + serial).check();
    }
    await form.getByLabel('שם הקמפיין').fill(name);
    await form.getByLabel('מפתח שינוי').fill('CHG-1');
    await form.locator('[name=localStart]').fill(localTime(-60000));
    await form.locator('[name=localEnd]').fill(localTime(3600000));
    return form;
}

async function save(page, form, name) {
    await form.getByText('שמירת קמפיין').click();
    const group = page.locator('section[id^=campaign-]').filter({hasText:name});
    await group.waitFor();
    return group;
}

async function cancel(group) {
    await group.getByRole('button', {name:'ביטול המשימות שטרם החלו'}).click();
    await group.getByText('הקמפיין בוטל').waitFor();
}

module.exports = async function checkCampaign(page, origin) {
    const serial = await prepare(page, origin, ['LAB-A','LAB-B'], 'Test campaign');
    assert.equal(await serial.locator('[name=mode]:checked').inputValue(), 'serial');
    assert.equal(await serial.locator('[name=reason]').isVisible(), false);
    const first = await save(page, serial, 'Test campaign');
    assert.match(await first.locator('summary').first().textContent(), /LAB-A/);
    await cancel(first);

    const viewport = page.viewportSize();
    try {
        await page.setViewportSize({width:375, height:740});
        const form = await prepare(page, origin, ['LAB-C','LAB-D','LAB-E'], 'Parallel campaign');
        await form.locator('[name=mode][value=parallel]').check();
        await form.locator('[name=parallel_limit]').fill('6');
        await form.locator('[name=cooldown]').fill('10');
        assert.ok(await form.locator('.approval-warning').isVisible());
        assert.match(await form.locator('output').textContent(), /עד 2 במקביל/);
        const reason = form.locator('[name=reason]');
        await reason.fill('abc');
        assert.equal(await reason.evaluate(field => field.validity.valid), false);
        await reason.fill('קבוצות שרתים נפרדות');
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
        const group = await save(page, form, 'Parallel campaign');
        assert.equal(await group.locator('.plan').count(), 3);
        await group.getByText('קבוצות שרתים נפרדות').waitFor();
        await group.getByText('מגבלת ביצוע מקבילי 6').waitFor();
        await group.getByText('10 דקות המתנה בין קבוצות').waitFor();
        await group.locator('.plan > summary').first().click();
        await group.getByText('תחומי התשתית חסרים. השרת ישודרג בנפרד.').first().waitFor();
        await cancel(group);
    } finally {
        await page.setViewportSize(viewport);
    }
};
