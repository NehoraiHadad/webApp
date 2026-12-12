export function renderTextCheck(form, service) {
    form.innerHTML = `
        <label>טקסט לבדיקה<textarea rows="6" required dir="auto"></textarea></label>
        <div class="automation-actions">
            <button type="submit" class="primary">בדיקת טקסט</button>
            <button type="reset">ניקוי</button>
        </div>
        <p role="status"></p>
        <section hidden>
            <label>הטקסט המתוקן<textarea rows="6" readonly dir="auto"></textarea></label>
            <button type="button">העתקה</button>
        </section>
    `;
    const input = form.querySelector('textarea');
    const section = form.querySelector('section');
    const output = section.querySelector('textarea');
    const copy = section.querySelector('button');
    const submit = form.querySelector('[type=submit]');
    const message = form.querySelector('[role=status]');
    const clear = () => {
        section.hidden = true;
        message.textContent = '';
        copy.textContent = 'העתקה';
    };
    input.oninput = clear;
    form.onreset = clear;
    form.onsubmit = async event => {
        event.preventDefault();
        clear();
        const text = input.value.trim();
        if (!text) {
            message.textContent = 'יש להזין טקסט לבדיקה.';
            return;
        }
        submit.disabled = true;
        message.textContent = 'בודק את הטקסט…';
        try {
            const data = await service.checkText(text);
            if (input.value.trim() !== text) return;
            output.value = data.result;
            section.hidden = false;
            message.textContent = '';
        } catch (failure) {
            message.textContent = failure.message;
        } finally {
            submit.disabled = false;
        }
    };
    copy.onclick = async () => {
        try {
            await navigator.clipboard.writeText(output.value);
            copy.textContent = 'הועתק';
        } catch {
            output.select();
            message.textContent = 'הטקסט סומן להעתקה ידנית.';
        }
    };
    input.focus();
}
