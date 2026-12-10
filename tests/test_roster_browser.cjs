const assert = require('node:assert/strict');

module.exports = async function verifyRoster(page) {
    const { day, assigned, alternate } = await page.evaluate(async () => {
        const state = window.dutyRoster.stateManager;
        const month = state.formatDate(state.currentDate).slice(0, 7);
        const day = month + '-01';
        const first = await state.save('members', { name: '<A&B>', employee_number: 'roster-A' });
        const second = await state.save('members', { name: 'B', employee_number: 'roster-B' });
        await state.save('assignments', { member_id: first.id, date: day, notes: 'Original note' });
        await state.save('constraints', {
            member_id: first.id, constraint_type: 'date', specific_date: day, is_available: false
        });
        await window.dutyRoster.loadData();
        return { day, assigned: first.id, alternate: second.id };
    });

    const cell = page.locator(`.calendar-day[data-date="${day}"]`);
    await cell.getByText('<A&B>', { exact: true }).waitFor();
    await cell.getByText('התורן אינו זמין · נדרש עדכון').waitFor();
    const edit = cell.locator('.edit-assignment');
    await edit.focus();
    await page.keyboard.press('Enter');
    const dialog = page.getByRole('dialog', { name: 'שיבוץ תורן' });
    await dialog.waitFor();
    assert.equal(await dialog.locator('#memberId').inputValue(), String(assigned));
    assert.equal(await dialog.locator('#notes').inputValue(), 'Original note');
    await page.keyboard.press('Shift+Tab');
    assert.equal(await page.evaluate(() => document.activeElement.textContent.trim()), 'שבץ');
    await page.keyboard.press('Escape');
    assert.equal(await edit.evaluate(el => document.activeElement === el), true);
    await page.keyboard.press('Enter');
    await dialog.locator('#memberId').selectOption(String(alternate));
    await dialog.getByRole('button', { name: 'שבץ' }).click();
    await cell.getByText('B', { exact: true }).waitFor();
    assert.equal(await cell.locator('.assignment-conflict').count(), 0);

    const verified = await page.evaluate(async () => {
        const State = window.dutyRoster.stateManager.constructor;
        const state = new State();
        const pending = [];
        state.request = (_path, options) => new Promise(resolve => pending.push({ resolve, signal: options.signal }));
        const slow = state.updateAssignments();
        state.currentDate.setMonth(state.currentDate.getMonth() + 1);
        const latest = state.updateAssignments();
        const value = [{ date: '2027-06-01', member_id: 1 }];
        pending[1].resolve(Response.json(value));
        await latest;
        pending[0].resolve(Response.json([{ date: '2027-05-01', member_id: 1 }]));
        await slow;
        const cancelled = pending[0].signal.aborted;
        state.request = async () => Response.json({ error: 'invalid payload' });
        let rejected = false;
        try { await state.updateAssignments(); } catch { rejected = true; }
        delete state.request;
        const previousFetch = window.fetch;
        let failedStatus = false;
        try {
            window.fetch = async () => Response.json([], { status: 503 });
            await state.updateAssignments();
        } catch {
            failedStatus = true;
        } finally {
            window.fetch = previousFetch;
        }
        return { cancelled, rejected, failedStatus, date: state.assignments[0].date };
    });
    assert.deepEqual(verified, { cancelled: true, rejected: true, failedStatus: true, date: '2027-06-01' });
};
