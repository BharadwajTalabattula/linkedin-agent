let geminiConfigured = false;

function setGeminiBadge(configured, maskedKey = '') {
    geminiConfigured = configured;
    const badge = document.getElementById('geminiBadge');
    badge.textContent = configured ? `Saved ${maskedKey}` : 'Not configured';
    badge.className = configured ? 'status-badge connected' : 'status-badge';
}

async function loadGeminiStatus() {
    try {
        const response = await fetch('/api/gemini/status');
        if (!response.ok) return;
        const data = await response.json();
        document.getElementById('geminiImageModel').value = data.image_model || 'gemini-3-pro-image';
        document.getElementById('geminiTextModel').value = data.text_model || 'gemini-3.6-flash';
        setGeminiBadge(data.is_configured, data.masked_key || '');
    } catch (error) {
        console.warn('Could not load Gemini API status:', error);
    }
}

async function saveGeminiConfig() {
    const input = document.getElementById('geminiApiKey');
    const apiKey = input.value.trim();
    if (!apiKey && !geminiConfigured) {
        alert('Enter your Gemini API key first.');
        return;
    }

    const button = document.getElementById('saveGeminiBtn');
    button.disabled = true;
    button.textContent = 'Saving...';
    try {
        const response = await fetch('/api/gemini/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                api_key: apiKey,
                image_model: document.getElementById('geminiImageModel').value.trim(),
                text_model: document.getElementById('geminiTextModel').value.trim()
            })
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || 'Could not save the Gemini configuration.');
        input.value = '';
        await loadGeminiStatus();
        alert('Gemini API status saved.');
    } catch (error) {
        alert(error.message || 'Network error while saving Gemini configuration.');
    } finally {
        button.disabled = false;
        button.textContent = 'Save Gemini Configuration';
    }
}

async function generateGeminiImage() {
    const button = document.getElementById('generateImageBtn');
    const description = document.getElementById('imageDescription').value.trim();
    const outputBox = document.getElementById('imageOutputBox');
    const output = document.getElementById('imageOutputContent');
    const preview = document.getElementById('generatedImagePreview');
    button.disabled = true;
    button.textContent = 'Generating image...';
    outputBox.classList.remove('hidden');
    preview.classList.add('hidden');
    output.textContent = description
        ? 'Gemini is extracting visual facts and generating the image...'
        : 'Gemini is using today’s current topic and generating the image...';

    try {
        const response = await fetch('/api/images/generate', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(description ? { description } : {})
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || 'Image generation failed.');
        output.textContent = JSON.stringify(data, null, 2);
        preview.src = data.image_url;
        preview.classList.remove('hidden');
    } catch (error) {
        output.textContent = `Error: ${error.message || 'Could not generate the image.'}`;
    } finally {
        button.disabled = false;
        button.textContent = 'Generate Image';
    }
}

document.addEventListener('DOMContentLoaded', loadGeminiStatus);
