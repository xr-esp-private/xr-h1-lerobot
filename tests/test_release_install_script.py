import io
import os
from pathlib import Path
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]


def environment(tmp_path):
    archive = tmp_path/'release.tar.gz'
    with tarfile.open(archive, 'w:gz') as bundle:
        data = b'# minimal setup fixture\n'
        entry = tarfile.TarInfo('xr-h1-lerobot/tools/setup.py')
        entry.size = len(data)
        bundle.addfile(entry, io.BytesIO(data))
    venv = tmp_path/'official environment'
    (venv/'bin').mkdir(parents=True)
    python = venv/'bin/python'
    python.write_text('#!/bin/bash\nif [[ "$1" == "-c" ]]; then\n  echo "2.8.0 0.23.0 0.6.1"\nfi\n')
    python.chmod(0o755)
    binary = tmp_path/'bin'
    binary.mkdir()
    curl = binary/'curl'
    curl.write_text('''#!/bin/bash
printf '%s\n' "$@" > "$XR_TEST_CURL_LOG"
while [[ $# -gt 0 ]]; do
  if [[ "$1" == "-o" ]]; then
    cp "$XR_TEST_ARCHIVE" "$2"
    exit 0
  fi
  shift
done
exit 1
''')
    curl.chmod(0o755)
    return {**os.environ, 'H1_LEROBOT_VENV':str(venv),
            'PATH':str(binary)+':/usr/bin:/bin', 'XR_TEST_ARCHIVE':str(archive),
            'XR_TEST_CURL_LOG':str(tmp_path/'curl.log')}


def test_release_installer_accepts_custom_directory_without_overwriting_neighbor(tmp_path):
    env = environment(tmp_path)
    neighbor = tmp_path/'xr-h1-lerobot'
    neighbor.mkdir()
    (neighbor/'keep').write_text('existing production install')
    target = tmp_path/'test version'
    result = subprocess.run(['bash', str(ROOT/'install.sh'), '--tag', 'v0.2.0-test.1',
        '--dest', str(target)+'/', '--no-service'], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (target/'tools/setup.py').is_file()
    assert (neighbor/'keep').read_text() == 'existing production install'
    assert 'releases/download/v0.2.0-test.1/xr-h1-lerobot-trainer.tar.gz' in (tmp_path/'curl.log').read_text()


def test_release_installer_refuses_existing_destination_before_download(tmp_path):
    env = environment(tmp_path)
    target = tmp_path/'installed'
    target.mkdir()
    (target/'keep').write_text('preserve')
    result = subprocess.run(['bash', str(ROOT/'install.sh'), '--dest', str(target),
                             '--no-service'], env=env, capture_output=True, text=True)
    assert result.returncode != 0
    assert not (tmp_path/'curl.log').exists()
    assert (target/'keep').read_text() == 'preserve'


def test_default_installer_downloads_latest_stable_without_gh(tmp_path):
    env = environment(tmp_path)
    target = tmp_path/'latest install'
    result = subprocess.run(['bash', str(ROOT/'install.sh'), '--dest', str(target),
                             '--no-service'], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout+result.stderr
    assert (target/'tools/setup.py').is_file()
    assert 'releases/latest/download/xr-h1-lerobot-trainer.tar.gz' in (tmp_path/'curl.log').read_text()
