let claudeKeyConfigured = false;

function setClaudeBadge(configured, maskedKey = '') {
    claudeKeyConfigured = configured;
    const badge = document.getElementById('claudeBadge');
    badge.textContent = configured ? `Configured ${maskedKey}` : 'Not configured';
    badge.className = configured ? 'status-badge connected' : 'status-badge';
}

async function loadClaudeStatus() {
    try {
        const response = await fetch('/api/claude/status');
        if (!response.ok) return;
        const data = await response.json();
        document.getElementById('claudeWorkspaceId').value = data.workspace_id || '';
        const workspaceLabel = data.workspace_configured ? ' · workspace set' : '';
        setClaudeBadge(data.is_configured, `${data.masked_key || ''}${workspaceLabel}`);
    } catch (error) {
        console.warn('Could not load Claude API status:', error);
    }
}

async function saveClaudeApiKey() {
    const input = document.getElementById('claudeApiKey');
    const apiKey = input.value.trim();
    if (!apiKey && !claudeKeyConfigured) {
        alert('Enter your Claude API key first.');
        return;
    }

    const button = document.getElementById('saveClaudeKeyBtn');
    const workspaceId = document.getElementById('claudeWorkspaceId').value.trim();
    button.disabled = true;
    button.textContent = 'Saving...';
    try {
        const response = await fetch('/api/claude/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ api_key: apiKey, workspace_id: workspaceId })
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || 'Could not save the Claude API key.');

        input.value = '';
        await loadClaudeStatus();
    } catch (error) {
        alert(error.message || 'Network error while saving the Claude API key.');
    } finally {
        button.disabled = false;
        button.textContent = 'Save Claude API Key';
    }
}

async function generateCurrentTopics() {
    const button = document.getElementById('generateTopicsBtn');
    const outputBox = document.getElementById('claudeOutputBox');
    const output = document.getElementById('claudeOutputContent');
    button.disabled = true;
    button.textContent = 'Searching news with Claude...';
    outputBox.classList.remove('hidden');
    output.textContent = 'Claude is searching today’s news and validating five topic items...';

    try {
        const response = await fetch('/api/topics/generate', { method: 'POST' });
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || 'Topic generation failed.');
        output.textContent = JSON.stringify(data, null, 2);
    } catch (error) {
        output.textContent = `Error: ${error.message || 'Could not generate current topics.'}`;
    } finally {
        button.disabled = false;
        button.textContent = 'Generate Today’s Topics';
    }
}

async function verifyCurrentTopics() {
    const button = document.getElementById('researchTopicsBtn');
    const outputBox = document.getElementById('claudeOutputBox');
    const output = document.getElementById('claudeOutputContent');
    button.disabled = true;
    button.textContent = 'Verifying with Claude...';
    outputBox.classList.remove('hidden');
    output.textContent = 'Claude is checking each headline against the source and an independent source...';

    try {
        const response = await fetch('/api/research/run', { method: 'POST' });
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || 'Research verification failed.');
        output.textContent = JSON.stringify(data, null, 2);
    } catch (error) {
        output.textContent = `Error: ${error.message || 'Could not verify current topics.'}`;
    } finally {
        button.disabled = false;
        button.textContent = 'Verify Current Topics';
    }
}

async function rankCurrentTopics() {
    const button = document.getElementById('rankTopicsBtn');
    const outputBox = document.getElementById('claudeOutputBox');
    const output = document.getElementById('claudeOutputContent');
    button.disabled = true;
    button.textContent = 'Ranking with Claude...';
    outputBox.classList.remove('hidden');
    output.textContent = 'Claude is ranking today’s verified topics for your profile and audience...';

    try {
        const response = await fetch('/api/ranking/run', { method: 'POST' });
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || 'Topic ranking failed.');
        output.textContent = JSON.stringify(data, null, 2);
    } catch (error) {
        output.textContent = `Error: ${error.message || 'Could not rank current topics.'}`;
    } finally {
        button.disabled = false;
        button.textContent = 'Rank Verified Topics';
    }
}

document.addEventListener('DOMContentLoaded', loadClaudeStatus);
