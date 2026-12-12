const assert = require('node:assert/strict');

module.exports = async function checkCampaign(page, origin) {
    const serials = ['LAB-A','LAB-B'];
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
    await form.getByLabel('ניסיון על LAB-A').check();
    await form.getByLabel('הכללת LAB-B').check();
    await form.getByLabel('שם הקמפיין').fill('Test campaign');
    await form.getByLabel('מפתח שינוי').fill('CHG-1');
    const localTime = offset => {
        const stamp = new Date(Date.now() + offset);
        return new Date(stamp.getTime() - stamp.getTimezoneOffset() * 60000).toISOString().slice(0,16);
    };
    await form.locator('[name=localStart]').fill(localTime(-60000));
    await form.locator('[name=localEnd]').fill(localTime(3600000));
    await form.getByText('שמירת קמפיין').click();
    const section = page.locator('section[id^=campaign-]').filter({hasText:'Test campaign'});
    await section.waitFor();
    assert.match(await section.locator('summary').first().textContent(), /LAB-A/);
    await section.getByRole('button', {name:'ביטול המשימות שטרם החלו'}).click();
    await section.getByText('הקמפיין בוטל').waitFor();
};
