"""Input-only vendor handheld adapter; never controls a gripper or follower.
Reference: robot_ws/src/armcontrol/include/armcontrol/damiao.h (676-698,
843-848) and src/arm_record_node.cpp (439-444,529-534). See docs/vendor-handheld-findings.md.
"""
HANDHELD_LAYOUT='vendor-handheld-v1'
MOTOR_LAYOUT='damiao-7-v1'
CAN_ID=0x08
REQUEST=bytes([0x01]+[0xff]*7)
OFFICIAL_J7_MAX_RAD=2.87

def official_j7_rad(adc,max_rad=OFFICIAL_J7_MAX_RAD):
    """Exact formula in 3.204 installed arm_record_node (28ceedb4, 0x4719f4..0x471a68)."""
    clamped=max(0,min(4095,int(adc)))
    return ((float(clamped)-2047.5)*float(max_rad)/4095.0)*2.0

def decode(payload):
    if len(payload)!=8 or payload==REQUEST:return None
    adc=int.from_bytes(payload[:2],'big');joy=int.from_bytes(payload[2:4],'big')
    if adc>4095 or joy>4095:return None
    # Legacy v1 field retained for historical compatibility; native vendor_joint
    # execution uses official_j7_rad matching the installed arm_record_node binary.
    angle=(max(0,min(4000,adc))-2000)*.001
    return {'adc1_raw':adc,'joy_raw':joy,'buttons':[bool(payload[4]&(1<<i)) for i in range(5)],
        'buttons_raw':payload[4],'led_raw':payload[5],'reserved_hex':payload[6:].hex(),
        'j7_input_rad':angle,'official_j7_rad':official_j7_rad(adc),
        'source_kind':'handheld_adc','unit':'rad',
        'mapping':'vendor-adc-2000-times-0.001/v1','payload_hex':payload.hex()}
