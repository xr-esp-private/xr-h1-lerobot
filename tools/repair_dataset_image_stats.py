"""Derive a LeRobot dataset with corrected image std, preserving all samples.

Data parquet files are hard-linked and never modified. Metadata is copied and
rewritten separately. The caller seals the new artifact after verifying this report.
Runs in the ML venv; does not create a Platform or touch robot services.
"""
import argparse
import io
import json
import os
import shutil
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from PIL import Image
from lerobot.datasets.compute_stats import aggregate_stats, auto_downsample_height_width, sample_indices
from lerobot.datasets.io_utils import write_stats
from dataset_stats import enable_safe_statistics, validate_image_statistics


def repair(source, output, workers=4):
    source, output = Path(source).resolve(), Path(output).resolve()
    if source == output or source in output.parents or output in source.parents:
        raise ValueError('Statistics repair requires a separate output directory')
    if output.exists():
        raise ValueError('Output already exists; original and partial artifacts are not overwritten')
    enable_safe_statistics()
    info = json.loads((source/'meta/info.json').read_text())
    cameras = [key for key, feature in info['features'].items() if feature.get('dtype') == 'image']
    if not cameras:
        raise ValueError('This repair requires a dataset containing image features')
    metadata = []
    by_file = defaultdict(list)
    for file in sorted((source/'meta/episodes').rglob('*.parquet')):
        table = pq.read_table(file)
        rows = table.to_pylist()
        metadata.append((file.relative_to(source), table.schema, rows))
        for row in rows:
            data_file = info['data_path'].format(chunk_index=row['data/chunk_index'], file_index=row['data/file_index'], episode_index=row['episode_index'])
            by_file[data_file].append(row)

    def copy_file(src, dst):
        if Path(src).relative_to(source).parts[0] == 'data':
            os.link(src, dst)
            return dst
        return shutil.copy2(src, dst)

    shutil.copytree(source, output, copy_function=copy_file, ignore=shutil.ignore_patterns('.cache', '__pycache__'))

    def process(data_file, episodes):
        table = pq.read_table(source/data_file, columns=['episode_index', *cameras])
        indices = np.asarray(table['episode_index'])
        corrected = {}
        for row in episodes:
            ep = row['episode_index']
            frame_indices = np.flatnonzero(indices == ep)
            if len(frame_indices) != row['length']:
                raise ValueError('Episode spans an unsupported file boundary or its frame count differs')
            chosen = frame_indices[sample_indices(len(frame_indices))]
            values = {}
            for key in cameras:
                images = []
                for index in chosen:
                    data = table[key][int(index)].as_py()
                    if not data.get('bytes'):
                        raise ValueError('Expected embedded image bytes in data parquet')
                    with Image.open(io.BytesIO(data['bytes'])) as image:
                        feature = info['features'][key]
                        if image.size != (feature['shape'][1], feature['shape'][0]):
                            raise ValueError('Image dimensions differ from the recorded feature schema')
                        array = np.asarray(image.convert('RGB')).transpose(2, 0, 1)
                        images.append(auto_downsample_height_width(array).copy())
                # Same sampled pixels as LeRobot; cast BEFORE variance arithmetic.
                array = np.stack(images).astype(np.float64)
                values[key] = (array.std(axis=(0, 2, 3))/255).reshape(3, 1, 1).tolist()
            corrected[ep] = values
        return corrected

    corrected = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = [pool.submit(process, file, episodes) for file, episodes in by_file.items()]
        for index, future in enumerate(as_completed(pending), 1):
            corrected.update(future.result())
            if index % 10 == 0 or index == len(pending):
                print(json.dumps({'phase':'repairing_statistics','data_files_done':index,'data_files_total':len(pending),'episodes_done':len(corrected)},ensure_ascii=False),flush=True)
    all_stats = []
    before_zero = after_zero = 0
    for relative, schema, rows in metadata:
        for row in rows:
            for key in cameras:
                column = 'stats/'+key+'/std'
                before_zero += int(np.count_nonzero(np.asarray(row[column]) == 0))
                row[column] = corrected[row['episode_index']][key]
                after_zero += int(np.count_nonzero(np.asarray(row[column]) == 0))
            stats = {}
            for key,value in row.items():
                if key.startswith('stats/'):
                    feature,stat = key[6:].rsplit('/',1)
                    stats.setdefault(feature,{})[stat] = np.asarray(value)
            validate_image_statistics(stats)
            all_stats.append(stats)
        file = output/relative
        temporary = file.with_suffix('.repair.tmp')
        pq.write_table(pa.Table.from_pylist(rows,schema=schema),temporary)
        os.replace(temporary,file)
    combined = aggregate_stats(all_stats)
    validate_image_statistics(combined)
    write_stats(combined,output)
    report = {'method':'float64 image variance from identical sampled embedded pixels','episodes':len(corrected),'frames':info['total_frames'],
              'image_channels_with_zero_std_before':before_zero,'image_channels_with_zero_std_after':after_zero,
              'image_statistics':{key:{name:value.tolist() for name,value in combined[key].items() if name in ('mean','std')} for key in cameras},
              'data_files_hardlinked':len(by_file),'source_unchanged':True}
    (output.parent/'statistics-repair.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps({'phase':'statistics_repaired',**report},ensure_ascii=False),flush=True)
    return report


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('source',type=Path);parser.add_argument('output',type=Path)
    parser.add_argument('--workers',type=int,default=4,choices=range(1,9))
    args=parser.parse_args()
    repair(args.source,args.output,args.workers)
