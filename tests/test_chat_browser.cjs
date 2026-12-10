const assert = require('node:assert/strict');

module.exports = async function testChatRecovery(page) {
    const attempts = [];
    const path = '**/chat/message';
    const message = 'בדיקת טיוטה';
    const result = 'הטיוטה נשמרה';
    await page.route(path, async route => {
        const request = route.request();
        attempts.push({body: request.postDataJSON(), key: request.headers()['idempotency-key']});
        if (attempts.length === 1) return route.abort();
        await route.fulfill({
            json: {type: 'action', response: result, result: {status: 'success'}}
        });
    });
    try {
        await page.locator('.chat-input').fill(message);
        await page.locator('.send-button').click();
        await page.getByRole('button', {name:'בדיקת ההודעה'}).waitFor();
        await page.reload();
        await page.getByRole('button', {name:'פתיחת צ׳אט'}).click();
        await page.getByRole('button', {name:'בדיקת ההודעה'}).click();
        await page.getByText(result, {exact:true}).waitFor();
        assert.equal(attempts.length, 2);
        assert.ok(attempts[0].key);
        assert.deepEqual(attempts[0], attempts[1]);
        assert.equal(await page.getByText(message, {exact:true}).count(), 1);
        await page.locator('.chat-input').fill('הודעה חדשה');
        await page.locator('.send-button').click();
        await page.waitForFunction(() => !document.querySelector('.send-button').disabled);
        assert.equal(attempts.length, 3);
        assert.notEqual(attempts[2].key, attempts[0].key);
        assert.equal(attempts[2].body.chat_history.some(turn => turn.content === result), false);
    } finally {
        await page.unroute(path);
    }
};
