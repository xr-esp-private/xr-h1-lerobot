"""Deploy explicit Python source files over SSH with backup and rollback.

Run from WSL/Linux; see DEPLOY.md, field patch deployment.
"""
import argparse,base64,hashlib,json,subprocess
from pathlib import Path
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--host',required=True,help='SSH target, e.g. xrrobot@192.168.3.32')
parser.add_argument('files',nargs='+',help='Repo-relative Python source files to deploy')
args=parser.parse_args()
root=Path(__file__).resolve().parents[1]
files=[]
for name in args.files:
    path=Path(name)
    if (path.is_absolute() or '..' in path.parts or path.suffix!='.py'
        or path.parts[:2]!=('src','xr_lerobot')):
        parser.error('Only src/xr_lerobot/**/*.py source patches are supported')
    if not (root/path).resolve().is_relative_to(root):parser.error('Source escapes repository')
    files.append(path.as_posix())
payload={}
for f in files:
    content=(root/f).read_bytes().replace(b'\r\n',b'\n')
    compile(content,f,'exec')
    payload[f]=base64.b64encode(content).decode()
remote=r"""
import base64,hashlib,json,subprocess,tarfile,time,urllib.request
from pathlib import Path
from datetime import datetime
payload=PAYLOAD
root=Path.home()/'xr-h1-lerobot'
def healthy():
    for attempt in range(30):
        try:
            with urllib.request.urlopen('http://127.0.0.1:8092/api/v1/health',timeout=2) as response:health=json.load(response)
            if health.get('ok') and health.get('source_root')==str(root):
                subprocess.run(['systemctl','--user','is-active','xr-lerobot'],check=True)
                return health
        except Exception:pass
        time.sleep(1)
    raise RuntimeError('service health check failed')
backup=root/'var/upgrades'/('patch-'+datetime.now().strftime('%Y%m%d%H%M%S%f'))
backup.mkdir(parents=True)
for name,value in payload.items():
    content=base64.b64decode(value)
    compile(content,name,'exec')
    assert (root/name).is_file(), name
    assert (root/name).resolve().is_relative_to(root.resolve()), name
    assert not (root/name).is_symlink(), name
with tarfile.open(backup/'original.tgz','w:gz') as tar:
    for name in payload:tar.add(root/name,arcname=name)
try:
    subprocess.run(['systemctl','--user','stop','xr-lerobot'],check=True)
    for name,value in payload.items():(root/name).write_bytes(base64.b64decode(value))
    subprocess.run([str(Path.home()/'.venvs/h1-lerobot/bin/python'),'-m','py_compile',*[str(root/f) for f in payload]],check=True)
    subprocess.run(['systemctl','--user','start','xr-lerobot'],check=True)
    health=healthy()
    hashes={name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in payload}
    for name,value in payload.items():assert hashes[name]==hashlib.sha256(base64.b64decode(value)).hexdigest()
    result={'ok':True,'backup':str(backup/'original.tgz'),'hashes':hashes,'health':health}
    (backup/'result.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result))
except BaseException:
    subprocess.run(['systemctl','--user','stop','xr-lerobot'],check=False)
    with tarfile.open(backup/'original.tgz','r:gz') as tar:
        for name in payload:
            (root/name).write_bytes(tar.extractfile(name).read())
    subprocess.run(['systemctl','--user','start','xr-lerobot'],check=True)
    healthy()
    print(json.dumps({'rollback_ok':True,'backup':str(backup)}),flush=True)
    raise
""".replace('PAYLOAD',repr(payload),1)
result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8',args.host,'python3 -'],input=remote,text=True,capture_output=True)
logs=root/'var/checks/deploy-patch'
logs.mkdir(parents=True,exist_ok=True)
from datetime import datetime
(logs/(datetime.now().strftime('%Y%m%d%H%M%S%f')+'.log')).write_text(result.stdout+result.stderr)
print(result.stdout)
print(result.stderr)
raise SystemExit(result.returncode)
