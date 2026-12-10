class SessionManager {
    constructor() {
        this.currentSessionId = this.getOrCreateSessionId();
        this.messageHistory = [];
        this.loadSessionState(this.currentSessionId);
    }

    key(name) {
        return [document.documentElement.dataset.user, name].join(':');
    }

    getOrCreateSessionId() {
        let sessionId = sessionStorage.getItem(this.key('chat_session_id'));
        if (!sessionId) {
            sessionId = crypto.randomUUID();
            sessionStorage.setItem(this.key('chat_session_id'), sessionId);
        }
        return sessionId;
    }

    getLastActiveSession() {
        return sessionStorage.getItem(this.key('last_active_session'));
    }

    getCurrentMessages() {
        return this.messageHistory;
    }

    async switchToSession(sessionId) {
        // Save current session before switching
        this.saveCurrentState();
        
        this.currentSessionId = sessionId;
        sessionStorage.setItem(this.key('last_active_session'), sessionId);
        
        // Load new session state
        await this.loadSessionState(sessionId);
    }

    saveCurrentState() {
        const chatState = {
            messageHistory: this.messageHistory,
            lastUpdate: Date.now()
        };
        
        sessionStorage.setItem(this.key(`chat_state_${this.currentSessionId}`), JSON.stringify(chatState));
        this.updateRecentSessions();
    }

    async loadSessionState(sessionId) {
        try {
            const savedState = sessionStorage.getItem(this.key(`chat_state_${sessionId}`));
            if (savedState) {
                const state = JSON.parse(savedState);
                this.messageHistory = state.messageHistory || [];
            } else {
                this.messageHistory = [];
            }
        } catch (error) {
            console.error('Error loading chat state:', error);
            this.messageHistory = [];
        }
    }

    updateRecentSessions() {
        const recentSessions = JSON.parse(sessionStorage.getItem(this.key('recent_chat_sessions')) || '[]');
        const sessionInfo = {
            id: this.currentSessionId,
            lastUpdate: Date.now(),
            messageCount: this.messageHistory.length,
            lastMessage: this.messageHistory[this.messageHistory.length - 1]?.content || ''
        };
        
        const existingIndex = recentSessions.findIndex(s => s.id === this.currentSessionId);
        if (existingIndex !== -1) {
            recentSessions[existingIndex] = sessionInfo;
        } else {
            recentSessions.push(sessionInfo);
        }
        
        const sortedSessions = recentSessions
            .sort((a, b) => b.lastUpdate - a.lastUpdate)
            .slice(0, 10);
        
        sessionStorage.setItem(this.key('recent_chat_sessions'), JSON.stringify(sortedSessions));
    }
}

export default SessionManager;
