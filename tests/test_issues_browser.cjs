const assert = require('node:assert/strict');

module.exports = async function checkIssueEditor(page) {
    await page.getByRole('button', { name: 'תקלה חדשה' }).click();
    const form = page.locator('#issue-form');
    await form.locator('[name=server_name]').fill('browser-issue-node');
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
    await modal.locator('.modal-close').click();
};
