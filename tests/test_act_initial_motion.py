import json,sys,math
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).parents[1]/'tools'))
pq=pytest.importorskip('pyarrow.parquet')
pa=pytest.importorskip('pyarrow')
from act_workflow import initial_motion_indices


def test_initial_wait_removed_without_changing_labels_or_internal_pauses(tmp_path):
    root=tmp_path/'lerobot';(root/'data').mkdir(parents=True)
    (tmp_path/'manifest.json').write_text(json.dumps({'source_kind':'h1-demonstration-bundle','active_side':'left','exported_windows':[{'episode_id':'a','first_timestamp_s':0},{'episode_id':'a','first_timestamp_s':4},{'episode_id':'b','first_timestamp_s':0}]}))
    rows=[]
    for i in range(15):
        a=[0.]*16;a[15]=1.
        # Early right-arm motion and a single left-arm glitch are not task onset.
        a[8]=.2 if i>0 else 0.
        if i==1 or 5<=i<=8:a[0]=math.radians(2)
        rows.append({'index':i,'episode_index':0 if i<6 else 1 if i<12 else 2,'frame_index':i if i<6 else i-6 if i<12 else i-12,'action':a})
    file=root/'data/part.parquet';pq.write_table(pa.Table.from_pylist(rows),file);before=file.read_bytes()
    result=initial_motion_indices(root)
    assert result['global_indices']==list(range(3,15))
    assert result['sources'][0]['motion_start_frame']==5 and result['sources'][0]['excluded_initial_frames']==3
    assert result['sources'][1]['motion_start_frame'] is None
    assert file.read_bytes()==before  # No source or export mutation.
    # The later return-to-initial pose and its pause are retained.
    assert set(range(9,12))<=set(result['global_indices'])


def test_non_demonstration_dataset_keeps_existing_training_behavior(tmp_path):
    root=tmp_path/'lerobot';root.mkdir();(tmp_path/'manifest.json').write_text('{}')
    assert initial_motion_indices(root) is None
