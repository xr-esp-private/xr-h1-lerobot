"""Pure stdlib signed ROS2 wire contract; session key travels over paired TLS only."""
import hashlib,hmac,json,re,zlib

WIRE_VERSION=2


def split_wired_position(payload):
    """Split the 14-axis logical target into official left/right 7-axis topics."""
    if not isinstance(payload, dict):
        raise ValueError('wired payload required')
    positions = payload.get('position_rad')
    if not isinstance(positions, list) or len(positions) != 14:
        raise ValueError('wired 14-axis position required')
    if any(isinstance(q, bool) or not isinstance(q, (int, float)) for q in positions):
        raise ValueError('wired position must be numeric')
    if not all(-100.0 < float(q) < 100.0 for q in positions):
        raise ValueError('wired position out of protocol range')
    return [float(q) for q in positions[:7]], [float(q) for q in positions[7:]]

def topic(device_id):return '/xr/teleop/d_'+hashlib.sha256(device_id.encode()).hexdigest()[:16]
def canonical(body):return json.dumps(body,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def sign(body,key):
    data=canonical(body)
    if len(data)>48000:raise ValueError('ROS目标过大')
    return {'body':body,'mac':hmac.new(key.encode(),data,hashlib.sha256).hexdigest()}
def verify(wire,key):
    if not isinstance(wire,dict) or set(wire)!= {'body','mac'} or not isinstance(wire['body'],dict) or not isinstance(wire['mac'],str):raise ValueError('ROS帧合同错误')
    expected=sign(wire['body'],key)['mac']
    if not hmac.compare_digest(wire['mac'],expected):raise ValueError('ROS会话签名不匹配')
    return wire['body']


def pack(wire):
    raw=canonical(wire)
    if len(raw)>65000:raise ValueError('ROS wire too large')
    return b'XR2'+zlib.compress(raw,1)


def unpack(data):
    # ROS byte[] may deserialize as a list of one-byte bytes on some builds.
    data=b''.join(data) if len(data) and isinstance(data[0],bytes) else bytes(data)
    if len(data)>65000 or not data.startswith(b'XR2'):raise ValueError('ROS wire version mismatch')
    decoder=zlib.decompressobj()
    try:raw=decoder.decompress(data[3:],65001)
    except zlib.error as exc:raise ValueError('ROS wire compression invalid') from exc
    if len(raw)>65000 or decoder.unconsumed_tail or decoder.unused_data or not decoder.eof:raise ValueError('ROS wire compressed payload invalid')
    value=json.loads(raw)
    if not isinstance(value,dict):raise ValueError('ROS wire object required')
    return value
