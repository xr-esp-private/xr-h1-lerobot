"""Strict expert episode validation before LeRobot conversion or training."""
import json
import math
from .action_adapter import JOINT_NAMES
from .policy_schema import POLICY_NAMES,feedback,grippers
from .artifacts import digest,safe_file,validate_manifest
from .follow_driver import vector


def inspect(folder,verify_files=True):
    m=json.loads((folder/'manifest.json').read_text());validate_manifest(m)
    if m.get('category')!='trainable' or m.get('source_kind')!='h1-follow' or m.get('source')!='leader' or m.get('synthetic') is not False:
        raise ValueError('仅真实H1专家动作片段可导出训练数据；观察/模拟/策略回放不可用')
    c=m.get('action_contract',{})
    sha=c.get('calibration_sha256')
    valid_sha=(sha!='synthetic' and (bool(sha) or c.get('coordinate_space')=='vendor_joint'))
    if c.get('joint_names')!=JOINT_NAMES or c.get('coordinate_space') not in ('logical_joint','vendor_joint') or c.get('unit')!='rad' or c.get('representation')!='absolute' or c.get('robot_model')!='xr-aih1' or not valid_sha:raise ValueError('动作合同未绑定真实H1标定')
    paths=set()
    for f in m['files']:
        # quality.json为统计信息文件,封存后可能被重写(清单哈希不随之更新),不参与门禁
        if f['path']=='quality.json':continue
        file=safe_file(folder,f['path'])
        # verify_files=False:跳过逐文件sha256(调用方已完成全量校验),仅保留路径安全检查
        if verify_files and (file.stat().st_size!=f['size'] or digest(file)!=f['sha256']):raise ValueError('片段文件哈希不匹配')
        paths.add(f['path'])
    if 'observations.jsonl' not in paths:raise ValueError('缺少动作观测记录')
    fps=m.get('fps');cameras=m.get('cameras')
    if type(fps) not in (float,int) or not math.isfinite(fps) or not 1<=fps<=5 or not isinstance(cameras,list) or not 1<=len(cameras)<=3 or any(c not in ('left','right','head') for c in cameras) or len(set(cameras))!=len(cameras):raise ValueError('采样配置错误')
    frames=[];runs=[];previous=-1
    # 2026-10-31 用户定稿:对齐口径与录制一致(2×采样周期)——超限仅跳过该帧,
    # 不拦整段;行级valid标记不门禁(旧质量规则产物,字段完整即用)。
    with (folder/'observations.jsonl').open() as stream:
        for line in stream:
            if len(line)>1024*1024:raise ValueError('观测行过大')
            row=json.loads(line)
            t=row.get('timestamp_s')
            try:q=vector(row.get('position_rad'));a=vector(row.get('action'))
            except ValueError:q=a=None
            ok=(q is not None and a is not None and type(t) in (int,float) and math.isfinite(t) and t>previous
                and row.get('joint_names')==JOINT_NAMES and row.get('state_valid')
                and set(row.get('images',{}))==set(cameras))
            if row.get('capture_state') is not None and row['capture_state']!='RECORDING':ok=False
            if ok:
                for im in row['images'].values():
                    bound=im.get('alignment_bound_s')
                    if im.get('path') not in paths or type(bound) not in (int,float) or not 0<=bound<=2/fps:
                        ok=False;break
            if not ok:
                if frames:runs.append(frames);frames=[]
                previous=t if type(t) in (int,float) and math.isfinite(t) and t>previous else previous
                continue
            if m.get('policy_features') is not None:
                if m['policy_features']!=POLICY_NAMES:raise ValueError('片段策略schema不匹配')
                feedback(row);grippers(row.get('gripper_position'))
            # Missing snapshots leave no invalid row to break the run. Never turn
            # a real camera/state outage into adjacent 5Hz action supervision.
            if frames and t-frames[-1]['timestamp_s']>2/fps+1e-6:
                runs.append(frames);frames=[]
            frames.append(row);previous=t
    if frames:runs.append(frames)
    # 2026-10-31 用户定稿:全部合格连续段都导出(每段一个episode),不再只取最长段
    runs=[r for r in runs if len(r)>=2]
    if not runs:raise ValueError('片段连续有效帧不足')
    return m,runs


def bundle(folders,verify_files=True):
    if not 2<=len(folders)<=100:raise ValueError('至少两集，才能按episode分离训练/评估')
    values=[inspect(f,verify_files) for f in folders];first=values[0][0]
    first_native=(first.get('action_contract') or {}).get('coordinate_space')=='vendor_joint'
    keys=('action_contract','fps','cameras','mapping_version','policy_features') if first_native else ('action_contract','fps','cameras','leader_profile_version','mapping_version','policy_features')
    for m,_ in values[1:]:
        if m.get('active_side','both')!=first.get('active_side','both'):raise ValueError('采集范围不同，请将左臂、右臂和双臂片段分开导出')
        for key in keys:
            if m.get(key)!=first.get(key):raise ValueError('片段合同/频率/标定/映射版本不一致: '+key)
    return values
