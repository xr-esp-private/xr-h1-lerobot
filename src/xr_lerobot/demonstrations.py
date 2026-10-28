"""Strict expert episode validation before LeRobot conversion or training."""
import json
import math
from .action_adapter import JOINT_NAMES
from .policy_schema import POLICY_NAMES,feedback,grippers
from .artifacts import digest,safe_file,validate_manifest
from .follow_driver import vector


def inspect(folder):
    m=json.loads((folder/'manifest.json').read_text());validate_manifest(m)
    if m.get('category')!='trainable' or m.get('source_kind')!='h1-follow' or m.get('source')!='leader' or m.get('synthetic') is not False:
        raise ValueError('仅真实H1专家动作片段可导出训练数据；观察/模拟/策略回放不可用')
    c=m.get('action_contract',{})
    if c.get('joint_names')!=JOINT_NAMES or c.get('coordinate_space')!='logical_joint' or c.get('unit')!='rad' or c.get('representation')!='absolute' or c.get('robot_model')!='xr-aih1' or not c.get('calibration_sha256') or c.get('calibration_sha256')=='synthetic':raise ValueError('动作合同未绑定真实H1标定')
    paths=set()
    for f in m['files']:
        file=safe_file(folder,f['path'])
        if file.stat().st_size!=f['size'] or digest(file)!=f['sha256']:raise ValueError('片段文件哈希不匹配')
        paths.add(f['path'])
    if 'observations.jsonl' not in paths:raise ValueError('缺少动作观测记录')
    fps=m.get('fps');cameras=m.get('cameras')
    if type(fps) not in (float,int) or not math.isfinite(fps) or not 1<=fps<=5 or not isinstance(cameras,list) or not 1<=len(cameras)<=3 or any(c not in ('left','right','head') for c in cameras) or len(set(cameras))!=len(cameras):raise ValueError('采样配置错误')
    frames=[];runs=[];previous=-1
    with (folder/'observations.jsonl').open() as stream:
        for line in stream:
            if len(line)>1024*1024:raise ValueError('观测行过大')
            row=json.loads(line)
            if not row.get('valid'):
                if frames:runs.append(frames);frames=[]
                continue
            q=vector(row.get('position_rad'));a=vector(row.get('action'))
            if m.get('policy_features') is not None:
                if m['policy_features']!=POLICY_NAMES:raise ValueError('片段策略schema不匹配')
                feedback(row);grippers(row.get('gripper_position'))
            t=row.get('timestamp_s');seq=row.get('action_seq')
            if type(t) not in (int,float) or not math.isfinite(t) or t<=previous or type(seq) is not int or seq<1:raise ValueError('动作/时间序号错误')
            if row.get('joint_names')!=JOINT_NAMES or not row.get('state_valid'):raise ValueError('状态合同错误')
            age=row.get('action_age_s')
            if type(age) not in (int,float) or not 0<=age<=1/fps:raise ValueError('动作年龄超限')
            if set(row.get('images',{}))!=set(cameras):raise ValueError('相机字段不完整')
            for im in row['images'].values():
                bound=im.get('alignment_bound_s')
                if not im.get('valid') or type(bound) not in (int,float) or not 0<=bound<=1/fps or im.get('path') not in paths:raise ValueError('图像/时间对齐不合格')
            if frames and abs((t-previous)-1/fps)>.5/fps:
                runs.append(frames);frames=[]
            frames.append(row);previous=t
    if frames:runs.append(frames)
    frames=max(runs,key=len,default=[])
    if len(frames)<2:raise ValueError('片段连续有效帧不足')
    return m,frames


def bundle(folders):
    if not 2<=len(folders)<=100:raise ValueError('至少两集，才能按episode分离训练/评估')
    values=[inspect(f) for f in folders];first=values[0][0]
    for m,_ in values[1:]:
        for key in ('action_contract','fps','cameras','leader_profile_version','mapping_version','policy_features'):
            if m.get(key)!=first.get(key):raise ValueError('片段合同/频率/标定/映射版本不一致: '+key)
    return values
