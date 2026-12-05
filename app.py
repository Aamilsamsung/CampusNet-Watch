import csv
import hashlib
import hmac
import io
import json
import math
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file
from werkzeug.middleware.proxy_fix import ProxyFix

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 8192
BASE = Path(__file__).resolve().parent
DB = os.environ.get('DB_PATH', '/tmp/campusnet.db' if os.environ.get('VERCEL') else str(BASE / 'campus.db'))
DATABASE_URL = os.environ.get('DATABASE_URL')
if os.environ.get('RENDER'):
    if not DATABASE_URL:
        raise RuntimeError('DATABASE_URL is required on Render')
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1)


@contextmanager
def connect(lock=None):
    if DATABASE_URL:
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=8) as conn:
            if lock is not None:
                conn.execute('SELECT pg_advisory_xact_lock(%s)', (lock,))
            yield lambda sql, params=(): conn.execute(sql.replace('?', '%s'), params)
    else:
        Path(DB).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                if lock is not None:
                    conn.execute('BEGIN IMMEDIATE')
                yield conn.execute
        finally:
            conn.close()


def initialize():
    with connect(lock=1) as sql:
        sql('CREATE TABLE IF NOT EXISTS samples (ts INTEGER PRIMARY KEY, ok INTEGER NOT NULL, ms REAL NOT NULL)')
        sql('CREATE TABLE IF NOT EXISTS complaints (ts INTEGER NOT NULL, text TEXT NOT NULL, source TEXT NOT NULL)')
        sql('CREATE INDEX IF NOT EXISTS idx_complaints_source_ts ON complaints(source, ts)')
        sql('CREATE TABLE IF NOT EXISTS probe_details (ts INTEGER PRIMARY KEY REFERENCES samples(ts) ON DELETE CASCADE, download_mbps REAL, signal INTEGER, ssid TEXT)')
        # IDs stay stable for legacy complaints, including same-second submissions.
        if DATABASE_URL:
            sql('ALTER TABLE complaints ADD COLUMN IF NOT EXISTS id TEXT')
            sql("UPDATE complaints SET id = md5(random()::text || ctid::text) WHERE id IS NULL")
            sql("ALTER TABLE complaints ADD COLUMN IF NOT EXISTS state TEXT NOT NULL DEFAULT 'open'")
        else:
            columns = {r['name'] for r in sql('PRAGMA table_info(complaints)')}
            if 'id' not in columns:
                sql('ALTER TABLE complaints ADD COLUMN id TEXT')
            sql('UPDATE complaints SET id=lower(hex(randomblob(16))) WHERE id IS NULL')
            if 'state' not in columns:
                sql("ALTER TABLE complaints ADD COLUMN state TEXT NOT NULL DEFAULT 'open'")
        sql('CREATE UNIQUE INDEX IF NOT EXISTS idx_complaints_id ON complaints(id)')
        sql('CREATE TABLE IF NOT EXISTS email_log (day INTEGER PRIMARY KEY, sent_at INTEGER NOT NULL, state TEXT NOT NULL)')


initialize()


def require_token(key):
    token = os.environ.get(key, '')
    supplied = request.headers.get('Authorization', '').encode()
    if not token or not hmac.compare_digest(supplied, ('Bearer ' + token).encode()):
        abort(401)


def payload():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    return data


def valid_number(value, upper):
    return type(value) in (int, float) and 0 <= value <= upper and math.isfinite(value)


@app.after_request
def safe_headers(response):
    response.headers.update({
        'X-Content-Type-Options': 'nosniff',
        'X-Frame-Options': 'DENY',
        'Referrer-Policy': 'no-referrer',
        'Cache-Control': 'no-store',
        'Content-Security-Policy': "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
    })
    return response


@app.get('/')
def home():
    return send_file(BASE / 'index.html')


@app.get('/assets/dashboard.js')
def dashboard_script():
    return send_file(BASE / 'dashboard.js', mimetype='application/javascript')


@app.get('/health')
def health():
    with connect() as sql:
        sql('SELECT 1 FROM samples LIMIT 1')
    return jsonify(status='ok')


SAMPLES = ('SELECT s.ts, s.ok, s.ms, p.download_mbps, p.signal, p.ssid '
           'FROM samples s LEFT JOIN probe_details p ON s.ts=p.ts')


@app.post('/api/sample')
def sample():
    require_token('AGENT_TOKEN')
    data = payload()
    ok, ms = data.get('ok'), data.get('ms')
    speed, signal, ssid = (data.get(key) for key in ('download_mbps', 'signal', 'ssid'))
    now = int(time.time())
    ts = data.get('ts', now)
    if (type(ok) is not bool or not valid_number(ms, 60000)
            or type(ts) is not int or not now - 30 * 86400 <= ts <= now + 120
            or (speed is not None and (not ok or not valid_number(speed, 100000)))
            or (signal is not None and (type(signal) is not int or not 0 <= signal <= 100))
            or (ssid is not None and (not isinstance(ssid, str) or not 1 <= len(ssid) <= 64))):
        abort(400)
    ts = min(ts, now) // 60 * 60
    with connect() as sql:
        inserted = sql('INSERT INTO samples (ts,ok,ms) VALUES (?,?,?) ON CONFLICT (ts) DO NOTHING',
                       (ts, int(ok), ms)).rowcount
        if inserted:
            sql('INSERT INTO probe_details VALUES (?,?,?,?)', (ts, speed, signal, ssid))
        cutoff = now - 30 * 86400
        sql('DELETE FROM probe_details WHERE ts < ?', (cutoff,))
        sql('DELETE FROM samples WHERE ts < ?', (cutoff,))
    return jsonify(ok=True)


@app.get('/api/status')
def status():
    with connect() as sql:
        rows = sql(SAMPLES + ' WHERE s.ts>=? ORDER BY s.ts', (int(time.time())-86400,)).fetchall()
    return jsonify(samples=[dict(row) for row in rows])


@app.post('/api/complaint')
def complaint():
    message = payload().get('text')
    if not isinstance(message, str) or not 10 <= len(message.strip()) <= 1000 or '\x00' in message:
        abort(400)
    source = hashlib.sha256((request.remote_addr or 'unknown').encode()).hexdigest()
    now = int(time.time())
    report_id = uuid.uuid4().hex
    with connect(lock=2) as sql:
        if sql('SELECT COUNT(*) AS n FROM complaints WHERE source=? AND ts>?',
               (source, now-3600)).fetchone()['n'] >= 3:
            abort(429)
        sql('INSERT INTO complaints (ts,text,source,id,state) VALUES (?,?,?,?,?)',
            (now, message.strip(), source, report_id, 'open'))
        sql("DELETE FROM complaints WHERE ts < ? AND state='resolved'", (now-90*86400,))
    return jsonify(ok=True, id=report_id)


@app.get('/api/admin/issues')
def issues():
    require_token('ADMIN_TOKEN')
    before = request.args.get('before', '')
    with connect() as sql:
        base = 'SELECT id,ts,text,state FROM complaints'
        if before:
            stamp, _, issue_id = before.partition('.')
            if not re.fullmatch(r'[0-9]{1,10}', stamp) or not re.fullmatch(r'[a-f0-9]{32}', issue_id):
                abort(400)
            rows = sql(base + ' WHERE ts < ? OR (ts = ? AND id < ?) ORDER BY ts DESC,id DESC LIMIT 101',
                       (int(stamp), int(stamp), issue_id)).fetchall()
        else:
            rows = sql(base + ' ORDER BY ts DESC,id DESC LIMIT 101').fetchall()
    last = rows[99] if len(rows) > 100 else None
    return jsonify(issues=[dict(row) for row in rows[:100]],
                   next=f"{last['ts']}.{last['id']}" if last else None,
                   email_enabled=bool(email_settings()))


@app.patch('/api/admin/issues/<issue_id>')
def update_issue(issue_id):
    require_token('ADMIN_TOKEN')
    state = payload().get('state')
    if state not in ('open', 'resolved'):
        abort(400)
    with connect() as sql:
        if not sql('UPDATE complaints SET state=? WHERE id=?', (state, issue_id)).rowcount:
            abort(404)
    return jsonify(ok=True)


@app.get('/api/report')
def report():
    require_token('ADMIN_TOKEN')
    with connect() as sql:
        rows = sql(SAMPLES + ' ORDER BY s.ts').fetchall()
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(['unix_time', 'successful', 'latency_ms', 'download_mbps', 'wifi_signal_percent'])
    for row in rows:
        writer.writerow([row[key] for key in ('ts', 'ok', 'ms', 'download_mbps', 'signal')])
    return send_file(io.BytesIO(stream.getvalue().encode()), mimetype='text/csv',
                     as_attachment=True, download_name='network-report.csv')


def email_settings():
    if os.environ.get('EMAIL_ENABLED') != 'true':
        return None
    settings = tuple(os.environ.get(key, '') for key in ('RESEND_API_KEY', 'EMAIL_FROM', 'EMAIL_TO'))
    address = r'[^\s,@;<>]+@[^\s,@;<>]+\.[^\s,@;<>]+'
    if settings[0] and all(re.fullmatch(address, value) for value in settings[1:]):
        return settings
    return None


@app.post('/api/admin/digest')
def digest():
    require_token('ADMIN_TOKEN')
    settings = email_settings()
    if not settings:
        abort(503)
    api_key, sender, recipient = settings
    now = int(time.time())
    day = now // 86400
    with connect() as sql:
        reserved = sql("INSERT INTO email_log VALUES (?,?,'pending') ON CONFLICT (day) DO NOTHING",
                       (day, now)).rowcount
        if not reserved:
            abort(429)
        checks = sql('SELECT COUNT(*) AS n, COALESCE(SUM(ok),0) AS successes FROM samples WHERE ts>=?',
                     (now-86400,)).fetchone()
        count = sql("SELECT COUNT(*) AS n FROM complaints WHERE state='open'").fetchone()['n']
    message = (f"Last 24 hours: {checks['successes']} successful HTTPS checks out of {checks['n']} recorded.\n"
               f"Open campus Wi-Fi reports: {count}.\n")
    email = urllib.request.Request('https://api.resend.com/emails', method='POST', headers={
        'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json',
        'User-Agent': 'CampusNet-Watch/1.0', 'Idempotency-Key': f'campusnet-digest-{day}',
    }, data=json.dumps({'from': sender, 'to': [recipient], 'subject': 'CampusNet Watch daily digest',
                         'text': message}).encode())
    state = 'accepted'
    try:
        with urllib.request.urlopen(email, timeout=8) as response:
            if response.status not in (200, 201, 202):
                state = 'unconfirmed'
    except (OSError, urllib.error.URLError):
        state = 'unconfirmed'
    with connect() as sql:
        sql('UPDATE email_log SET state=? WHERE day=?', (state, day))
    if state != 'accepted':
        return jsonify(error='Email acceptance could not be confirmed. Another attempt is available next UTC day.'), 502
    return jsonify(ok=True)
