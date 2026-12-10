const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { randomUUID } = require('node:crypto');
const { once } = require('node:events');
const path = require('node:path');
const { createInterface } = require('node:readline');
const root = path.resolve(__dirname, '..');
const { chromium } = require(require.resolve('playwright', { paths: [path.join(root, 'omegaApp')] }));

async function run() {
    const password = randomUUID();
    const env = {...process.env, PYTHONPATH:root, BROWSER_PASSWORD:password};
    for (const name of ['JIRA_SERVER','JIRA_EMAIL','JIRA_API_TOKEN']) delete env[name];
    const server = spawn(process.env.PYTHON || 'python', ['tests/browser_server.py'], {cwd:root,env});
    let browser;
    try {
        const ready = new Promise((resolve,reject) => {
            createInterface({input:server.stdout}).on('line', line => {
                if (line.startsWith('READY ')) resolve(Number(line.slice(6)));
            });
            server.once('exit', code => reject(new Error('Fixture exited: ' + code)));
            server.on('error', reject);
        });
        server.stderr.on('data', chunk => { if (process.env.DEBUG_BROWSER) process.stderr.write(chunk); });
        const origin = 'http://127.0.0.1:' + await ready;
        browser = await chromium.launch({executablePath:process.env.CHROMIUM_BIN});
        const context = await browser.newContext({httpCredentials:{username:'tester',password}, reducedMotion:'reduce'});
        await context.route('**/*', route => route.request().url().startsWith(origin) ? route.continue() : route.abort());
        await context.addInitScript(() => localStorage.setItem('tutorialShown','true'));
        const errors = [];
        for (const route of ['/','/panels/','/automations/','/duty-roster/','/dashboard','/issues/','/logs']) {
            const page = await context.newPage();
            page.on('pageerror', err => errors.push(err.message));
            page.on('response', r => {
                if (r.url().startsWith(origin) && r.status() >= 400 && r.status() !== 401)
                    errors.push(r.status() + ' ' + r.url());
            });
            page.on('console', m => {
                if (m.type()==='error' && !m.text().includes('Failed to load resource')) errors.push(m.text());
            });
            await page.goto(origin + route, {waitUntil:'networkidle'});
            if (route === '/panels/') await require('./test_panels_browser.cjs')(page);
            if (route === '/duty-roster/') await require('./test_roster_browser.cjs')(page);
            if (route === '/issues/') await require('./test_issues_browser.cjs')(page);
            assert.equal(await page.evaluate(() => typeof Chart),
                ['/panels/', '/dashboard', '/logs'].includes(route) ? 'function' : 'undefined');
            if (route==='/') {
                await page.getByRole('button',{name:'פתיחת צ׳אט'}).click();
                await page.locator('.chat-input').fill('שלום');
                await page.locator('.send-button').click();
                await page.getByText('תשובת בדיקה',{exact:true}).waitFor();
                assert.equal(await page.locator('.user-message').count(),1);
                await require('./test_chat_browser.cjs')(page);
            }
            if (route === '/logs') {
                const form = page.locator('#log-search-form');
                await form.locator('#keyword').fill('fixture [1]');
                await form.getByRole('button', { name: 'חיפוש', exact: true }).click();
                await page.getByText('לא נמצאו לוגים מתאימים').waitFor();
                assert.equal(await page.locator('#searchForm').count(), 1);
                await page.getByText('סטטוס תפעולי', { exact: true }).click();
                await page.getByText('סכמת מסד', { exact: true }).waitFor();
            }
            if (route==='/automations/') {
                await page.locator('button.card').first().focus();
                await page.keyboard.press('Enter');
                await page.locator('#modal').waitFor({state:'visible'});
                await page.keyboard.press('Escape');
                await page.locator('#modal').waitFor({state:'hidden'});
                await require('./test_automation_browser.cjs')(page);
            }
            assert.equal(await page.evaluate(()=>performance.getEntriesByType('resource').some(e=>e.name.endsWith('.glb'))),false);
            await page.close();
        }
        assert.deepEqual(errors,[]);
        console.log('Seven pages, local resources, charts, keyboard navigation and chat verified.');
    } finally {
        if (browser) await browser.close();
        server.kill();
    }
}
run().catch(err => {console.error(err); process.exitCode=1;});
