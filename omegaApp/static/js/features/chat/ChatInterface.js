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
        document.body.appendChild(this.button);
        this.chatWindow = new ChatWindow({
            onSendMessage: this.handleSendMessage.bind(this),
            onToggleChat: this.handleToggleChat.bind(this),
            onSessionSwitch: this.handleSessionSwitch.bind(this)
        });
        
        this.chatWindow.historyKey = this.sessionManager.key("recent_chat_sessions");
        this.isProcessing = false;
        
        // Load initial state
        const lastActiveSession = this.sessionManager.getLastActiveSession();
        if (lastActiveSession) {
            this.handleSessionSwitch(lastActiveSession);
        }
        
        // Setup event listeners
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

    async handleSendMessage(message) {
        if (this.isProcessing) return;
        
        this.isProcessing = true;

        
        try {
            // Add user message immediately
            this.chatWindow.addMessage(message, 'user');
            
            // Send message to backend and get response
            const response = await fetch('/chat/message', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-Conversation-Id': this.sessionManager.currentSessionId
                },
                body: JSON.stringify({
                    message,
                    chat_history: this.sessionManager.getCurrentMessages()
                })
            });

            if (!response.ok) {
                throw new Error('Failed to send message');
            }

            const data = await response.json();
            
            const botMessage = [data.response || data.message, data.question?.text]
                .filter(Boolean).join('\n');
            if (!botMessage) throw new Error("Empty model response");
            // Add bot response to chat
            this.chatWindow.addMessage(botMessage, 'bot');
            
            // Update session with new messages
            this.sessionManager.messageHistory.push(
                { role: 'user', content: message },
                { role: 'bot', content: botMessage }
            );
            this.sessionManager.saveCurrentState();

        } catch (error) {
            console.error('Error sending message:', error);
            this.chatWindow.showError('מצטער, אירעה שגיאה. אנא נסה שוב.');
        } finally {
            this.isProcessing = false;

        }
    }

    handleToggleChat(isActive) {
        if (isActive === undefined) {
            isActive = this.chatWindow.toggleVisibility();
        }
        
        this.button.setAttribute('aria-expanded', String(isActive));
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
        await this.sessionManager.switchToSession(sessionId);
        this.chatWindow.updateMessages(this.sessionManager.getCurrentMessages());
    }
}

// Initialize on DOM load
document.addEventListener('DOMContentLoaded', () => {
    new ChatInterface();
});
