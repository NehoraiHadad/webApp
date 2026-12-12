import { renderServerContext } from '../../core/server-context.js';
import { firmwareLink } from './utils/FirmwareLink.js';

for (const target of document.querySelectorAll('.asset-firmware')) {
    target.innerHTML = firmwareLink(target.dataset);
}

for (const details of document.querySelectorAll('.asset-results details')) {
    const container = details.querySelector('div');
    const showContext = () => {
        if (!details.open) {
            container.replaceChildren();
        } else if (!container.childElementCount) {
            renderServerContext(container, details.dataset.serial);
        }
    };
    details.addEventListener('toggle', showContext);
    // The native disclosure can open before this module finishes loading.
    showContext();
}
