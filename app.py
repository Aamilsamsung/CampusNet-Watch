import csv, hmac, io, math, os, sqlite3, time
from pathlib import Path
from flask import Flask, abort, jsonify, request, send_file

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 8192
BASE = Path(__file__).resolve().parent
DB = os.environ.get('DB_PATH', '/tmp/campusnet.db' if os.environ.get('VERCEL') else str(BASE / 'campus.db'))

def connect():
    conn = sqlite3.connect(DB, timeout=20)
    conn.row_factory = sqlite3.Row
    return conn

def initialize():
    Path(DB).parent.mkdir(parents=True, exist_ok=True)
    with connect() as c:
        c.execute('CREATE TABLE IF NOT EXISTS samples (ts INTEGER PRIMARY KEY, ok INTEGER NOT NULL, ms REAL NOT NULL)')
        c.execute('CREATE TABLE IF NOT EXISTS complaints (ts INTEGER NOT NULL, text TEXT NOT NULL, source TEXT NOT NULL)')
        c.execute('CREATE INDEX IF NOT EXISTS idx_complaints_source_ts ON complaints(source,ts)')

initialize()

def require_token(key):
    token = os.environ.get(key, '')
    if not token or not hmac.compare_digest(request.headers.get('Authorization', ''), 'Bearer ' + token):
        abort(401)

@app.after_request
def safe_headers(resp):
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['X-Frame-Options'] = 'DENY'
    resp.headers['Referrer-Policy'] = 'no-referrer'
    resp.headers['Cache-Control'] = 'no-store'
    return resp

@app.get('/')
def home():
    return send_file(BASE / 'index.html')

@app.get('/health')
def health():
    return jsonify(status='ok')

@app.post('/api/sample')
def sample():
    require_token('AGENT_TOKEN')
    d = request.get_json(silent=True)
    if not isinstance(d, dict): abort(400)
    ok, ms = d.get('ok'), d.get('ms')
    if type(ok) is not bool or type(ms) not in (int,float) or not math.isfinite(ms) or not 0 <= ms <= 60000: abort(400)
    ts = int(time.time()) // 60 * 60
    with connect() as c:
        c.execute('INSERT OR REPLACE INTO samples (ts,ok,ms) VALUES (?,?,?)',(ts,int(ok),ms))
        c.execute('DELETE FROM samples WHERE ts < ?',(ts-30*86400,))
    return jsonify(ok=True)

@app.get('/api/status')
def status():
    with connect() as c:
        rows = c.execute('SELECT ts,ok,ms FROM samples WHERE ts>=? ORDER BY ts',(int(time.time())-86400,)).fetchall()
    return jsonify(samples=[dict(r) for r in rows])

@app.post('/api/complaint')
def complaint():
    d = request.get_json(silent=True)
    if not isinstance(d, dict): abort(400)
    message = d.get('text')
    if not isinstance(message, str) or not 10 <= len(message.strip()) <= 1000: abort(400)
    source = request.remote_addr or 'unknown'
    now = int(time.time())
    with connect() as c:
        if c.execute('SELECT COUNT(*) FROM complaints WHERE source=? AND ts>?',(source,now-3600)).fetchone()[0] >= 3: abort(429)
        c.execute('INSERT INTO complaints (ts,text,source) VALUES (?,?,?)',(now,message.strip(),source))
        c.execute('DELETE FROM complaints WHERE ts < ?',(now-90*86400,))
    return jsonify(ok=True)

@app.get('/api/report')
def report():
    require_token('ADMIN_TOKEN')
    with connect() as c:
        rows = c.execute('SELECT ts,ok,ms FROM samples ORDER BY ts').fetchall()
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(['unix_time','successful','latency_ms'])
    for row in rows: writer.writerow(tuple(row))
    return send_file(io.BytesIO(stream.getvalue().encode('utf-8')),mimetype='text/csv',as_attachment=True,download_name='network-report.csv')
