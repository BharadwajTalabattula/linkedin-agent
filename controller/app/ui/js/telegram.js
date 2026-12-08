// Telegram Setup & Ping Module

function saveTelegramConfig() {
    const token = document.getElementById('tgBotToken').value.trim();
    const chatId = document.getElementById('tgChatId').value.trim();

    if (!token || !chatId) {
        alert('Please enter both your Telegram Bot Token and Chat ID.');
        return;
    }

    fetch('/api/connector/telegram/authorize', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ bot_token: token, chat_id: chatId })
    })
    .then(async response => {
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || data.error || 'Telegram authorization failed.');
        return data;
    })
    .then(data => {
        // Keep the fields convenient for this browser, but the verified copy is
        // now stored by the connector in telegram_config.
        localStorage.setItem('tg_bot_token', token);
        localStorage.setItem('tg_chat_id', chatId);
        setTelegramConfigured(data.bot_username, data.chat_id);
        alert(data.message || 'Telegram configuration verified and saved.');
    })
    .catch(err => alert(`Telegram authorization failed: ${err.message}`));
}

function testTelegramMessage() {
    const token = document.getElementById('tgBotToken').value.trim() || localStorage.getItem('tg_bot_token');
    const chatId = document.getElementById('tgChatId').value.trim() || localStorage.getItem('tg_chat_id');

    if (!token || !chatId) {
        alert('Please enter and save your Telegram credentials first.');
        return;
    }

    // Use the backend authorization route so a successful test also persists
    // the verified credentials for pipeline delivery.
    fetch('/api/connector/telegram/authorize', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ bot_token: token, chat_id: chatId })
    })
    .then(async response => {
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || data.error || 'Telegram test failed.');
        setTelegramConfigured(data.bot_username, data.chat_id);
        alert(data.message || 'Test ping sent and Telegram configuration saved.');
    })
    .catch(err => {
        alert(`Telegram test failed: ${err.message}`);
    });
}

function setTelegramConfigured(username, chatId) {
    const badge = document.getElementById('telegramBadge');
    if (badge) {
        badge.className = 'status-badge connected';
        badge.textContent = username ? `Connected ✓ @${username}` : 'Connected ✓';
    }
    const chatField = document.getElementById('tgChatId');
    if (chatField && chatId) chatField.value = chatId;
}

document.addEventListener('DOMContentLoaded', () => {
    const savedToken = localStorage.getItem('tg_bot_token');
    const savedChat = localStorage.getItem('tg_chat_id');
    if (savedToken) document.getElementById('tgBotToken').value = savedToken;
    if (savedChat) document.getElementById('tgChatId').value = savedChat;
    fetch('/api/connector/telegram/status')
        .then(response => response.json())
        .then(data => {
            if (data.is_configured) setTelegramConfigured(data.bot_username, data.chat_id);
        })
        .catch(() => {});
});
