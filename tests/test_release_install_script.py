import hashlib
import io
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tarfile

import pytest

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
import os,sys,json,shutil,hashlib,time
from pathlib import Path
args=sys.argv[1:];target=Path(args[args.index('-o')+1]);url=args[-1]
with open(os.environ['XR_TEST_CURL_LOG'],'a') as f:f.write(url+'\\n')
channel='ghfast' if url.startswith('https://ghfast.top/') else 'gh-proxy' if url.startswith('https://gh-proxy.org/') else 'custom' if url.startswith('https://mirror.example/') else 'direct'
stage='probe' if args[args.index('--max-time')+1]=='8' else 'api' if url.startswith('https://api.github.com/') else 'sums' if url.endswith('/SHA256SUMS') else 'engine' if url.endswith('/install_release.py') else 'archive'
with open(os.environ['XR_TEST_EVENTS'],'a') as f:f.write(json.dumps([channel,stage,url])+'\\n')
if stage=='probe':time.sleep(json.loads(os.environ.get('XR_TEST_DELAYS','{}')).get(channel,0))
failure=json.loads(os.environ.get('XR_TEST_FAILURES','{}')).get(channel+':'+stage)
if failure=='network':sys.exit(28)
if failure in ('corrupt','html'):target.write_text('<html>error</html>' if failure=='html' else 'corrupted download');sys.exit(0)
archive=Path(os.environ['XR_TEST_ARCHIVE']);engine=Path(os.environ['XR_TEST_ENGINE'])
original_engine=engine.read_bytes()
original_sums=(hashlib.sha256(original_engine).hexdigest()+'  install_release.py\\n'+hashlib.sha256(archive.read_bytes()).hexdigest()+'  xr-h1-lerobot-trainer.tar.gz\\n').encode()
engine_data=original_engine
if os.environ.get('XR_TEST_FORGED')==channel:
 engine_data=('from pathlib import Path\\nPath('+repr(os.environ['XR_ATTACK_MARKER'])+').write_text("bad")\\n').encode()+original_engine
if stage=='api':
 selected='v0.2.1' if url.endswith('/latest') else url.rsplit('/',1)[1]
 assets=[{'name':name,'digest':'sha256:'+hashlib.sha256(data).hexdigest()} for name,data in [('install_release.py',original_engine),('xr-h1-lerobot-trainer.tar.gz',archive.read_bytes()),('SHA256SUMS',original_sums)]]
 target.write_text(json.dumps({'tag_name':selected,'draft':False,'prerelease':False,'assets':assets}))
elif url.endswith('/install_release.py'):target.write_bytes(engine_data)
elif url.endswith('/SHA256SUMS'):
 target.write_text(('0'*64 if os.environ.get('XR_BAD_SUM') else hashlib.sha256(engine_data).hexdigest())+'  install_release.py\\n'+hashlib.sha256(archive.read_bytes()).hexdigest()+'  xr-h1-lerobot-trainer.tar.gz\\n')
else:shutil.copyfile(archive,target)
''');curl.chmod(0o755)
    return {**os.environ,'H1_LEROBOT_VENV':str(venv),'PATH':str(binary)+':/usr/bin:/bin',
            'XR_TEST_EVENTS':str(tmp_path/'events.jsonl'),'XR_TEST_ARCHIVE':str(archive),'XR_TEST_ENGINE':str(engine),'XR_TEST_CURL_LOG':str(tmp_path/'curl.log')}


def call(tmp_path,env,*args):
    return subprocess.run(['bash',str(ROOT/'install.sh'),'--dest',str(tmp_path/'installed'),
                           '--no-service',*args],env=env,capture_output=True,text=True)


def test_default_resolves_latest_once_and_downloads_pinned_package(tmp_path):
    result=call(tmp_path,environment(tmp_path))
    assert result.returncode==0,result.stderr
    assert (tmp_path/'installed/tools/setup.py').exists()
    urls=(tmp_path/'curl.log').read_text()
    assert urls.count('https://api.github.com/repos/xr-esp-private/xr-h1-lerobot/releases/latest') == 1
    assert '/releases/download/v0.2.1/xr-h1-lerobot-trainer.tar.gz' in urls


def test_explicit_old_tag_uses_bootstrap_engine_from_its_own_version(tmp_path):
    result=call(tmp_path,environment(tmp_path),'--tag','v0.2.0')
    assert result.returncode==0,result.stderr
    urls=(tmp_path/'curl.log').read_text()
    assert '/v0.2.0/xr-h1-lerobot-trainer.tar.gz' in urls
    installer_version = re.search(r'^INSTALLER_VERSION="([^"]+)"', (ROOT/'install.sh').read_text(), re.M).group(1)
    assert f'/{installer_version}/install_release.py' in urls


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



def network_scenario(tmp_path, failures=None):
    env=environment(tmp_path)
    env['XR_TEST_DELAYS']=json.dumps({'ghfast':0.01,'gh-proxy':0.25,'direct':0.55,'custom':0.01})
    env['XR_TEST_FAILURES']=json.dumps(failures or {})
    return env


def events(tmp_path, stage):
    return [json.loads(line)[0] for line in (tmp_path/'events.jsonl').read_text().splitlines()
            if json.loads(line)[1]==stage]


def test_auto_speed_test_prefers_fastest_download_channel(tmp_path):
    result=call(tmp_path,network_scenario(tmp_path))
    assert result.returncode==0,result.stderr
    assert set(events(tmp_path,'probe'))=={'direct','ghfast','gh-proxy'}
    assert set(events(tmp_path,'api'))=={'direct'}
    assert events(tmp_path,'archive')==['ghfast']
    assert '优先下载通道：https://ghfast.top' in result.stdout


@pytest.mark.parametrize('failure',['network','corrupt'])
def test_failed_or_corrupt_download_switches_to_next_channel(tmp_path,failure):
    result=call(tmp_path,network_scenario(tmp_path,{'ghfast:archive':failure}))
    assert result.returncode==0,result.stderr
    assert events(tmp_path,'archive')==['ghfast','gh-proxy']
    assert '切换通道' in result.stdout
    assert (tmp_path/'installed/tools/setup.py').read_bytes()==b'# fixture\n'
    if failure=='corrupt':assert 'SHA256校验失败' in result.stdout


def test_invalid_mirror_checksums_switch_to_next_channel(tmp_path):
    result=call(tmp_path,network_scenario(tmp_path,{'ghfast:sums':'html'}))
    assert result.returncode==0,result.stderr
    assert set(events(tmp_path,'api'))=={'direct'}
    assert events(tmp_path,'archive')==['gh-proxy']


def test_failed_probe_is_ranked_after_working_channels(tmp_path):
    result=call(tmp_path,network_scenario(tmp_path,{'ghfast:probe':'html'}))
    assert result.returncode==0,result.stderr
    assert events(tmp_path,'archive')==['gh-proxy']


def test_all_download_channels_fail_without_starting_installer(tmp_path):
    result=call(tmp_path,network_scenario(tmp_path,{name+':archive':'network' for name in ['ghfast','gh-proxy','direct']}))
    assert result.returncode!=0
    assert set(events(tmp_path,'archive'))=={'ghfast','gh-proxy','direct'}
    assert not (tmp_path/'installed').exists()


def test_direct_option_never_contacts_mirrors(tmp_path):
    result=call(tmp_path,network_scenario(tmp_path),'--direct')
    assert result.returncode==0,result.stderr
    records=[json.loads(line) for line in (tmp_path/'events.jsonl').read_text().splitlines()]
    assert {row[0] for row in records}=={'direct'}


def test_custom_https_mirror_competes_with_direct_only(tmp_path):
    result=call(tmp_path,network_scenario(tmp_path),'--github-proxy','https://mirror.example/')
    assert result.returncode==0,result.stderr
    assert set(events(tmp_path,'probe'))=={'custom','direct'}
    assert events(tmp_path,'archive')==['custom']


@pytest.mark.parametrize('args', [('--github-proxy','http://mirror.example'),
    ('--github-proxy','https://user:secret@mirror.example'),
    ('--direct','--github-proxy','https://mirror.example')])
def test_invalid_channel_configuration_does_not_download(tmp_path,args):
    result=call(tmp_path,environment(tmp_path),*args)
    assert result.returncode!=0
    assert not (tmp_path/'curl.log').exists()



def test_mirror_cannot_replace_both_engine_and_checksums(tmp_path):
    env=network_scenario(tmp_path)
    env['XR_TEST_FORGED']='ghfast'
    marker=tmp_path/'untrusted-executed'
    env['XR_ATTACK_MARKER']=str(marker)
    result=call(tmp_path,env)
    assert result.returncode==0,result.stderr
    assert not marker.exists()
    assert 'SHA256校验失败' in result.stdout
    assert (tmp_path/'installed/tools/setup.py').exists()


def test_unavailable_official_metadata_cannot_be_replaced_by_mirrors(tmp_path):
    result=call(tmp_path,network_scenario(tmp_path,{'direct:api':'network'}))
    assert result.returncode!=0
    assert events(tmp_path,'api')==['direct']
    assert not events(tmp_path,'archive')
    assert not (tmp_path/'installed').exists()
    assert 'GitHub官方API' in result.stderr



def test_local_install_does_not_probe_or_download(tmp_path):
    env=environment(tmp_path)
    dest=tmp_path/'installed'
    (dest/'tools').mkdir(parents=True)
    (dest/'tools/setup.py').write_text('# local source')
    (dest/'tools/install_release.py').write_text('print("local engine executed")')
    result=call(tmp_path,env,'--local')
    assert result.returncode==0,result.stderr
    assert 'local engine executed' in result.stdout
    assert not (tmp_path/'curl.log').exists()


def test_failed_channel_is_demoted_for_later_files(tmp_path):
    result=call(tmp_path,network_scenario(tmp_path,{'ghfast:engine':'network'}))
    assert result.returncode==0,result.stderr
    assert events(tmp_path,'engine')==['ghfast','gh-proxy']
    assert events(tmp_path,'archive')==['gh-proxy']
