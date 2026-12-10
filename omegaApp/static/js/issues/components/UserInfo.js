import { appUrl, fetchJson } from '../../core/http.js';

export async function renderUserInfo(root) {
    if (!root) return;
    try {
        const {user, projects, groups} = await fetchJson(appUrl('issues/user/info'));
        root.replaceChildren();
        for (const value of [user.displayName, user.emailAddress,
                ...projects.map(p => p.name), ...groups.map(g => g.name)]) {
            if (!value) continue;
            const line = document.createElement('p');
            line.textContent = value;
            root.appendChild(line);
        }
    } catch {
        // Local identity is rendered by Flask when Jira is unavailable.
    }
}
