"""Run with ML Python's unittest; platform pytest skips without NumPy/Torch."""
import sys
import unittest
from pathlib import Path
try:
    import numpy as np
    import torch
except ImportError:
    np = None


@unittest.skipIf(np is None, 'ML dependencies are isolated in .venv-lerobot')
class ImageStatisticsTest(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(Path(__file__).parents[1] / 'tools'))
        from dataset_stats import enable_safe_statistics
        enable_safe_statistics()

    def test_uint8_square_does_not_overflow(self):
        from lerobot.datasets.compute_stats import RunningQuantileStats
        values = np.array([[100, 120, 140], [200, 220, 240]], dtype=np.uint8)
        stats = RunningQuantileStats();stats.update(values)
        np.testing.assert_allclose(stats.get_statistics()['std'], [50, 50, 50])

    def test_incremental_statistics_and_idempotent_setup(self):
        from lerobot.datasets.compute_stats import RunningQuantileStats
        from dataset_stats import enable_safe_statistics
        update = RunningQuantileStats.update
        enable_safe_statistics();self.assertIs(update, RunningQuantileStats.update)
        values = np.array([[0, 240], [100, 150], [200, 255], [255, 0]], dtype=np.uint8)
        stats = RunningQuantileStats();stats.update(values[:2]);stats.update(values[2:])
        np.testing.assert_allclose(stats.get_statistics()['std'], values.astype(np.float64).std(axis=0))

    def test_constant_channels_allowed_but_corrupt_image_stats_rejected(self):
        from dataset_stats import validate_image_statistics
        key = 'observation.images.head'
        validate_image_statistics({key:{'min':[0,0,0], 'max':[0,0,0], 'std':[0,0,0]}})
        with self.assertRaisesRegex(ValueError, '图像标准差损坏'):
            validate_image_statistics({key:{'min':[0,0,0], 'max':[1,1,1], 'std':[0,0,0]}})

    def test_image_statistics_shape_and_scale(self):
        from lerobot.datasets.compute_stats import get_feature_stats
        images = np.stack([np.full((3,2,2),100,dtype=np.uint8), np.full((3,2,2),200,dtype=np.uint8)])
        stats = get_feature_stats(images,axis=(0,2,3),keepdims=True)
        self.assertEqual(stats['std'].shape, (1,3,1,1))
        np.testing.assert_allclose(stats['std']/255, np.full((1,3,1,1),50/255))

    def test_image_paths_are_safe_through_episode_statistics(self):
        import tempfile
        from PIL import Image
        from lerobot.datasets.compute_stats import compute_episode_stats
        with tempfile.TemporaryDirectory() as folder:
            paths=[]
            for value in [100,200]:
                path=Path(folder)/f'{value}.png'
                Image.fromarray(np.full((8,8,3),value,dtype=np.uint8)).save(path)
                paths.append(str(path))
            key='observation.images.head'
            stats=compute_episode_stats({key:paths},{key:{'dtype':'image'}})
            np.testing.assert_allclose(stats[key]['std'],np.full((3,1,1),50/255))

    def test_statistics_repair_preserves_source_and_links_only_data(self):
        import tempfile
        import hashlib
        import pyarrow as pa
        import pyarrow.parquet as pq
        from lerobot.datasets.lerobot_dataset import LeRobotDataset
        from repair_dataset_image_stats import repair
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'source';target=Path(folder)/'corrected'
            dataset=LeRobotDataset.create('local/statistics_regression',root=source,fps=5,use_videos=False,
                features={'observation.state':{'dtype':'float32','shape':(1,),'names':['joint']},
                          'action':{'dtype':'float32','shape':(1,),'names':['joint']},
                          'observation.images.head':{'dtype':'image','shape':(8,8,3),'names':['height','width','channels']}})
            for episode in range(2):
                for value in [100,200]:
                    dataset.add_frame({'observation.state':np.array([0],dtype=np.float32),'action':np.array([0],dtype=np.float32),
                        'observation.images.head':np.full((8,8,3),value,dtype=np.uint8),'task':'statistics regression only'})
                dataset.save_episode()
            dataset.finalize()
            metadata=next((source/'meta/episodes').rglob('*.parquet'))
            table=pq.read_table(metadata);rows=table.to_pylist()
            for row in rows:row['stats/observation.images.head/std']=[[[0]],[[0]],[[0]]]
            pq.write_table(pa.Table.from_pylist(rows,schema=table.schema),metadata)
            before={str(p.relative_to(source)):hashlib.sha256(p.read_bytes()).hexdigest() for p in source.rglob('*') if p.is_file()}
            report=repair(source,target,workers=1)
            self.assertEqual(report['image_channels_with_zero_std_before'],6)
            self.assertEqual(report['image_channels_with_zero_std_after'],0)
            for relative,digest in before.items():
                self.assertEqual(hashlib.sha256((source/relative).read_bytes()).hexdigest(),digest)
                if relative.startswith('data/'):
                    self.assertEqual((source/relative).stat().st_ino,(target/relative).stat().st_ino)
            corrected=pq.read_table(target/metadata.relative_to(source)).to_pylist()
            np.testing.assert_allclose(corrected[0]['stats/observation.images.head/std'],np.full((3,1,1),50/255))

    def test_validation_probe_restores_training_mode_after_success_or_error(self):
        from unittest.mock import patch
        from act_workflow import validation_probe
        class Policy:
            training=True
            def train(self, mode=True):self.training=mode
        policy=Policy()
        def fake(*args,**kwargs):
            policy.training=False
            return {'ok':True}
        with patch('act_workflow.evaluate',side_effect=fake):
            self.assertEqual(validation_probe(policy,None,None,None),{'ok':True})
        self.assertTrue(policy.training)
        with patch('act_workflow.evaluate',side_effect=RuntimeError('test failure')):
            with self.assertRaises(RuntimeError):validation_probe(policy,None,None,None)
        self.assertTrue(policy.training)

    def test_act_continuation_loads_weights_preserves_source_and_updates(self):
        import tempfile
        import hashlib
        import json
        from unittest.mock import patch
        from safetensors.torch import load_file
        from ml_worker import sample, train
        import live_policy_worker
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);data=root/'data';first=root/'first';second=root/'second'
            sample(data)
            train(data,first,'act-smoke',1,2,evaluation_samples=2)
            weights=first/'policy/model.safetensors'
            before=hashlib.sha256(weights.read_bytes()).hexdigest()
            original=load_file(weights)
            original_load=live_policy_worker.load
            def checked_load(path):
                policy,pre,post=original_load(path)
                for key,value in policy.state_dict().items():
                    torch.testing.assert_close(value.cpu(),original[key],rtol=0,atol=0)
                return policy,pre,post
            with patch('live_policy_worker.load',side_effect=checked_load) as loaded:
                train(data,second,'act-smoke',1,2,evaluation_samples=2,resume_policy=first/'policy',source_steps=1)
                loaded.assert_called_once()
            self.assertEqual(before,hashlib.sha256(weights.read_bytes()).hexdigest())
            self.assertFalse(torch.equal(original['model.action_head.weight'],load_file(second/'policy/model.safetensors')['model.action_head.weight']))
            report=json.loads((second/'continuation.json').read_text())
            self.assertFalse(report['optimizer_restored']);self.assertEqual(report['total_steps'],2)
            self.assertEqual(json.loads((second/'metrics.json').read_text())[0]['global_step'],2)
            self.assertEqual((first/'policy/policy_postprocessor_step_0_unnormalizer_processor.safetensors').read_bytes(),
                             (second/'policy/policy_postprocessor_step_0_unnormalizer_processor.safetensors').read_bytes())


if __name__ == '__main__':
    unittest.main()
