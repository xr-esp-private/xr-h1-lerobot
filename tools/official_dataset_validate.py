"""Validate recorded native files in the isolated official environment."""
import json
import hashlib
import math
from pathlib import Path


def validate_rows(rows, expected_frames, fps):
    count = 0
    for row in rows:
        for key in ('observation.state', 'action'):
            values = row[key]
            if len(values) != 16 or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in values):
                raise ValueError('official_parquet_vector_invalid: ' + key)
            if any(not 0 <= values[i] <= 1 for i in (7, 15)):
                raise ValueError('official_parquet_gripper_invalid')
        if row['index'] != count or row['frame_index'] != count or row['episode_index'] != 0:
            raise ValueError('official_parquet_index_invalid')
        if not math.isfinite(row['timestamp']) or abs(row['timestamp'] - count / fps) > max(1e-4, count / fps * 2e-7):
            raise ValueError('official_parquet_timestamp_invalid')
        count += 1
    if count != expected_frames:
        raise ValueError('official_parquet_frame_count_mismatch')
    return count


def validate_native(root, expected_frames, cameras):
    # Imported only in the official worker. FastAPI has no Arrow/video dependency.
    import pyarrow.parquet as pq
    from xr_lerobot.official_contract import validate_info
    root = Path(root)
    files = list(root.rglob('*'))
    if any(path.is_symlink() for path in files):
        raise ValueError('official_dataset_symlink')
    info = json.loads((root / 'meta/info.json').read_text())
    summary = validate_info(info)
    if summary['samples'] != expected_frames or summary['episodes'] != 1:
        raise ValueError('official_dataset_metadata_count_mismatch')
    columns = ['observation.state', 'action', 'index', 'frame_index', 'episode_index', 'timestamp']
    data = sorted((root / 'data').rglob('*.parquet'))
    if not data:
        raise ValueError('official_dataset_parquet_missing')
    def rows():
        for file in data:
            parquet = pq.ParquetFile(file)
            for batch in parquet.iter_batches(batch_size=1024, columns=columns):
                yield from batch.to_pylist()
    validate_rows(rows(), expected_frames, summary['fps'])
    video_counts = {}
    for camera in cameras:
        key = 'observation.images.' + camera
        if info['features'].get(key, {}).get('dtype') != 'video':
            raise ValueError('official_camera_feature_missing: ' + camera)
        videos = [file for file in (root / 'videos').rglob('*.mp4') if key in file.parts]
        if not videos:
            raise ValueError('official_camera_video_missing: ' + camera)
        import av
        count = 0
        expected_shape = info['features'][key]['shape']
        for file in sorted(videos):
            with av.open(str(file)) as container:
                for frame in container.decode(video=0):
                    if [frame.height, frame.width, 3] != expected_shape:
                        raise ValueError('official_video_shape_mismatch: ' + camera)
                    count += 1
        if count != expected_frames:
            raise ValueError('official_video_frame_count_mismatch: ' + camera)
        video_counts[camera] = count
    receipt_path = root / 'source-receipts.jsonl'
    receipts = [json.loads(line) for line in receipt_path.read_text().splitlines()]
    if len(receipts) != expected_frames or any(row.get('frame_index') != i for i, row in enumerate(receipts)):
        raise ValueError('official_receipt_count_mismatch')
    required = ['left_arm', 'right_arm', 'left_gripper', 'right_gripper'] + ['camera.' + c + '.decoded' for c in cameras]
    for row in receipts:
        now, sent = row.get('recorded_monotonic'), row.get('sent_action_monotonic')
        if not isinstance(now, (int, float)) or not math.isfinite(now):
            raise ValueError('official_receipt_time_invalid')
        if not isinstance(sent, (int, float)) or not math.isfinite(sent) or not 0 <= now - sent <= 1:
            raise ValueError('official_action_receipt_stale')
        stamps = row.get('observation_receipts', {})
        for key in required:
            value = stamps.get(key)
            if not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= now - value <= 2:
                raise ValueError('official_observation_receipt_stale: ' + key)
    verified = []
    for path in sorted(root.rglob('*')):
        if path.is_file() and path.name != 'quality.json':
            with path.open('rb') as handle:
                sha = hashlib.file_digest(handle, 'sha256').hexdigest()
            verified.append({'path': path.relative_to(root).as_posix(), 'size': path.stat().st_size, 'sha256': sha})
    return {'ok': True, **summary, 'videos': video_counts, 'verified_files': verified,
            'source_time_semantics': 'adapter_receipt_monotonic',
            'ros_header_time_available': False, 'physical_alignment_verified': False}
