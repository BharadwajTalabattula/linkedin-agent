// Pipeline Execution & Monitoring Module

const PIPELINE_STAGES = [
    { id: 'stageTopic', key: 'TOPIC' },
    { id: 'stageResearch', key: 'RESEARCH' },
    { id: 'stageDraft', key: 'DRAFT' },
    { id: 'stageReviewImage', key: 'REVIEW_IMAGE' },
];

const STAGE_LABELS = {
    TOPIC: 'Topic',
    RESEARCH: 'Research',
    DRAFT: 'Draft',
    REVIEW_IMAGE: 'Review/Image',
    // Labels kept for historical monitor rows created before the four-stage UI.
    GATHERING: 'Topic',
    RANKING: 'Research',
    DRAFTING: 'Draft',
    DELIVERY: 'Review/Image',
    READY: 'Ready',
    FAILED: 'Failed',
};

const LEGACY_STAGE_KEYS = {
    GATHERING: 'TOPIC',
    RANKING: 'RESEARCH',
    DRAFTING: 'DRAFT',
    DELIVERY: 'REVIEW_IMAGE',
};

let pipelinePollTimer = null;

async function triggerPipelineRun() {
    const btn = document.getElementById('runPipelineBtn');
    const outputBox = document.getElementById('pipelineOutputBox');
    const outputContent = document.getElementById('pipelineOutputContent');
    const statusBadge = document.getElementById('pipelineRunStatus');

    btn.disabled = true;
    btn.innerHTML = '<span class="spinner"></span> Running Pipeline...';
    outputBox.classList.remove('hidden');
    outputContent.textContent = 'Starting the first post-generation run...\nThe LLM service will continue in the background.';
    statusBadge.textContent = 'Running';
    statusBadge.className = 'badge-status running';

    resetStageSteps();
    setStageActive('stageTopic');

    try {
        const resp = await fetch('/pipeline/start', {
            method: 'POST',
        });

        const data = await resp.json();

        if (resp.ok) {
            statusBadge.textContent = 'Accepted';
            statusBadge.className = 'badge-status running';
            outputContent.textContent = JSON.stringify(data, null, 2);
            loadPipelineHistory();
        } else {
            statusBadge.textContent = 'Failed';
            statusBadge.className = 'badge-status failed';
            outputContent.textContent = `Error (${resp.status}):\n${JSON.stringify(data, null, 2)}`;
        }
    } catch (err) {
        statusBadge.textContent = 'Network Error';
        statusBadge.className = 'badge-status failed';
        outputContent.textContent = `Error triggering pipeline: ${err.message}`;
    } finally {
        btn.disabled = false;
        btn.innerHTML = `<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><polygon points="5 3 19 12 5 21 5 3"></polygon></svg> Start First Post`;
    }
}

function resetStageSteps() {
    PIPELINE_STAGES.forEach(({ id }) => {
        const el = document.getElementById(id);
        if (el) el.className = 'stage-step';
    });
}

function setStageActive(stageId) {
    const el = document.getElementById(stageId);
    if (el) el.className = 'stage-step active';
}

function setAllStagesDone() {
    PIPELINE_STAGES.forEach(({ id }) => {
        const el = document.getElementById(id);
        if (el) el.className = 'stage-step done';
    });
}

function syncStageSteps(run) {
    resetStageSteps();
    if (!run) return;

    if (['READY', 'AWAITING_APPROVAL', 'APPROVED', 'POSTED'].includes(run.status)) {
        setAllStagesDone();
        return;
    }

    const stageKey = LEGACY_STAGE_KEYS[run.current_stage] || run.current_stage;
    const stageIndex = PIPELINE_STAGES.findIndex(stage => stage.key === stageKey);
    if (run.status === 'FAILED') {
        if (stageIndex >= 0) {
            PIPELINE_STAGES.slice(0, stageIndex).forEach(({ id }) => {
                document.getElementById(id)?.classList.add('done');
            });
            document.getElementById(PIPELINE_STAGES[stageIndex].id)?.classList.add('failed');
        }
        return;
    }

    if (stageIndex >= 0) {
        PIPELINE_STAGES.slice(0, stageIndex).forEach(({ id }) => {
            document.getElementById(id)?.classList.add('done');
        });
        document.getElementById(PIPELINE_STAGES[stageIndex].id)?.classList.add('active');
    }
}

function schedulePipelineRefresh(runs) {
    if (pipelinePollTimer) clearTimeout(pipelinePollTimer);
    const latest = runs[0];
    const stillRunning = latest && ['GENERATING', 'REGENERATING', 'RUNNING'].includes(latest.status);
    if (stillRunning) {
        pipelinePollTimer = setTimeout(loadPipelineHistory, 3000);
    }
}

async function loadPipelineHistory() {
    const tableBody = document.getElementById('pipelineHistoryTable');
    if (!tableBody) return;

    try {
        const resp = await fetch('/api/pipeline/history');
        if (!resp.ok) return;

        const result = await resp.json();
        const runs = result.history || [];

        syncStageSteps(runs[0]);
        schedulePipelineRefresh(runs);

        if (runs.length === 0) {
            tableBody.innerHTML = '<tr><td colspan="5" class="text-center text-muted py-4">No pipeline runs recorded yet.</td></tr>';
            return;
        }

        tableBody.innerHTML = runs.map(run => {
            const dateStr = run.created_on ? new Date(run.created_on).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : '-';
            const activeStatuses = ['GENERATING', 'READY', 'AWAITING_APPROVAL', 'REGENERATING', 'RUNNING'];
            const statusClass = ['COMPLETED', 'POSTED'].includes(run.status)
                ? 'text-emerald'
                : (activeStatuses.includes(run.status) ? 'text-amber' : 'text-rose');
            const stageLabel = STAGE_LABELS[run.current_stage] || run.current_stage || '-';
            const statusLabel = activeStatuses.includes(run.status) ? stageLabel : run.status;
            return `
                <tr>
                    <td>#${run.id}</td>
                    <td><strong>${escapeHtml(run.topic || 'Auto')}</strong></td>
                    <td><span class="badge-stage">${escapeHtml(stageLabel)}</span></td>
                    <td><span class="${statusClass}" title="Pipeline state: ${escapeHtml(run.status)}">● ${escapeHtml(statusLabel)}</span></td>
                    <td>${dateStr}</td>
                </tr>
            `;
        }).join('');
    } catch (err) {
        console.warn('Failed to load history:', err);
    }
}

function escapeHtml(str) {
    return String(str).replace(/[&<>'"]/g, tag => ({
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        "'": '&#39;',
        '"': '&quot;'
    }[tag] || tag));
}

document.addEventListener('DOMContentLoaded', () => {
    loadPipelineHistory();
});
