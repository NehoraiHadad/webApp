export function initializeSearch() {
    for (const form of document.querySelectorAll('.asset-search')) {
        const input = form.elements.query;
        input.addEventListener('input', () => input.setCustomValidity(''));
        form.addEventListener('submit', event => {
            input.value = input.value.trim();
            if (!input.value) {
                event.preventDefault();
                input.setCustomValidity('יש להזין שם או מספר סידורי');
                input.reportValidity();
            }
        });
    }
}
