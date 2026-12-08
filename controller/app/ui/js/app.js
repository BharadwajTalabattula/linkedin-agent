// Controller App Main Initialization

async function checkSystemHealth() {
    // 1. Controller Pill
    const ctrlPill = document.getElementById('controllerPill');
    ctrlPill.querySelector('.dot').className = 'dot online';

    // 2. Connector Pill (Port 8003)
    const connPill = document.getElementById('connectorPill');
    try {
        const resp = await fetch('/api/connector/health');
        const data = await resp.json();
        if (data.status === 'ok') {
            connPill.querySelector('.dot').className = 'dot online';
            connPill.querySelector('span:last-child').textContent = 'Connector:8003';
        } else {
            connPill.querySelector('.dot').className = 'dot offline';
            connPill.querySelector('span:last-child').textContent = 'Connector: Offline';
        }
    } catch {
        connPill.querySelector('.dot').className = 'dot offline';
        connPill.querySelector('span:last-child').textContent = 'Connector: Offline';
    }

    // 3. PostgreSQL Database
    const dbPill = document.getElementById('dbPill');
    try {
        const resp = await fetch('/api/connector/linkedin/status');
        if (resp.ok) {
            dbPill.querySelector('.dot').className = 'dot online';
        } else {
            dbPill.querySelector('.dot').className = 'dot offline';
        }
    } catch {
        dbPill.querySelector('.dot').className = 'dot offline';
    }
}

document.addEventListener('DOMContentLoaded', () => {
    checkSystemHealth();
    setInterval(checkSystemHealth, 15000);
});
