"""Policy features extend, never change, Driver1's fourteen-joint contract."""
from .action_adapter import JOINT_NAMES,finite
import json

GRIPPER_NAMES=['left_gripper_opening','right_gripper_opening']
POLICY_NAMES=JOINT_NAMES+GRIPPER_NAMES


def grippers(values):
    if not isinstance(values,(list,tuple)) or len(values)!=2:raise ValueError('需要左右夹爪开度')
    result=[finite(v) for v in values]
    if any(not 0<=v<=1 for v in result):raise ValueError('夹爪训练/策略目标必须在0..1，不能使用保持哨兵')
    return result


def feedback(obs):
    valid=obs.get('gripper_valid');ages=obs.get('gripper_feedback_age_s')
    if valid!=[True,True] or not isinstance(ages,list) or len(ages)!=2 or any(not 0<=finite(v)<=.2 for v in ages):raise ValueError('夹爪反馈缺失或陈旧，不能用于抓放训练/推理')
    return grippers(obs.get('gripper_opening'))


def dimension(schema):
    shape=schema.get('shape')
    if shape not in ([14],[16],(14,),(16,)):raise ValueError('策略仅支持14关节或14关节加两爪')
    if shape[0]==16 and schema.get('names')!=POLICY_NAMES:raise ValueError('16维策略名称/顺序不匹配')
    return shape[0]


def split_action(values):
    if not isinstance(values,list) or len(values) not in (14,16):raise ValueError('策略输出维度错误')
    joints=[finite(v) for v in values[:14]]
    return joints,grippers(values[14:]) if len(values)==16 else None


def validate_model(folder,manifest):
    schema=manifest.get('action_schema')
    if not isinstance(schema,dict):raise ValueError('模型缺少动作schema')
    # Legacy installation schemas retain their exact configured compatibility check.
    if 'shape' not in schema:return 14
    dim=dimension(schema)
    if dim==16:
        state=manifest.get('observation_schema',{}).get('observation.state',{})
        if dimension(state)!=16:raise ValueError('模型状态/动作schema不一致')
        config=json.loads((folder/'checkpoint/policy/config.json').read_text())
        norm=json.loads((folder/'checkpoint/normalization.json').read_text())
        if config.get('type')!='act' or config.get('input_features',{}).get('observation.state',{}).get('shape')!=[16] or config.get('output_features',{}).get('action',{}).get('shape')!=[16] or norm.get('action_dim')!=16 or norm.get('state_dim')!=16:
            raise ValueError('ACT检查点/归一化与16维schema不一致')
    return dim
