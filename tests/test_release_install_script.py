import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile

ROOT=Path(__file__).resolve().parents[1]


def environment(tmp_path):
    archive=tmp_path/'release.tar.gz'
    with tarfile.open(archive,'w:gz') as bundle:
        data=b'# fixture\n';entry=tarfile.TarInfo('xr-h1-lerobot/tools/setup.py');entry.size=len(data);bundle.addfile(entry,io.BytesIO(data))
    engine=tmp_path/'engine.py'
    engine.write_text('''import argparse,shutil,sys
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--package',type=Path);p.add_argument('--dest',type=Path);p.add_argument('--python');p.add_argument('--no-service',action='store_true');a=p.parse_args()
if a.dest.exists() and not (a.dest/'tools/setup.py').exists():sys.exit('unrelated destination')
shutil.copytree(a.package,a.dest,dirs_exist_ok=True)
''')
    venv=tmp_path/'official environment';(venv/'bin').mkdir(parents=True)
    python=venv/'bin/python';python.write_text('#!/bin/bash\nexec '+str(sys.executable)+' "$@"\n');python.chmod(0o755)
    binary=tmp_path/'bin';binary.mkdir();curl=binary/'curl'
    curl.write_text('''#!/usr/bin/python3
import os,sys,json,shutil,hashlib
from pathlib import Path
args=sys.argv[1:];target=Path(args[args.index('-o')+1]);url=args[-1]
with open(os.environ['XR_TEST_CURL_LOG'],'a') as f:f.write(url+'\\n')
archive=Path(os.environ['XR_TEST_ARCHIVE']);engine=Path(os.environ['XR_TEST_ENGINE'])
if url.endswith('/releases/latest'):target.write_text(json.dumps({'tag_name':'v0.2.1','draft':False,'prerelease':False}))
elif url.endswith('/install_release.py'):shutil.copyfile(engine,target)
elif url.endswith('/SHA256SUMS'):
 target.write_text(('0'*64 if os.environ.get('XR_BAD_SUM') else hashlib.sha256(engine.read_bytes()).hexdigest())+'  install_release.py\\n'+hashlib.sha256(archive.read_bytes()).hexdigest()+'  xr-h1-lerobot-trainer.tar.gz\\n')
else:shutil.copyfile(archive,target)
''');curl.chmod(0o755)
    return {**os.environ,'H1_LEROBOT_VENV':str(venv),'PATH':str(binary)+':/usr/bin:/bin',
            'XR_TEST_ARCHIVE':str(archive),'XR_TEST_ENGINE':str(engine),'XR_TEST_CURL_LOG':str(tmp_path/'curl.log')}


def call(tmp_path,env,*args):
    return subprocess.run(['bash',str(ROOT/'install.sh'),'--dest',str(tmp_path/'installed'),
                           '--no-service',*args],env=env,capture_output=True,text=True)


def test_default_resolves_latest_once_and_downloads_pinned_package(tmp_path):
    result=call(tmp_path,environment(tmp_path))
    assert result.returncode==0,result.stderr
    assert (tmp_path/'installed/tools/setup.py').exists()
    urls=(tmp_path/'curl.log').read_text()
    assert '/releases/latest' in urls and '/releases/download/v0.2.1/xr-h1-lerobot-trainer.tar.gz' in urls


def test_explicit_old_tag_uses_bootstrap_engine_from_its_own_version(tmp_path):
    result=call(tmp_path,environment(tmp_path),'--tag','v0.2.0')
    assert result.returncode==0,result.stderr
    urls=(tmp_path/'curl.log').read_text()
    assert '/v0.2.0/xr-h1-lerobot-trainer.tar.gz' in urls
    assert '/v0.2.1/install_release.py' in urls


def test_unrelated_destination_is_not_overwritten(tmp_path):
    env=environment(tmp_path);dest=tmp_path/'installed';dest.mkdir();(dest/'keep').write_text('keep')
    assert call(tmp_path,env).returncode!=0
    assert (dest/'keep').read_text()=='keep'


def test_checksum_failure_never_runs_installer(tmp_path):
    env=environment(tmp_path);env['XR_BAD_SUM']='1'
    assert call(tmp_path,env).returncode!=0
    assert not (tmp_path/'installed').exists()


def test_archive_traversal_rejected(tmp_path):
    env=environment(tmp_path)
    with tarfile.open(env['XR_TEST_ARCHIVE'],'w:gz') as bundle:
        data=b'bad';entry=tarfile.TarInfo('../outside');entry.size=len(data);bundle.addfile(entry,io.BytesIO(data))
    assert call(tmp_path,env).returncode!=0
    assert not (tmp_path/'outside').exists()
