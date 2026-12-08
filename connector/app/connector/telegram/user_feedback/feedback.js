// Telegram Draft Feedback Client Logic

let currentRunId = null;
let currentToken = null;
let selectedRating = 0;

document.addEventListener('DOMContentLoaded', () => {
    initParams();
    initStarRating();
    fetchDraftData();
});

function initParams() {
    const params = new URLSearchParams(window.location.search);
    currentRunId = params.get('id') || params.get('run_id');
    currentToken = params.get('token');
}

function initStarRating() {
    const stars = document.querySelectorAll('.star-rating .star');
    stars.forEach(star => {
        star.addEventListener('click', () => {
            const val = parseInt(star.getAttribute('data-val'), 10);
            selectedRating = val;
            updateStarDisplay(val);
        });
    });
}

function updateStarDisplay(val) {
    const stars = document.querySelectorAll('.star-rating .star');
    stars.forEach(star => {
        const starVal = parseInt(star.getAttribute('data-val'), 10);
        if (starVal <= val) {
            star.classList.add('selected');
        } else {
            star.classList.remove('selected');
        }
    });
}

async function fetchDraftData() {
    if (!currentRunId) {
        document.getElementById('postContentBody').textContent = 'Error: No draft run ID provided in the link.';
        return;
    }

    try {
        const url = `/telegram/feedback/data?id=${encodeURIComponent(currentRunId)}${currentToken ? `&token=${encodeURIComponent(currentToken)}` : ''}`;
        const resp = await fetch(url);
        const data = await resp.json();

        if (!resp.ok) {
            document.getElementById('postContentBody').textContent = data.detail || 'Could not load draft.';
            return;
        }

        renderDraft(data);
    } catch (err) {
        document.getElementById('postContentBody').textContent = `Network error loading draft: ${err.message}`;
    }
}

function renderDraft(data) {
    if (data.topic) {
        document.getElementById('runTopic').textContent = `Topic: ${data.topic}`;
    }
    if (data.author_name) {
        document.getElementById('authorName').textContent = data.author_name;
        const initials = data.author_name.split(' ').map(n => n[0]).join('').substring(0, 2);
        document.getElementById('authorAvatar').textContent = initials || 'LI';
    }

    document.getElementById('postContentBody').textContent = data.draft_post || 'No content drafted.';

    if (data.image_url) {
        const imgWrap = document.getElementById('postImageWrapper');
        const img = document.getElementById('postImage');
        img.src = data.image_url;
        imgWrap.classList.remove('hidden');
    }

    const chip = document.getElementById('runStatusChip');
    if (data.status === 'COMPLETED' || data.status === 'PUBLISHED') {
        chip.className = 'status-chip approved';
        chip.textContent = 'Already Published';
        disableActions();
    } else if (data.status === 'REJECTED') {
        chip.textContent = 'Rejected';
        disableActions();
    }
}

async function submitDecision(action) {
    if (!currentRunId) {
        alert('Missing run ID.');
        return;
    }

    const notes = document.getElementById('feedbackNotes').value.trim();

    if (action === 'reject' && !confirm('Are you sure you want to reject this draft?')) {
        return;
    }

    setButtonsLoading(true);

    try {
        const resp = await fetch('/telegram/feedback/action', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                run_id: parseInt(currentRunId, 10),
                token: currentToken,
                action: action,
                rating: selectedRating || null,
                notes: notes || null
            })
        });

        const result = await resp.json();

        if (resp.ok) {
            showCompletion(action, result.message);
        } else {
            alert(result.detail || 'Failed to submit action.');
            setButtonsLoading(false);
        }
    } catch (err) {
        alert(`Network error: ${err.message}`);
        setButtonsLoading(false);
    }
}

function setButtonsLoading(isLoading) {
    ['publishBtn', 'regenBtn', 'rejectBtn'].forEach(id => {
        const btn = document.getElementById(id);
        if (btn) btn.disabled = isLoading;
    });
}

function disableActions() {
    document.getElementById('feedbackFormSection').classList.add('hidden');
}

function showCompletion(action, message) {
    document.getElementById('feedbackFormSection').classList.add('hidden');
    const banner = document.getElementById('completionBanner');
    const icon = document.getElementById('bannerIcon');
    const title = document.getElementById('bannerTitle');
    const desc = document.getElementById('bannerMessage');

    if (action === 'post') {
        icon.textContent = '🚀';
        title.textContent = 'Published to LinkedIn!';
        desc.textContent = message || 'Your post has been successfully shared on LinkedIn.';
    } else if (action === 'regenerate') {
        icon.textContent = '🔄';
        title.textContent = 'Revision Requested';
        desc.textContent = message || 'Feedback sent. The agent is generating a fresh draft.';
    } else {
        icon.textContent = '✕';
        title.textContent = 'Draft Rejected';
        desc.textContent = message || 'This draft was cancelled.';
    }

    banner.classList.remove('hidden');
}
