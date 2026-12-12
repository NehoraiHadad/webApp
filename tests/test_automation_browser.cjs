const assert = require('node:assert/strict');

async function checkDellInventory(page) {
    const searches = [];
    const url = '**/api/automations/search_server';
    const handler = async route => {
        const body = route.request().postDataJSON();
        if (body.provider !== 'dell') return route.fallback();
        searches.push(body);
        await route.fulfill({json: {
            status: 'success',
            response: 'נמצא שרת Dell',
            data: {
                id: 'rack-01', name: 'lab-host', serial: 'LAB1234', model: 'PowerEdge R760',
                health: 'Warning', state: 'Enabled', power_state: 'On', bios_version: '1.2',
                firmware_status: 'complete',
                firmware: [{name: '<b>iDRAC</b>', version: '7.0', scope: 'installed'}],
            },
        }});
    };
    await page.route(url, handler);
    try {
        await page.getByRole('button', {name: /שרתי Dell/}).click();
        const modal = page.getByRole('dialog');
        await modal.getByLabel('חיפוש לפי').selectOption('serial_number');
        await modal.getByLabel('ערך לחיפוש').fill('LAB1234');
        await modal.getByRole('button', {name: 'חיפוש', exact: true}).click();
        await modal.getByText('PowerEdge R760', {exact: true}).waitFor();
        assert.match(await modal.locator('#server_data > ul').innerText(), /<b>iDRAC<\/b> · 7\.0/);
        assert.equal(await modal.locator('#server_data > ul b').count(), 0);
        await modal.getByText('אין חבילות קושחה מוגדרות שמתאימות לשרת.').waitFor();
        assert.equal(await modal.getByRole('button', {name: 'בדיקת תכנית'}).count(), 0);
        assert.deepEqual(searches, [{provider: 'dell', search_type: 'serial_number', search_term: 'LAB1234'}]);
        await modal.getByLabel('ערך לחיפוש').fill('OTHER');
        await modal.getByText('PowerEdge R760', {exact: true}).waitFor({state: 'hidden'});
        await page.keyboard.press('Escape');
        await modal.waitFor({state: 'hidden'});
    } finally {
        await page.unroute(url, handler);
    }
}

module.exports = async function checkFirmwarePreview(page) {
    const starts = [];
    const watch = request => {
        if (request.url().endsWith('/start-automation')) starts.push(request);
    };
    page.on('request', watch);
    try {
        await page.locator('button.card').first().click();
        await page.locator('#firmware_version').selectOption('4.2.2');
        await page.locator('#search_type').selectOption('serial_number');
        await page.locator('#search_term').fill('SN123');
        await page.locator('#search_button').click();
        await page.locator('#server_data.visible').waitFor();
        await page.locator('#fw-update-button').click();
        await page.getByText('נדרשת בדיקת תכנית', {exact: true}).waitFor();
        assert.equal(await page.locator('[data-action=start]').count(), 0);
        await page.locator('[data-action=events]').click();
        await page.locator('#modal-form ol li').first().waitFor();
        assert.match(await page.locator('#modal-form ol').innerText(), /preview/);
        assert.equal(starts.length, 0);
        await page.keyboard.press('Escape');
        await page.locator('#modal').waitFor({state: 'hidden'});
        await checkDellInventory(page);
        assert.equal(starts.length, 0);
        await checkDellUpgrade(page, starts);
    } finally {
        page.off('request', watch);
    }
};

async function checkDellUpgrade(page, starts) {
    const preview = {
        instance_id: 'test-dell', server_name: 'rack-01', serial_number: 'LAB1234',
        automation_type: 'dell_upgrade', provider: 'dell', data: 'bios-r760',
        created_at: '2026-01-02 12:00:00', status: 'draft', allowed_actions: ['start'],
        plan_fingerprint: 'reviewed', write_enabled: true,
        plan: {component: 'BIOS', source_version: '1.2', target_version: '2.0',
            model: 'PowerEdge R760', steps: [{package: 'bios-r760', version: '2.0'}]},
    };
    const completed = {
        ...preview, status: 'completed', allowed_actions: ['events'],
        dcim_sync: {status: 'failed', attempts: 1, message: 'שגיאה בסנכרון', can_retry: true},
    };
    let retries = 0;
    let prepared;
    let job;
    const api = '**/api/automations/**';
    const fixture = async route => {
        const request = route.request();
        const path = new URL(request.url()).pathname.split('/api/automations/')[1];
        switch (path) {
            case 'list':
                return route.fulfill({json: job ? {'test-dell': job} : {}});
            case 'pull-fw-list-package':
                return route.fulfill({json: {data: [
                    {name: 'bios-r760', component: 'BIOS', model: 'PowerEdge R760', source_version: '1.2', version: '2.0'},
                    {name: 'other', model: 'PowerEdge R660'},
                ]}});
            case 'search_server':
                return route.fulfill({json: {status:'success', data: {
                    model: 'PowerEdge R760', id: 'rack-01', serial: 'LAB1234', firmware: [],
                }}});
            case 'prepare-automation':
                prepared = request.postDataJSON();
                return route.fulfill({json: {data: {instance_id: preview.instance_id}}});
            case 'test-dell/preview':
                job = preview;
                return route.fulfill({json: job});
            case 'start-automation':
                job = completed;
                return route.fulfill({json: {status:'success'}});
            case 'test-dell/dcim/retry':
                retries++;
                job = {...completed, dcim_sync: {status:'synced', can_retry:false, attempts:2}};
                return route.fulfill({status:202, json: {status:'pending', can_retry:false, attempts:1}});
            default:
                return route.fallback();
        }
    };
    await page.route(api, fixture);
    try {
        await page.setViewportSize({width: 375, height: 740});
        await page.goto(new URL('?provider=dell&serial=LAB1234', page.url()).href, {waitUntil: 'networkidle'});
        const modal = page.getByRole('dialog');
        assert.equal(await modal.getByLabel('ערך לחיפוש').inputValue(), 'LAB1234');
        assert.equal(prepared, undefined);
        await modal.getByRole('button', {name: 'חיפוש', exact: true}).click();
        await modal.locator('#firmware_version').selectOption('bios-r760');
        const context = modal.getByRole('region', {name: 'פעילות בשרת'});
        await context.getByText(/תקלות פתוחות בשרת/).waitFor();
        assert.equal(await context.getByRole('link', {name:'כל התקלות בשרת'}).getAttribute('href'),
            '/issues/?serial=LAB1234');
        assert.equal(await context.getByRole('link', {name:'דיווח תקלה'}).getAttribute('href'),
            '/issues/?serial=LAB1234&create=1');
        assert.equal(await modal.locator('option[value=other]').count(), 0);
        assert.equal(await modal.evaluate(el => el.scrollWidth > el.clientWidth), false);
        await modal.locator('#fw-update-button').click();
        await modal.getByText(/לבצע אותו ידנית/).waitFor();
        assert.deepEqual(prepared, {
            automation_type: 'server_upgrade',
            params: {provider:'dell', serial_number:'LAB1234', server_name:'rack-01', firmware_version:'bios-r760'},
        });
        assert.equal(starts.length, 0);
        await modal.locator('[data-action=start]').click();
        await page.locator('#job-filter').selectOption('attention');
        const row = page.locator('[data-job="test-dell"]');
        await row.getByText('העדכון נכשל').waitFor();
        assert.equal(await row.getByText('הושלם', {exact:true}).count(), 1);
        assert.deepEqual(starts[0].postDataJSON(), {
            automation_type:'dell_upgrade', instance_id:'test-dell', fingerprint:'reviewed',
        });
        await row.click();
        await modal.locator('[data-action=retry-dcim]').click();
        await modal.getByText('הרשומה עודכנה', {exact:true}).waitFor();
        assert.equal(await modal.locator('[data-action=retry-dcim]').count(), 0);
        assert.equal(retries, 1);
        assert.equal(starts.length, 1);
        await page.keyboard.press('Escape');
        await row.waitFor({state:'hidden'});
        await page.locator('#job-filter').selectOption('completed');
        await row.getByText('הרשומה עודכנה').waitFor();
        assert.equal(await page.evaluate(() => document.body.scrollWidth > innerWidth), false);
    } finally {
        await page.unroute(api, fixture);
    }
}
