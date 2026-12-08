// LinkedIn Authentication & Management Module

let currentAuthUrl = '/auth/linkedin';
let pollInterval = null;

async function checkLinkedInStatus() {
    try {
        const resp = await fetch('/api/connector/linkedin/status');
        if (!resp.ok) return;

        const data = await resp.json();
        updateLinkedInUI(data);
    } catch (err) {
        console.warn('Failed to fetch LinkedIn status:', err);
    }
}

function updateLinkedInUI(data) {
    const badge = document.getElementById('linkedinAuthBadge');
    const authView = document.getElementById('authenticatedView');
    const unauthView = document.getElementById('unauthenticatedView');

    if (data.auth_url) {
        currentAuthUrl = data.auth_url;
    }

    if (data.is_authenticated) {
        badge.className = 'status-badge connected';
        badge.innerHTML = '● Connected';

        document.getElementById('memberName').textContent = data.member_name || 'Connected Member';
        document.getElementById('memberSub').textContent = `Member ID: ${data.member_sub || 'Active'}`;
        document.getElementById('tokenExpiryTag').textContent = `Valid for ${data.days_remaining} days`;
        
        if (data.expires_at) {
            const expDate = new Date(data.expires_at).toLocaleDateString('en-US', {
                month: 'short',
                day: '2-digit',
                year: 'numeric'
            });
            document.getElementById('tokenExpiryDate').textContent = `Expires ${expDate}`;
        }

        authView.classList.remove('hidden');
        unauthView.classList.add('hidden');
    } else {
        badge.className = 'status-badge';
        badge.innerHTML = '○ Not Connected';

        authView.classList.add('hidden');
        unauthView.classList.remove('hidden');
    }

    // Pre-fill modal fields if available
    if (data.client_id) {
        document.getElementById('cfgClientId').value = data.client_id;
    }
    if (data.redirect_uri) {
        document.getElementById('redirectUriDisplay').textContent = data.redirect_uri;
    }
}

function openConfigModal() {
    document.getElementById('configModal').classList.remove('hidden');
}

function closeConfigModal() {
    document.getElementById('configModal').classList.add('hidden');
}

async function saveLinkedInConfig() {
    const clientId = document.getElementById('cfgClientId').value.trim();
    const clientSecret = document.getElementById('cfgClientSecret').value.trim();

    if (!clientId || !clientSecret) {
        alert('Please enter both Client ID and Client Secret.');
        return;
    }

    const saveBtn = document.getElementById('saveConfigBtn');
    saveBtn.disabled = true;
    saveBtn.textContent = 'Saving...';

    try {
        const resp = await fetch('/api/connector/linkedin/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                client_id: clientId,
                client_secret: clientSecret
            })
        });

        const result = await resp.json();

        if (resp.ok) {
            // Show the redirect URI box prominently
            document.getElementById('redirectUriDisplay').textContent = result.redirect_uri || 'https://.../auth/linkedin/callback';
            document.getElementById('redirectUriBox').classList.remove('hidden');

            // Reveal Authorize Button
            const authBtn = document.getElementById('modalAuthBtn');
            authBtn.classList.remove('hidden');

            saveBtn.textContent = 'Saved ✓';
            setTimeout(() => { saveBtn.textContent = 'Save Credentials'; saveBtn.disabled = false; }, 2000);
        } else {
            alert(result.detail || 'Failed to save configuration.');
            saveBtn.disabled = false;
            saveBtn.textContent = 'Save Credentials';
        }
    } catch (err) {
        alert('Network error while saving configuration.');
        saveBtn.disabled = false;
        saveBtn.textContent = 'Save Credentials';
    }
}

function copyRedirectUri() {
    const uri = document.getElementById('redirectUriDisplay').textContent;
    navigator.clipboard.writeText(uri).then(() => {
        const copyBtn = document.querySelector('.btn-copy');
        const oldText = copyBtn.textContent;
        copyBtn.textContent = 'Copied!';
        setTimeout(() => { copyBtn.textContent = oldText; }, 1800);
    });
}

function startLinkedInAuth() {
    window.open(currentAuthUrl, '_blank', 'width=650,height=750');
    
    // Start rapid polling to catch authentication completion instantly
    if (pollInterval) clearInterval(pollInterval);
    pollInterval = setInterval(async () => {
        const resp = await fetch('/api/connector/linkedin/status');
        if (resp.ok) {
            const data = await resp.json();
            if (data.is_authenticated) {
                updateLinkedInUI(data);
                clearInterval(pollInterval);
                closeConfigModal();
            }
        }
    }, 2000);
}

// Initial status check
document.addEventListener('DOMContentLoaded', () => {
    checkLinkedInStatus();
    // Background polling every 10 seconds
    setInterval(checkLinkedInStatus, 10000);
});
