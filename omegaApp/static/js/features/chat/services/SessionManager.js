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
        let sessionId = sessionStorage.getItem(this.key('last_active_session'))
            || sessionStorage.getItem(this.key('chat_session_id'));
        if (!sessionId) {
            sessionId = crypto.randomUUID();
            sessionStorage.setItem(this.key('chat_session_id'), sessionId);
        }
        return sessionId;
    }

    getCurrentMessages() {
        return this.messageHistory;
    }

    pendingKey() {
        return this.key(`chat_pending_${this.currentSessionId}`);
    }

    pendingTurn() {
        const raw = sessionStorage.getItem(this.pendingKey());
        if (!raw) return null;
        try {
            const turn = JSON.parse(raw);
            if (turn.id && !this.messageHistory.some(message => message.requestId === turn.id) &&
                typeof turn.payload?.message === 'string' &&
                Date.now() - turn.createdAt < 24 * 60 * 60 * 1000) return turn;
        } catch { /* Discard unreadable local state. */ }
        this.finishTurn();
        return null;
    }

    startTurn(message) {
        const turn = {
            id: crypto.randomUUID(),
            createdAt: Date.now(),
            payload: {
                message,
                chat_history: this.getCurrentMessages().filter(item => item.shareWithModel !== false)
                    .slice(-50).map(({role, content}) => ({role, content}))
            }
        };
        sessionStorage.setItem(this.pendingKey(), JSON.stringify(turn));
        this.updateRecentSessions();
        return turn;
    }

    finishTurn() {
        sessionStorage.removeItem(this.pendingKey());
    }

    switchToSession(sessionId) {
        if (sessionId === this.currentSessionId) return;
        // Save current session before switching
        this.saveCurrentState();
        
        this.currentSessionId = sessionId;
        sessionStorage.setItem(this.key('last_active_session'), sessionId);
        
        // Load new session state
        this.loadSessionState(sessionId);
    }

    saveCurrentState() {
        if (!this.messageHistory.length) return;
        const chatState = {
            messageHistory: this.messageHistory,
            lastUpdate: Date.now()
        };
        
        sessionStorage.setItem(this.key(`chat_state_${this.currentSessionId}`), JSON.stringify(chatState));
        this.updateRecentSessions();
    }

    loadSessionState(sessionId) {
        try {
            const savedState = sessionStorage.getItem(this.key(`chat_state_${sessionId}`));
            if (savedState) {
                const state = JSON.parse(savedState);
                this.messageHistory = state.messageHistory.filter(message => typeof message?.content === 'string');
            } else {
                this.messageHistory = [];
            }
        } catch {
            this.messageHistory = [];
        }
    }

    recentSessions() {
        try {
            const entries = JSON.parse(sessionStorage.getItem(this.key('recent_chat_sessions')) || '[]');
            return entries.filter(item => typeof item?.id === 'string' && typeof item.lastMessage === 'string');
        } catch {
            return [];
        }
    }

    updateRecentSessions() {
        const recentSessions = this.recentSessions();
        const sessionInfo = {
            id: this.currentSessionId,
            lastUpdate: Date.now(),
            messageCount: this.messageHistory.length,
            lastMessage: this.pendingTurn()?.payload.message || this.messageHistory.at(-1)?.content || ''
        };
        
        const existingIndex = recentSessions.findIndex(s => s.id === this.currentSessionId);
        if (existingIndex !== -1) {
            recentSessions[existingIndex] = sessionInfo;
        } else {
            recentSessions.push(sessionInfo);
        }
        
        recentSessions.sort((a, b) => b.lastUpdate - a.lastUpdate);
        const sortedSessions = recentSessions.slice(0, 10);
        for (const session of recentSessions.slice(10)) {
            sessionStorage.removeItem(this.key(`chat_state_${session.id}`));
            sessionStorage.removeItem(this.key(`chat_pending_${session.id}`));
        }
        
        sessionStorage.setItem(this.key('recent_chat_sessions'), JSON.stringify(sortedSessions));
    }
}

export default SessionManager;
