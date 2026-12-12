import MessageList from './MessageList.js';


class ChatWindow {
    constructor({ onSendMessage, onToggleChat, onSessionSwitch }) {
        this.onSendMessage = onSendMessage;
        this.onToggleChat = onToggleChat;
        this.onSessionSwitch = onSessionSwitch;
        

        this.messageList = new MessageList();
        
        this.createChatWindow();
        this.setupEventListeners();
    }

    createChatWindow() {
        this.element = document.createElement('dialog');
        this.element.className = 'chat-window';
        this.element.id = 'chat-window';
        this.element.setAttribute('aria-label', 'צ׳אט');
        this.element.innerHTML = `
            <div class="chat-header">
                <span>עוזר צ'אט</span>
                <div class="session-indicator"></div>
                <div class="chat-header-buttons">
                    <button class="history-button" aria-expanded="false" aria-label="היסטוריית שיחות">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                            <path d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z"/>
                        </svg>
                    </button>
                    <button class="expand-button" aria-pressed="false" aria-label="הגדל/הקטן חלון">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                            <path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>
                        </svg>
                    </button>
                    <button class="close-button" aria-label="סגור צ'אט">✕</button>
                </div>
            </div>
            <div class="chat-messages" role="log" aria-label="הודעות"></div>
            <div class="chat-input-container">
                <input type="text" class="chat-input" aria-label="הודעה" placeholder="כתיבת הודעה…" dir="auto">
                <button class="send-button" aria-label="שלח הודעה">
                    <svg viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
                        <path d="M22 2L11 13" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
                        <path d="M22 2L15 22L11 13L2 9L22 2Z" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
                    </svg>
                </button>
            </div>
        `;
        
        document.body.appendChild(this.element);
        
        // Initialize message list
        this.messagesContainer = this.element.querySelector('.chat-messages');
        this.messageList.initialize(this.messagesContainer);
    }

    setupEventListeners() {
        const closeButton = this.element.querySelector('.close-button');
        const expandButton = this.element.querySelector('.expand-button');
        const sendButton = this.element.querySelector('.send-button');
        const input = this.element.querySelector('.chat-input');
        const historyButton = this.element.querySelector('.history-button');

        closeButton.addEventListener('click', () => this.handleToggle());
        expandButton.addEventListener('click', () => this.toggleExpand());
        sendButton.addEventListener('click', () => this.handleSend());
        
        input.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' && !e.isComposing) {
                this.handleSend();
            }
        });
        
        this.element.addEventListener('cancel', event => {
            event.preventDefault();
            this.handleToggle();
        });
        this.element.addEventListener('keydown', event => {
            if (event.key !== 'Escape') return;
            event.preventDefault();
            if (this.element.querySelector('.history-menu')) {
                this.closeHistory();
                historyButton.focus();
            } else this.handleToggle();
        });
        historyButton.addEventListener('click', () => this.showHistoryMenu());
        this.element.addEventListener('focusin', event => {
            if (!event.target.closest('.history-menu, .history-button')) this.closeHistory();
        });
    }

    async handleSend() {
        const input = this.element.querySelector('.chat-input');
        const message = input.value.trim();
        
        if (!message || this.sending) return;
        this.sending = true;
        const sendButton = this.element.querySelector(".send-button");
        sendButton.disabled = true;
        
        input.value = '';
        
        // Keep the current conversation active until the reply arrives.
        const typingIndicator = this.messageList.addTypingIndicator();
        
        try {
            await this.onSendMessage(message);
        } catch (error) {
            console.error('Error sending message:', error);
        } finally {
            this.sending = false;
            sendButton.disabled = false;
            if (typingIndicator) {
                typingIndicator.remove();
            }
        }
    }

    handleToggle() {
        const isActive = this.toggleVisibility();
        if (this.onToggleChat) {
            this.onToggleChat(isActive);
        }
    }

    toggleExpand() {
        const expanded = this.element.classList.toggle('expanded');
        this.element.querySelector('.expand-button').setAttribute('aria-pressed', String(expanded));
    }

    toggleVisibility() {
        this.closeHistory();
        if (this.element.open) {
            this.element.close();
            return false;
        }
        if (matchMedia('(max-width: 500px)').matches) this.element.showModal();
        else this.element.show();
        this.messageList.scrollToBottom();
        return true;
    }

    updateMessages(messages) {
        this.messageList.clear();
        messages.forEach(msg => {
            this.messageList.addMessage(msg.content, msg.role === 'user' ? 'user' : 'bot');
        });
    }

    showError(message) {
        this.messageList.addMessage(message, 'bot', true);
    }

    addMessage(text, sender, isError = false) {
        return this.messageList.addMessage(text, sender, isError);
    }

    closeHistory() {
        this.element.querySelector('.history-menu')?.remove();
        this.element.querySelector('.history-button').setAttribute('aria-expanded', 'false');
    }

    showHistoryMenu() {
        if (this.sending) return;
        if (this.element.querySelector('.history-menu')) {
            this.closeHistory();
            return;
        }
        const menu = document.createElement('div');
        menu.className = 'history-menu';
        const sessions = [{id: crypto.randomUUID(), lastMessage: 'שיחה חדשה'}, ...this.recentSessions()];
        for (const session of sessions) {
            const choice = document.createElement('button');
            choice.textContent = session.lastMessage.slice(0, 60) || 'שיחה';
            if (session.id === this.currentSession()) choice.setAttribute('aria-current', 'true');
            choice.addEventListener('click', async () => {
                if (this.sending) return;
                this.closeHistory();
                await this.onSessionSwitch(session.id);
                this.element.querySelector('.chat-input').focus();
            });
            menu.appendChild(choice);
        }
        this.element.querySelector('.history-button').setAttribute('aria-expanded', 'true');
        this.element.prepend(menu);
        menu.firstElementChild.focus();
    }
}
export default ChatWindow;
