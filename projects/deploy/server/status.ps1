#Requires -Version 7.3
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '../../../tools/remote.ps1')
$command = @'
set -eu
date -u
nproc
free -h
df -h /var/lib/tarkov-feed
readlink -f /opt/tarkov-manager/live
systemctl show tarkov-web.service tarkov-refresh.service tarkov-refresh.timer -p Id -p ActiveState -p Result -p MemoryCurrent -p MemoryPeak -p NRestarts -p LastTriggerUSec -p NextElapseUSecRealtime
curl -fsS --max-time 5 -H 'Host: __PUBLIC_HOST__' http://127.0.0.1:18766/health
echo
cd /opt/tarkov-manager/live
sudo -n -u tarkov-feed env PYTHONPATH="$PWD/src" /opt/tarkov-manager/runtime/bin/python -B - <<'PY'
import json, sqlite3
from pathlib import Path
from contextlib import closing
from tarkov_server import history
root=Path('/var/lib/tarkov-feed')
path=root/history.DB_NAME
print('Storage',history.capacity(path))
print('Generation',(root/'current').resolve().name)
print('Published',json.loads((root/'current/manifest.json').read_bytes())['received'])
print('Generation bytes',sum(file.stat().st_size for gen in root.glob("gen-*") for file in gen.iterdir() if file.is_file()))
with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=5)) as db:
    print('Recent UTC, items, new snapshots', db.execute("select datetime(received/1000,'unixepoch'),items,accepted from scans order by received desc limit 5").fetchall())
    print('Items checked, successful by mode',db.execute("select mode,count(*),sum(ok) from polled group by mode").fetchall())
    print('Reusable bytes',db.execute("pragma page_size").fetchone()[0]*db.execute("pragma freelist_count").fetchone()[0])
    print('Active series',db.execute("select mode,count(*) from series group by mode").fetchall())
    print('Oldest UTC',db.execute("select datetime(min(observed)/1000,'unixepoch') from samples").fetchone()[0])
PY
'@
Invoke-TarkovRemote -RemoteCommand ($command.Replace('__PUBLIC_HOST__', (Get-TarkovPublicHost)))
if ($LASTEXITCODE -ne 0) {throw "Server check failed ($LASTEXITCODE)"}
