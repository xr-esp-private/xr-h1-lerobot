"""Runs in ML env. Inputs are hashed expert episodes, outputs a native LeRobot dataset."""
import json
import sys
from pathlib import Path
import numpy as np
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from xr_lerobot.demonstrations import bundle
from xr_lerobot.action_adapter import JOINT_NAMES
from xr_lerobot.policy_schema import POLICY_NAMES,feedback,grippers
from xr_lerobot.artifacts import safe_file


def export(folders,output,downsample='none'):
    from dataset_stats import enable_safe_statistics
    enable_safe_statistics()
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    values=bundle(folders,verify_files=False);m=values[0][0];cameras=m['cameras']
    # 2026-11-02 用户定稿:导出可选降采样(仅缩小,绝不放大)。源尺寸逐相机
    # 必须一致;用户的选择记录进封存清单downsample字段,不静默改图。
    tgt=None
    if downsample!='none':
        tw,th=(int(v) for v in downsample.lower().split('x'));tgt=(tw,th)
    src_hw={};out_hw={}
    for c in cameras:
        with Image.open(safe_file(folders[0],values[0][1][0][0]['images'][c]['path'])) as im:
            src_hw[c]=(im.height,im.width)
            out_hw[c]=(tgt[1],tgt[0]) if tgt and im.width>=tgt[0] and im.height>=tgt[1] else src_hw[c]
    shapes={c:(out_hw[c][0],out_hw[c][1],3) for c in cameras}
    names=POLICY_NAMES if m.get('policy_features')==POLICY_NAMES else JOINT_NAMES
    features={'observation.state':{'dtype':'float32','shape':(len(names),),'names':names},
        'action':{'dtype':'float32','shape':(len(names),),'names':names}}
    features.update({'observation.images.'+c:{'dtype':'image','shape':shapes[c],'names':['height','width','channels']} for c in cameras})
    ds=LeRobotDataset.create(repo_id='local/xr_h1_demonstrations',root=output,fps=m['fps'],robot_type='xr-aih1',use_videos=False,features=features,
        # PNG编码是导出瓶颈:后台线程池并行写图(ARM采集端不受影响,仅训练端导出)
        image_writer_threads=min(8,__import__('os').cpu_count() or 4))
    count=0;episodes=0
    for folder,(meta,runs) in zip(folders,values):
        # 每个合格连续段写一个episode(2026-10-31定稿:不再只导最长段)
        for rows in runs:
            for row in rows:
                frame={'observation.state':np.asarray(row['position_rad'],dtype=np.float32),'action':np.asarray(row['action'],dtype=np.float32),'task':meta['task']}
                if names==POLICY_NAMES:
                    frame['observation.state']=np.asarray(row['position_rad']+feedback(row),dtype=np.float32)
                    frame['action']=np.asarray(row['action']+grippers(row['gripper_position']),dtype=np.float32)
                for c in cameras:
                    with Image.open(safe_file(folder,row['images'][c]['path'])) as im:
                        im=im.convert('RGB')
                        if (im.height,im.width)!=src_hw[c]:
                            raise ValueError('图像尺寸变化：同数据集源分辨率不一致，禁止混用')
                        if (im.height,im.width)!=out_hw[c]:
                            im=im.resize((out_hw[c][1],out_hw[c][0]),Image.LANCZOS)
                        # 直接传PIL对象:写入器原生支持,省一次数组拷贝/回转
                        frame['observation.images.'+c]=im
                ds.add_frame(frame);count+=1
            ds.save_episode();episodes+=1
    ds.finalize()
    return {'samples':count,'episodes':episodes,'fps':m['fps'],'features':features,'downsample':downsample}

if __name__=='__main__':
    request=json.loads(Path(sys.argv[1]).read_text())
    result=export([Path(f) for f in request['folders']],Path(request['output']),request.get('downsample','none'))
    print(json.dumps(result),flush=True)
