"""Seal validated native official data into the platform's local artifact list."""
import json
from pathlib import Path

from .artifacts import SCHEMA, digest, safe_file, safe_id, validate_manifest
from .core import atomic_json, utc
from .official_contract import ENGINE, action_contract, local_owner, validate_info


def seal_episode(p, job, command, ack):
    eid = safe_id(command['id'])
    base = Path(local_owner(p)['data_root'])
    folder = base / eid
    root = folder / 'working'
    if (folder.is_symlink() or root.is_symlink() or not root.resolve().is_relative_to(base)):
        raise ValueError('official_episode_path_invalid')
    manifest_path = folder / 'manifest.json'
    if manifest_path.is_file():
        return json.loads(manifest_path.read_text())
    quality = ack.get('quality')
    if ack.get('state') != 'RECORDED' or not isinstance(quality, dict) or quality.get('ok') is not True:
        raise ValueError('official_episode_quality_unverified')
    # If the process stopped after rename, recovery can finish this same seal.
    final = folder / 'lerobot'
    source = root if root.is_dir() else final
    if source.is_symlink() or not source.resolve().is_relative_to(folder.resolve()):
        raise ValueError('official_episode_path_invalid')
    summary = validate_info(json.loads((source / 'meta/info.json').read_text()))
    if summary['samples'] != ack['frames'] or summary['samples'] != quality.get('samples'):
        raise ValueError('official_episode_quality_count_mismatch')
    if json.loads((source / 'quality.json').read_text()) != quality:
        raise ValueError('official_episode_quality_report_mismatch')
    if quality.get('videos') != {camera: ack['frames'] for camera in command['spec']['cameras']}:
        raise ValueError('official_episode_camera_count_mismatch')
    if any(path.is_symlink() for path in source.rglob('*')):
        raise ValueError('official_episode_symlink')
    verified = quality.get('verified_files')
    if not isinstance(verified, list) or not verified:
        raise ValueError('official_episode_quality_hashes_missing')
    actual = {path.relative_to(source).as_posix() for path in source.rglob('*')
              if path.is_file() and path.name != 'quality.json'}
    if actual != {row['path'] for row in verified} or len(actual) != len(verified):
        raise ValueError('official_episode_verified_files_changed')
    for row in verified:
        path = safe_file(source, row['path'])
        if path.stat().st_size != row['size'] or digest(path) != row['sha256']:
            raise ValueError('official_episode_verified_content_changed')
    if source == root:
        if final.exists():
            raise ValueError('official_episode_destination_exists')
        root.rename(final)
    metadata = {'schema': SCHEMA, 'episode_id': eid, 'state': 'SEALED', 'kind': 'dataset',
                'category': 'trainable', 'created_at': utc(), 'engine': ENGINE,
                'source_kind': 'official-ros', 'coordinate_space': 'vendor_joint',
                'task': command['spec']['task'], 'fps': summary['fps'],
                'samples': summary['samples'], 'episodes': summary['episodes'],
                'owner_device_id': p.device_id, 'recording_device_id': p.device_id,
                'session_id': job['id'], 'action_contract': action_contract(),
                'runtime': job['spec']['runtime'], 'quality': quality,
                'files': [{'path': path.relative_to(folder).as_posix(), 'size': path.stat().st_size,
                           'sha256': digest(path)} for path in sorted(folder.rglob('*')) if path.is_file()
                          and path.name not in ('manifest.json', 'recovery.json')]}
    validate_manifest(metadata)
    atomic_json(manifest_path, metadata)
    return metadata


def sync_episodes(p, job, retry_eid=None):
    folder = p.var / 'jobs' / job['id']
    found = False
    for path in sorted((folder / 'commands').glob('*.json')):
        command = json.loads(path.read_text())
        if command['op'] != 'start':
            continue
        eid = safe_id(command['id'])
        if retry_eid is not None and eid != retry_eid:
            continue
        found = True
        ack_path = folder / 'acks' / (eid + '.json')
        ack = json.loads(ack_path.read_text()) if ack_path.is_file() else {}
        dataset = p.var / 'datasets' / eid
        if retry_eid == eid and ack.get('state') != 'RECORDED':
            raise ValueError('片段尚未通过录制校验，不能重试封存')
        if ack.get('state') == 'RECORDED' and not (dataset / 'manifest.json').is_file():
            with p.lock:
                seal, new = p.new_job('official-seal', {'session_id': job['id'], 'episode_id': eid}, 'official-seal-' + eid)
                if not new and retry_eid == eid and seal['state'] in ('INTERRUPTED', 'FAILED', 'CANCELLED'):
                    p.update_job(seal['id'], state='QUEUED', error=None)
                    new = True
            if new:
                # Hashing videos must not block the supervisor's heartbeat.
                def run(seal_job, command=command, ack=ack, dataset=dataset, eid=eid):
                    p.update_job(seal_job['id'], state='FINALIZING')
                    try:
                        manifest = seal_episode(p, job, command, ack)
                        p.update_job(seal_job['id'], state='SUCCEEDED', dataset_id=eid, progress=100,
                                     result={'dataset_id': eid, 'samples': manifest['samples']})
                    except (ValueError, OSError, KeyError) as exc:
                        atomic_json(dataset / 'recovery.json', {'state': 'QUARANTINED', 'reason': str(exc), 'at': utc()})
                        p.update_job(seal_job['id'], state='FAILED', error=str(exc))
                p.launch(seal, run)
        elif ack.get('state') == 'FAILED' and not (dataset / 'recovery.json').is_file():
            atomic_json(dataset / 'recovery.json', {'state': 'QUARANTINED', 'reason': ack.get('error'), 'at': utc()})
    if retry_eid is not None and not found:
        raise ValueError('本会话中未找到该片段')
