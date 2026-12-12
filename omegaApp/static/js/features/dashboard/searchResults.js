import { renderServerContext } from '../../core/server-context.js';
import { firmwareLink } from './utils/FirmwareLink.js';

for (const target of document.querySelectorAll('.asset-firmware')) {
    target.innerHTML = firmwareLink(target.dataset);
}

for (const details of document.querySelectorAll('.asset-results details')) {
    details.addEventListener('toggle', () => {
        if (details.open) renderServerContext(details.querySelector('div'), details.dataset.serial);
    });
}
