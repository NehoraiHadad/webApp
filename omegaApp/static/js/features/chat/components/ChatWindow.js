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
        this.element = document.createElement('div');
        this.element.className = 'chat-window';
        this.element.innerHTML = `
            <div class="chat-header">
                <span>עוזר צ'אט</span>
                <div class="session-indicator"></div>
                <div class="chat-header-buttons">
                    <button class="history-button" aria-label="היסטוריית שיחות">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                            <path d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z"/>
                        </svg>
                    </button>
                    <button class="expand-button" aria-label="הגדל/הקטן חלון">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                            <path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>
                        </svg>
                    </button>
                    <button class="close-button" aria-label="סגור צ'אט">✕</button>
                </div>
            </div>
            <div class="chat-messages"></div>
            <div class="chat-input-container">
                <input type="text" class="chat-input" placeholder="הקלד הודעה...">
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
        
        input.addEventListener('keypress', (e) => {
            if (e.key === 'Enter') {
                this.handleSend();
            }
        });
        
        this.element.addEventListener('keydown', event => {
            if (event.key === 'Escape') this.handleToggle();
        });
        historyButton.addEventListener('click', () => this.showHistoryMenu());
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
        this.element.classList.toggle('expanded');
    }

    toggleVisibility() {
        this.element.classList.toggle('active');
        return this.element.classList.contains('active');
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

    showHistoryMenu() {
        if (this.sending) return;
        const existing = this.element.querySelector('.history-menu');
        if (existing) { existing.remove(); return; }
        const menu = document.createElement('div');
        menu.className = 'history-menu';
        const sessions = JSON.parse(sessionStorage.getItem(this.historyKey) || '[]');
        for (const session of [{id:crypto.randomUUID(), lastMessage:'שיחה חדשה'}, ...sessions]) {
            const choice = document.createElement('button');
            choice.textContent = session.lastMessage?.slice(0,60) || 'שיחה';
            choice.addEventListener('click', () => { if (!this.sending) this.onSessionSwitch(session.id); menu.remove(); });
            menu.appendChild(choice);
        }
        this.element.prepend(menu);
    }
}
export default ChatWindow;
