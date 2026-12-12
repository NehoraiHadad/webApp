const assert = require('node:assert/strict');
const path = require('node:path');
const { readFile } = require('node:fs/promises');
const staticRoot = path.resolve(__dirname, '../omegaApp/static');
const { chromium } = require(require.resolve('playwright', { paths: [path.dirname(staticRoot)] }));

async function run() {
    const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_BIN });
    try {
        const page = await browser.newPage();
        const first = 'rack"A';
        const second = 'rack-B';
        let updateBody;
        const analyses = [];
        let polls = 0;
        const pages = [];
        await page.route('http://dashboard.test/**', async route => {
            const pathname = new URL(route.request().url()).pathname;
            if (pathname === '/') {
                return route.fulfill({contentType:'text/html', body:'<main></main>'});
            }
            if (pathname === '/inventory') {
                return route.fulfill({contentType:'text/html', body:'<main id="dashboard"></main><script src="/vendor/chart.umd.js"></script>'});
            }
            if (pathname === '/api/server-context') {
                return route.fulfill({json:{open_issue_count:1, issues:[{id:3,description:'Power warning'}], upgrades:[]}});
            }
            if (pathname === '/api/servers/192.0.2.1') {
                return route.fulfill({json:{data:{hostname:'East', serial:'TAG1', vendor:'Dell'}}});
            }
            if (pathname === '/api/servers' && route.request().headers().referer?.includes('/inventory')) {
                const data = [
                    {mgmt_ip:'192.0.2.1', hostname:'East', serial:'TAG1', vendor:'Dell', power:{avg:40}},
                    {mgmt_ip:'192.0.2.2', hostname:'West', serial:'TAG11', vendor:'Cisco', power:{avg:130}}
                ];
                return route.fulfill({json:{snapshot:{version:'v2'}, total:data.length, data}});
            }
            if (pathname === '/api/servers') {
                const params = new URL(route.request().url()).searchParams;
                pages.push(Object.fromEntries(params));
                const offset = Number(params.get('offset'));
                return route.fulfill({json:{snapshot:{version:'v1'}, total:2, data:[{mgmt_ip:offset ? second : first}]}});
            }
            if (pathname === '/api/servers/dcim/analyze') {
                const input = route.request().postDataJSON();
                if (input.deferred) return route.fulfill({status:202,json:{status:'queued',batch_id:'demo'}});
                const ids = input.mgmt_ips;
                analyses.push(ids);
                return route.fulfill({json:{results:Object.fromEntries(ids.map(id => [id,{status:'found_match', differences:[]}]))}});
            }
            if (pathname === '/api/servers/dcim/batches/demo') {
                const done = ++polls > 1;
                const status = done ? 'found_match' : 'queued';
                return route.fulfill({json:{batch_id:'demo', complete:done, counts:{[status]:1}, results:{test:{status}}}});
            }
            if (pathname === '/power') {
                const estimate = {labels:['hour','day','30 days','365 days'], basicCosts:[.01,.30,9,109.5],
                    totalCosts:[.03,.60,18,219], powerValue:12.5};
                return route.fulfill({contentType:'text/html',body:`<canvas id="powerChart_fixture_1" data-estimate='${JSON.stringify(estimate)}'></canvas>
                    <script src="/vendor/chart.umd.js"></script><script type="module" src="/js/features/power-consumer/charts-manager.js"></script>`});
            }
            if (pathname === '/vendor/chart.umd.js') {
                return route.fulfill({contentType:'text/javascript',body:await readFile(path.join(staticRoot,pathname))});
            }
            if (pathname === '/api/servers/dcim/update') {
                updateBody = route.request().postDataJSON();
                return route.fulfill({status:502, json:{status:'error', results:{
                    [first]: {status:'success', updated_fields:['hostname']},
                    [second]: {status:'error', error:'fixture error'}
                }}});
            }
            if (pathname.startsWith('/js/')) {
                return route.fulfill({contentType:'text/javascript', body:await readFile(path.join(staticRoot, pathname))});
            }
            return route.fulfill({status:404});
        });
        await page.goto('http://dashboard.test/');
        await page.evaluate(async ([first,second]) => {
            document.documentElement.dataset.capabilities = JSON.stringify(['dcim.asset_write', 'dcim.search']);
            const { default: TableView } = await import('/js/features/dashboard/components/TableView.js');
            const { default: ServerDashboard } = await import('/js/features/dashboard/ServerDashboard.js');
            const dashboard = Object.create(ServerDashboard.prototype);
            dashboard.servers = [first,second].map(mgmt_ip => ({
                mgmt_ip, hostname:'Lab <east>', power:{avg:0}, dcim_status:'found_with_differences',
                dcim_differences:[{field:'hostname',server_value:'Lab <east>',dcim_value:'old'}]
            }));
            const table = new TableView(document.querySelector('main'));
            dashboard.tableView = table;
            dashboard.switchView = () => table.show(dashboard.servers);
            dashboard.setupDCIMHandlers();
            dashboard.switchView();
            window.fixture = dashboard;
        }, [first,second]);
        assert.equal(await page.locator('tbody tr').first().locator('td').nth(1).textContent(), 'Lab <east>');
        assert.equal(await page.locator('.power-value').first().textContent(),'0W');
        await page.locator('.btn-show-differences').first().click();
        assert.equal(await page.locator('.differences-row').first().evaluate(r => r.classList.contains('hidden')),false);
        await page.locator('#selectAllServers').check();
        await page.evaluate(() => window.fixture.tableView.show([window.fixture.servers[0]]));
        assert.equal(await page.locator('.selected-count').textContent(),'1 נבחרו');
        await page.evaluate(() => window.fixture.switchView());
        await page.locator('#selectAllServers').check();
        await page.locator('.btn-update').click();
        await page.locator('.notification.warning').waitFor();
        assert.deepEqual(updateBody.updates,{[first]:['hostname'],[second]:['hostname']});
        assert.deepEqual(await page.evaluate(() => window.fixture.servers.map(s => s.dcim_status)),
            ['found_match','found_with_differences']);
        assert.deepEqual(await page.evaluate(() => [...window.fixture.tableView.selectedServers]),[second]);
        await page.locator('.btn-refresh-dcim').click();
        await page.waitForFunction(() => window.fixture.servers[1].dcim_status === 'found_match');
        assert.deepEqual(analyses[0], [second]);
        const metrics = await page.evaluate(async () => {
            const {default: service} = await import('/js/features/dashboard/ServerDashboardService.js');
            const {summarize} = await import('/js/features/dashboard/utils/Measurements.js');
            const {getPowerDistribution} = await import('/js/features/dashboard/utils/DataAnalytics.js');
            const rows = [{power:{avg:null}}, {power:{avg:100}}, {power:{avg:0}}];
            const ids = Array.from({length:26}, (_,i) => 'server-' + i);
            await service.bulkUpdateDCIM({analyze_all:true}, ids);
            return {summary:summarize(rows.map(s => s.power.avg)), bins:getPowerDistribution(rows).data,
                ids:(await service.getAllServers()).rows.map(s => s.mgmt_ip)};
        });
        assert.equal(metrics.summary.average,50);
        assert.deepEqual(metrics.bins,[2,0,0,0]);
        assert.deepEqual(metrics.ids,[first,second]);
        assert.deepEqual(analyses.map(ids => ids.length),[1,25,1]);
        assert.deepEqual(pages.map(p => [p.view,p.offset,p.version]),[['summary','0',undefined],['summary','1','v1']]);
        const deferred = await page.evaluate(async () => {
            const {default: service} = await import('/js/features/dashboard/ServerDashboardService.js');
            service.deferred = true;
            const progress = [];
            const result = await service.bulkUpdateDCIM({mgmt_ips:['test']}, [], receipt => progress.push(receipt.complete));
            return {status:result.results.test.status, progress};
        });
        assert.deepEqual(deferred,{status:'found_match',progress:[false,true]});
        await page.goto('http://dashboard.test/inventory?serial=tag1');
        await page.evaluate(async () => {
            document.documentElement.dataset.capabilities = JSON.stringify(['automation.read', 'dcim.search']);
            const {default: Dashboard} = await import('/js/features/dashboard/ServerDashboard.js');
            new Dashboard('dashboard');
        });
        const card = page.locator('.server-card');
        await card.waitFor();
        assert.equal(await card.count(), 1);
        assert.equal(await page.locator('#totalPower').textContent(), '40W');
        assert.equal(await card.locator('a').getAttribute('href'), '/automations/?provider=dell&serial=TAG1');
        await card.locator('button').click();
        await page.locator('.server-context a[href="/issues/?issue=3"]').waitFor();
        await page.keyboard.press('Escape');
        await page.locator('#server-details-modal').waitFor({state:'hidden'});
        await page.locator('#resetInventory').click();
        assert.equal(await card.count(), 2);
        await page.locator('#searchInput').fill('west cisco');
        assert.equal(await card.locator('a').getAttribute('href'), '/automations/?provider=ucs&serial=TAG11');
        await page.locator('#viewSelect').selectOption('table');
        await page.locator('.btn-refresh-dcim').click();
        await page.waitForFunction(() => document.querySelector('.dcim-match'));
        assert.deepEqual(analyses.at(-1), ['192.0.2.2']);
        await page.goto('http://dashboard.test/power');
        await page.waitForFunction(() => window.powerChartsManager?.charts.has('fixture_1'));
        const chart = await page.evaluate(() => window.powerChartsManager.charts.get('fixture_1').data.datasets.map(s => s.data));
        assert.deepEqual(chart,[[.01,.30,9,109.5],[.03,.60,18,219]]);
        console.log('Dashboard pagination, scoped/bounded actions, partial batches, measurement coverage and tariff chart verified.');
    } finally {
        await browser.close();
    }
}
run().catch(error => { console.error(error); process.exitCode = 1; });
