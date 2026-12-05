const byId = id => document.getElementById(id);
const now = () => Math.floor(Date.now() / 1000);
const date = stamp => new Date(stamp * 1000).toLocaleString();
let token = '';
let cursor = null;

function element(tag, text, className) {
    const node = document.createElement(tag);
    node.textContent = text;
    if (className) node.className = className;
    return node;
}

function card(label, value, note) {
    const panel = element('section', '', 'panel');
    panel.append(element('small', label), element('div', value, 'metric'), element('p', note, 'hint'));
    return panel;
}

function plot(id, samples, key) {
    const canvas = byId(id);
    const ctx = canvas.getContext('2d');
    const {width, height} = canvas;
    const values = samples.filter(sample => sample.ok && sample[key] != null);
    const max = Math.max(1, ...values.map(sample => sample[key])) * 1.1;
    const left = 46, top = 15, right = width - 18, bottom = height - 28;
    const current = now();
    ctx.clearRect(0, 0, width, height);
    ctx.font = '16px system-ui';
    ctx.fillStyle = '#b0beb6';
    ctx.strokeStyle = '#33423a';
    for (let line = 0; line <= 4; line++) {
        const y = top + (bottom - top) * line / 4;
        ctx.beginPath();
        ctx.moveTo(left, y);
        ctx.lineTo(right, y);
        ctx.stroke();
        if (values.length) ctx.fillText((max * (1 - line / 4)).toFixed(max < 10 ? 1 : 0), 2, y + 5);
    }
    ctx.fillText('24h ago', left, height - 5);
    ctx.fillText('Now', right - 32, height - 5);
    if (!values.length) {
        ctx.fillText('No measurements in this window', width / 2 - 124, height / 2);
        return;
    }
    ctx.fillStyle = ctx.strokeStyle = '#a9efb2';
    ctx.lineWidth = 2;
    let previous;
    for (const sample of samples) {
        if (!sample.ok) {
            previous = null;
            continue;
        }
        if (sample[key] == null) continue;
        const x = left + (right - left) * Math.max(0, Math.min(1, 1 - (current - sample.ts) / 86400));
        const y = bottom - (bottom - top) * sample[key] / max;
        if (previous && sample.ts - previous.ts <= (key === 'ms' ? 120 : 1200)) {
            ctx.beginPath();
            ctx.moveTo(previous.x, previous.y);
            ctx.lineTo(x, y);
            ctx.stroke();
        }
        ctx.fillRect(x - 2, y - 2, 4, 4);
        previous = {x, y, ts: sample.ts};
    }
}

function render(samples) {
    const last = samples.at(-1);
    const good = samples.filter(sample => sample.ok);
    const recentSpeed = good.filter(sample => sample.download_mbps != null).at(-1);
    const failed = samples.filter(sample => !sample.ok).reverse();
    const fresh = last && now() - last.ts < 720;
    const badge = byId('network-status');
    badge.dataset.state = fresh ? (last.ok ? 'online' : 'failed') : 'unknown';
    badge.textContent = fresh ? (last.ok ? 'Latest check passed' : 'Latest check failed') : 'No recent checks';
    byId('metrics').replaceChildren(
        card('Observed availability', samples.length ? (good.length / samples.length * 100).toFixed(1) + '%' : '—', 'Successful share of recorded checks'),
        card('Average HTTPS response', good.length ? Math.round(good.reduce((sum, s) => sum + s.ms, 0) / good.length) + ' ms' : '—', 'Successful checks in 24 hours'),
        card('Latest download', recentSpeed ? recentSpeed.download_mbps + ' Mbps' : '—', recentSpeed ? date(recentSpeed.ts) : 'Awaiting a completed download test'),
        card('Wi-Fi signal', fresh && last.signal != null ? last.signal + '%' : '—', fresh && last.ssid ? last.ssid : 'Reported by the monitoring device'),
        card('Failed checks', samples.length ? String(failed.length) : '—', 'Recorded in the last 24 hours'),
        card('Monitoring device', fresh ? 'Reporting' : 'No recent data', last ? date(last.ts) : 'Awaiting first measurement'),
    );
    byId('coverage').textContent = samples.length + ' / 1,440';
    byId('coverage-bar').value = samples.length;
    byId('last-check').textContent = last ? 'Last recorded check · ' + date(last.ts) : 'Start the agent on the campus Wi-Fi to record measurements.';
    const rows = byId('rows');
    rows.replaceChildren();
    if (!failed.length) {
        const cell = element('td', samples.length ? 'No failures in recorded checks' : 'Waiting for monitoring data');
        cell.colSpan = 2;
        rows.insertRow().append(cell);
    }
    for (const sample of failed.slice(0, 8)) {
        rows.insertRow().append(element('td', date(sample.ts)), element('td', 'Failed'));
    }
    plot('latency', samples, 'ms');
    plot('speed', samples, 'download_mbps');
}

async function refresh() {
    try {
        const response = await fetch('/api/status');
        if (!response.ok) throw new Error();
        render((await response.json()).samples);
    } catch {
        const badge = byId('network-status');
        badge.dataset.state = 'unknown';
        badge.textContent = 'Dashboard data unavailable';
    }
}

byId('complaint-form').addEventListener('submit', async event => {
    event.preventDefault();
    const button = event.submitter;
    button.disabled = true;
    const message = byId('message');
    try {
        const response = await fetch('/api/complaint', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({text: byId('complaint-text').value}),
        });
        if (response.ok) {
            const result = await response.json();
            message.textContent = 'Report received. Reference ' + result.id + '.';
            event.target.reset();
        } else {
            message.textContent = response.status === 429 ? 'Submission limit reached. Try again later.' : 'Could not save the report. Check the description and try again.';
        }
    } catch {
        message.textContent = 'Connection lost. Try submitting again.';
    } finally {
        button.disabled = false;
    }
});

function signOut() {
    token = '';
    cursor = null;
    byId('admin').hidden = true;
    byId('issues').replaceChildren();
    byId('admin-form').hidden = false;
}

async function adminRequest(path, options = {}) {
    const response = await fetch(path, {
        ...options,
        headers: {Authorization: 'Bearer ' + token, ...options.headers},
    });
    if (response.status === 401) {
        signOut();
        throw new Error('Admin access was denied. Check your token.');
    }
    return response;
}

const adminMessage = text => { byId('admin-message').textContent = text; };

async function loadIssues(append = false) {
    const response = await adminRequest('/api/admin/issues' + (append ? '?before=' + encodeURIComponent(cursor) : ''));
    if (!response.ok) throw new Error('Could not load reports.');
    const data = await response.json();
    const list = byId('issues');
    if (!append) list.replaceChildren();
    byId('digest').hidden = !data.email_enabled;
    byId('email-state').textContent = data.email_enabled ? 'One digest attempt per UTC day to the configured recipient.' : 'Email delivery is disabled.';
    cursor = data.next;
    byId('more').hidden = !cursor;
    if (!append && !data.issues.length) list.append(element('p', 'No reports submitted.'));
    for (const issue of data.issues) {
        const item = element('article', '', 'issue');
        const details = element('div', '');
        const label = element('small', '');
        function setState(state) {
            issue.state = state;
            label.textContent = date(issue.ts) + ' · ' + (state === 'open' ? 'Open' : 'Resolved') + ' · ' + issue.id;
            action.textContent = state === 'open' ? 'Mark resolved' : 'Reopen';
        }
        const action = element('button', '', 'button secondary');
        setState(issue.state);
        details.append(label, element('p', issue.text));
        action.addEventListener('click', () => withButton(action, async () => {
            const state = issue.state === 'open' ? 'resolved' : 'open';
            const response = await adminRequest('/api/admin/issues/' + issue.id, {
                method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({state}),
            });
            if (!response.ok) throw new Error('Could not update the report.');
            setState(state);
            adminMessage('Report updated.');
        }));
        item.append(details, action);
        list.append(item);
    }
}

async function withButton(button, work) {
    button.disabled = true;
    adminMessage('');
    try {
        await work();
    } catch (error) {
        adminMessage(error.message || 'Request failed.');
    } finally {
        button.disabled = false;
    }
}

byId('admin-form').addEventListener('submit', event => {
    event.preventDefault();
    token = byId('admin-token').value.trim();
    event.target.reset();
    withButton(event.submitter, async () => {
        await loadIssues();
        byId('admin-form').hidden = true;
        byId('admin').hidden = false;
    });
});
byId('logout').addEventListener('click', () => { signOut(); adminMessage('Signed out.'); });
byId('more').addEventListener('click', event => withButton(event.currentTarget, () => loadIssues(true)));
byId('csv').addEventListener('click', event => withButton(event.currentTarget, async () => {
    const response = await adminRequest('/api/report');
    if (!response.ok) throw new Error('Could not download the CSV.');
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement('a');
    link.href = url;
    link.download = 'network-report.csv';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}));
byId('digest').addEventListener('click', event => {
    if (!window.confirm('Send the daily digest to the configured recipient?')) return;
    withButton(event.currentTarget, async () => {
        const response = await adminRequest('/api/admin/digest', {method: 'POST'});
        if (response.status === 429) throw new Error('A digest was already attempted today.');
        if (response.status === 502) throw new Error((await response.json()).error);
        if (!response.ok) throw new Error('Email delivery is unavailable.');
        adminMessage('The email provider accepted the digest.');
    });
});

refresh();
setInterval(refresh, 60000);
