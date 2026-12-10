class MessageList {
    constructor() {
        this.container = null;
    }

    initialize(container) {
        this.container = container;
    }

    clear() {
        if (this.container) {
            this.container.innerHTML = '';
        }
    }

    addMessage(text, sender, isError = false) {
        if (!this.container) return;

        const messageDiv = document.createElement('div');
        messageDiv.className = `chat-message ${sender}-message${isError ? ' error' : ''}`;
        
        const content = document.createElement('div');
        content.className = 'message-text';
        content.style.whiteSpace = 'pre-wrap';
        content.textContent = text || '';
        messageDiv.appendChild(content);
        this.container.appendChild(messageDiv);
        this.scrollToBottom();
        
        return messageDiv;
    }

    addTypingIndicator() {
        const typingDiv = document.createElement('div');
        typingDiv.className = 'chat-message bot-message typing show';
        typingDiv.innerHTML = `
            <div class="typing-indicator">
                <span></span>
                <span></span>
                <span></span>
            </div>
            <div class="typing-text">חושב...</div>
        `;
        
        this.container.appendChild(typingDiv);
        this.scrollToBottom();
        
        return typingDiv;
    }

    scrollToBottom() {
        if (this.container) {
            this.container.scrollTop = this.container.scrollHeight;
        }
    }

}

export default MessageList;
