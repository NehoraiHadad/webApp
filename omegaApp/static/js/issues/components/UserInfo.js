export async function renderUserInfo(root) {
    if (!root) return;
    try {
        const response = await fetch('/issues/user/info');
        if (!response.ok) return;
        const {user, projects, groups} = await response.json();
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
