const assert = require('node:assert/strict');

module.exports = async function checkIssueEditor(page) {
    await page.getByRole('button', { name: 'תקלה חדשה' }).click();
    const form = page.locator('#issue-form');
    await form.locator('[name=server_name]').fill('browser-issue-node');
    await form.locator('[name=serial_number]').fill('LAB-171');
    await form.locator('[name=location]').fill('room 8');
    await form.locator('[name=description]').fill('Test local report');
    await Promise.all([
        page.waitForResponse(response => response.url().endsWith('/issues/create') && response.status() === 201),
        form.locator('[type=submit]').click()
    ]);
    const card = page.locator('#cards-view .issue-card', { hasText: 'browser-issue-node' });
    await card.click();
    const modal = page.locator('#issue-details-modal');
    await modal.locator('.edit-button').click();
    const edit = modal.locator('#edit-issue-form');
    await edit.locator('[name=resolution_notes]').fill('Operational note');
    const [response] = await Promise.all([
        page.waitForResponse(r => r.url().endsWith('/update') && r.request().method() === 'PUT'),
        edit.locator('[type=submit]').click()
    ]);
    assert.equal(response.status(), 200);
    await modal.locator('#view-issue-details').getByText('Operational note', {exact:true}).waitFor({state:'visible'});
    await modal.locator('.server-context h4').filter({hasText:'תקלות פתוחות בשרת · 1'}).waitFor();
    assert.equal(await modal.getByText('פתיחה במלאי').getAttribute('href'), '/dashboard?serial=LAB-171');
    await modal.locator('.modal-close').click();
    const search = page.locator('#issue-search');
    await search.fill('missing-ticket');
    await card.waitFor({state:'hidden'});
    await search.fill('lab-171');
    await card.waitFor({state:'visible'});
    await page.locator('[data-view=table]').click();
    await page.locator('#issues-table tr .priority-select').selectOption('high');
    await page.locator('#issues-table .priority-high').waitFor();
    await page.locator('[data-view=cards]').click();
    await card.locator('.issue-card-priority.high').waitFor();
    await page.goto(new URL('/issues/?serial=LAB-171&create=1', page.url()).href, {waitUntil:'networkidle'});
    assert.equal(await form.locator('[name=serial_number]').inputValue(), 'LAB-171');
    await page.keyboard.press('Escape');
    await form.waitFor({state:'hidden'});
    await card.waitFor({state:'visible'});
    await checkServerHandoff(page);
};

async function checkServerHandoff(page) {
    const home = new URL('/', page.url()).href;
    const serial = 'SRV2023001';
    const form = page.locator('#issue-form');
    await page.setViewportSize({width:390, height:844});
    async function findAsset(count) {
        await page.goto(home, {waitUntil:'networkidle'});
        const search = page.locator('#home-search input');
        await search.fill(serial);
        await search.press('Enter');
        await page.locator('details[data-serial="SRV2023001"] summary').click();
        await page.locator('.server-context h4').filter({hasText:'· ' + count}).waitFor();
    }

    await findAsset(0);
    await page.getByText('דיווח תקלה', {exact:true}).click();
    await page.locator('#new-issue-modal.fade-in').waitFor();
    assert.equal(await form.locator('[name=serial_number]').inputValue(), serial);
    await form.locator('[name=server_name]').fill('Web Server Production');
    await form.locator('[name=location]').fill('Rack-A01');
    await form.locator('[name=description]').fill('Test storage health');
    await form.locator('[type=submit]').click();
    await page.locator('.issue-card').waitFor();

    await findAsset(1);
    await page.locator('.server-context a').filter({hasText:'Test storage health'}).click();
    await page.locator('#issue-details-modal.fade-in').waitFor();
    await page.keyboard.press('Escape');
    await page.locator('[data-view=table]').click();
    const issue = page.locator('#issues-table tr').filter({hasText:serial});
    await issue.locator('.status-select').selectOption('resolved');
    await issue.locator('.status-resolved').waitFor();

    await findAsset(0);
    await page.locator('.firmware-link').click();
    await page.locator('#modal[open]').waitFor();
    assert.equal(new URL(page.url()).searchParams.get('provider'), 'dell');
    assert.equal(new URL(page.url()).searchParams.get('serial'), serial);
    await page.goto(new URL('/issues/', home).href, {waitUntil:'networkidle'});
}
