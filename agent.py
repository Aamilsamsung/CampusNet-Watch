"""Run on a device connected to the Wi-Fi being monitored."""
import argparse
import json
import os
import platform
import re
import sqlite3
import subprocess
import time
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

REACHABILITY = 'https://www.google.com/generate_204'
DOWNLOAD = 'https://speed.cloudflare.com/__down?bytes=2000000'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


HTTP = urllib.request.build_opener(NoRedirect)


def wireless():
    system = platform.system()
    if system == 'Windows':
        command = ['netsh', 'wlan', 'show', 'interfaces']
    elif system == 'Linux':
        command = ['nmcli', '-t', '--escape', 'no', '-f', 'IN-USE,SIGNAL,SSID',
                   'device', 'wifi', 'list', '--rescan', 'no']
    else:
        raise RuntimeError('Automatic SSID detection supports Windows and Linux with NetworkManager.')
    result = subprocess.run(command, capture_output=True, text=True, errors='replace',
                            timeout=5, check=True)
    if system == 'Windows':
        profiles = re.split(r'^\s*Name\s*:', result.stdout, flags=re.MULTILINE | re.IGNORECASE)
        for profile in profiles:
            ssid = re.search(r'^\s*SSID\s*:\s*(.+)$', profile, re.MULTILINE)
            if ssid:
                signal = re.search(r'^\s*Signal\s*:\s*(\d+)%', profile, re.MULTILINE)
                return ssid[1].strip(), int(signal[1]) if signal else None
    else:
        for line in result.stdout.splitlines():
            active, _, rest = line.partition(':')
            if active == '*':
                signal, _, ssid = rest.partition(':')
                return ssid, int(signal) if signal.isdigit() else None
    return None, None


def download_speed():
    started = time.monotonic()
    transferred = 0
    try:
        req = urllib.request.Request(DOWNLOAD, headers={'Cache-Control': 'no-cache', 'User-Agent': 'CampusNet-Watch/1.0'})
        with HTTP.open(req, timeout=10) as response:
            while transferred < 2_000_000:
                if time.monotonic() - started > 15:
                    return None
                chunk = response.read1(min(65536, 2_000_000 - transferred))
                if not chunk:
                    return None
                transferred += len(chunk)
    except (OSError, urllib.error.URLError):
        return None
    return round(transferred * 8 / (time.monotonic() - started) / 1_000_000, 2)


def measure(ssid, signal, connected, with_speed):
    captured = int(time.time())
    started = time.monotonic()
    ok = False
    if connected:
        try:
            with HTTP.open(REACHABILITY, timeout=8) as response:
                ok = response.status == 204
        except (OSError, urllib.error.URLError):
            pass
    return {
        'ts': captured, 'ok': ok, 'ms': round((time.monotonic() - started) * 1000, 2),
        'ssid': ssid, 'signal': signal, 'download_mbps': download_speed() if ok and with_speed else None,
    }


def upload(conn, url, token):
    for ts, data in conn.execute('SELECT ts,data FROM pending ORDER BY ts LIMIT 60').fetchall():
        req = urllib.request.Request(url + '/api/sample', data=data.encode(), headers={
            'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json',
        })
        try:
            with HTTP.open(req, timeout=10) as response:
                if response.status != 200 or json.load(response).get('ok') is not True:
                    raise ValueError('Unexpected upload response')
        except urllib.error.HTTPError as error:
            if error.code == 400:
                print(f'Server rejected sample {ts}. Check the device clock and agent version.', flush=True)
                continue
            print(f'Upload returned HTTP {error.code}. Queued measurements will retry.', flush=True)
            break
        except (OSError, ValueError):
            print('Upload unavailable. Queued measurements will retry.', flush=True)
            break
        with conn:
            conn.execute('DELETE FROM pending WHERE ts=?', (ts,))


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once', action='store_true', help='Measure and upload once')
    parser.add_argument('--no-speed', action='store_true', help='Skip the download test')
    args = parser.parse_args()
    url = os.environ.get('MONITOR_URL', '').rstrip('/')
    token = os.environ.get('AGENT_TOKEN', '')
    target = os.environ.get('MONITOR_SSID')
    endpoint = urlsplit(url)
    local_http = endpoint.scheme == 'http' and endpoint.hostname in ('127.0.0.1', 'localhost', '::1')
    if (not token or not endpoint.hostname or endpoint.username or endpoint.password
            or endpoint.query or endpoint.fragment or (endpoint.scheme != 'https' and not local_http)):
        parser.error('Set AGENT_TOKEN and an HTTPS MONITOR_URL (loopback HTTP is allowed).')
    queue = Path(os.environ.get('MONITOR_QUEUE', str(Path.home() / '.campusnet-watch.sqlite3')))
    seen_target = False
    next_speed = 0
    next_upload = 0
    with closing(sqlite3.connect(queue)) as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS pending (ts INTEGER PRIMARY KEY, data TEXT NOT NULL)')
        while True:
            started = time.monotonic()
            try:
                ssid, signal = wireless()
            except (OSError, subprocess.SubprocessError, RuntimeError) as error:
                ssid, signal = None, None
                if target:
                    parser.error(f'Cannot verify MONITOR_SSID: {error}')
            connected = not target or ssid == target
            seen_target = seen_target or connected
            if connected or (seen_target and ssid is None):
                data = measure(ssid or target, signal, connected, not args.no_speed and started >= next_speed)
                if data['ok'] and started >= next_speed:
                    next_speed = started + 900
                with conn:
                    conn.execute('INSERT OR IGNORE INTO pending VALUES (?,?)',
                                 (data['ts'] // 60 * 60, json.dumps(data)))
                    conn.execute('DELETE FROM pending WHERE ts < ?', (int(time.time()) - 29 * 86400,))
                print(f"HTTPS check {'passed' if data['ok'] else 'failed'}", flush=True)
            else:
                print('Waiting for the configured Wi-Fi network.', flush=True)
            if args.once or started >= next_upload:
                upload(conn, url, token)
                next_upload = started + 600
            if args.once:
                return
            time.sleep(max(0, 60 - (time.monotonic() - started)))


if __name__ == '__main__':
    run()
