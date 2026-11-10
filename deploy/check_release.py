"""Check publishable Git files for credentials and private runtime artifacts."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
files = subprocess.check_output(
    ['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard'], cwd=ROOT
).decode().split('\0')
patterns = [
    re.compile(rb'(?:ghp|gho|ghu|ghs|github_pat)_[A-Za-z0-9_]{30,}'),
    re.compile(rb'AIza[0-9A-Za-z_-]{35}'),
    re.compile(rb'[A-Za-z0-9_-]{23,30}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{25,}'),
    re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----'),
    re.compile(rb'AKIA[0-9A-Z]{16}'),
]
private_names = {'config.txt', 'discord-token.txt', 'cookies.txt', 'youtube-cookies.txt', '.env'}
issues = []
for name in sorted(set(files) - {''}):
    path = ROOT / name
    if not path.is_file():
        continue
    parts = Path(name).parts
    if path.name in private_names or parts[0] in {'data', 'logs', 'playlists', '.venv'} or name.endswith(('.tar.gz', '.zip')):
        issues.append(f'{name}: private runtime file included')
        continue
    data = path.read_bytes()
    if any(pattern.search(data) for pattern in patterns):
        issues.append(f'{name}: possible credential (value suppressed)')
if issues:
    raise SystemExit('\n'.join(issues))
print(f'PASS: {len(set(files) - {""})} publishable files checked; no credential patterns or private runtime files')
