import { ApiError, appUrl, fetchJson } from '../../core/http.js';
import ChatWindow from './components/ChatWindow.js';
import SessionManager from './services/SessionManager.js';


class ChatInterface {
    constructor() {
        this.sessionManager = new SessionManager();
        this.button = document.createElement('button');
        this.button.type = 'button';
        this.button.className = 'chat-button';
        this.button.textContent = 'צ׳אט';
        this.button.setAttribute('aria-expanded', 'false');
        this.button.setAttribute('aria-label', 'פתיחת צ׳אט');
        this.button.addEventListener('click', () => this.handleToggleChat());
        this.button.setAttribute('aria-controls', 'chat-window');
        document.querySelector('.app-header').appendChild(this.button);
        this.chatWindow = new ChatWindow({
            onSendMessage: this.handleSendMessage.bind(this),
            onToggleChat: this.handleToggleChat.bind(this),
            onSessionSwitch: this.handleSessionSwitch.bind(this)
        });
        
        this.chatWindow.recentSessions = () => this.sessionManager.recentSessions();
        this.chatWindow.currentSession = () => this.sessionManager.currentSessionId;
        this.isProcessing = false;
        
        this.renderConversation();
        this.setupEventListeners();
    }

    setupEventListeners() {
        window.addEventListener('beforeunload', () => this.sessionManager.saveCurrentState());
        window.addEventListener('visibilitychange', () => {
            if (document.visibilityState === 'hidden') {
                this.sessionManager.saveCurrentState();
            }
        });
    }

    renderConversation() {
        this.chatWindow.updateMessages(this.sessionManager.getCurrentMessages());
        const pending = this.sessionManager.pendingTurn();
        if (pending) {
            this.chatWindow.addMessage(pending.payload.message, 'user');
            this.showRetry(pending);
        }
    }

    showRetry(turn, message = 'טרם התקבלה תשובה. אפשר לבדוק שוב את מצב ההודעה.') {
        const notice = this.chatWindow.addMessage(message, 'bot', true);
        const retry = document.createElement('button');
        retry.type = 'button';
        retry.textContent = 'בדיקת ההודעה';
        retry.addEventListener('click', () => this.handleSendMessage(turn.payload.message, turn));
        notice.appendChild(retry);
        this.retryNotice = notice;
    }

    async handleSendMessage(message, previous = null) {
        if (this.isProcessing) return;
        this.isProcessing = true;
        this.retryNotice?.remove();
        let turn;
        try {
            const pending = this.sessionManager.pendingTurn();
            turn = previous || (pending?.payload.message === message ? pending : null);
            if (turn && turn.id !== pending?.id) return;
            if (!turn) {
                turn = this.sessionManager.startTurn(message);
                this.chatWindow.addMessage(message, 'user');
            }
            const data = await this.requestTurn(turn);
            if (data.delivery === 'in_progress') {
                this.showRetry(turn, data.message);
                return;
            }
            const answer = [data.response || data.message || data.error, data.question?.text]
                .filter(value => typeof value === 'string' && value).join('\n');
            if (!answer) throw new Error('Missing chat response');
            this.chatWindow.addMessage(answer, 'bot', data.type === 'error');
            this.sessionManager.messageHistory.push(
                {role: 'user', content: message},
                {role: 'bot', content: answer, requestId: turn.id,
                    shareWithModel: data.type === 'chat' || Boolean(data.requires_input)}
            );
            this.sessionManager.saveCurrentState();
            this.sessionManager.finishTurn();
        } catch {
            if (turn) this.showRetry(turn);
            else this.chatWindow.showError('לא ניתן לשמור את ההודעה בדפדפן.');
        } finally {
            this.isProcessing = false;
        }
    }

    async requestTurn(turn) {
        try {
            return await fetchJson(appUrl('chat/message'), {
                method: 'POST',
                signal: AbortSignal.timeout(60000),
                headers: {
                    'X-Conversation-Id': this.sessionManager.currentSessionId,
                    'Idempotency-Key': turn.id
                },
                json: turn.payload
            });
        } catch (error) {
            if (!(error instanceof ApiError) || !error.payload ||
                (error.status >= 500 && !error.payload.delivery)) throw error;
            return {...error.payload, type: 'error'};
        }
    }

    handleToggleChat(isActive) {
        if (isActive === undefined) {
            isActive = this.chatWindow.toggleVisibility();
        }
        
        this.button.setAttribute('aria-expanded', String(isActive));
        this.button.setAttribute('aria-label', isActive ? 'סגירת צ׳אט' : 'פתיחת צ׳אט');
        if (isActive) this.chatWindow.element.querySelector('input').focus();
        else this.button.focus();
        this.updateAnimation(isActive);
    }

    async updateAnimation(active) {
        if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
        if (active && !this.animationAttempted) {
            this.animationAttempted = true;
            try {
                const {default: RobotAnimator} = await import('../../../vendor/robot.js');
                this.animator = new RobotAnimator(this.button);
            } catch {
                // The text button remains available on devices without WebGL.
            }
        }
        this.animator?.setActiveState(this.button.getAttribute('aria-expanded') === 'true');
    }

    async handleSessionSwitch(sessionId) {
        if (this.isProcessing) return;
        await this.sessionManager.switchToSession(sessionId);
        this.renderConversation();
    }
}

// Initialize on DOM load
document.addEventListener('DOMContentLoaded', () => {
    new ChatInterface();
});
