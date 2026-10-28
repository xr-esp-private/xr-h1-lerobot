"""Input-only vendor handheld adapter; never controls a gripper or follower.
Reference: robot_ws/src/armcontrol/include/armcontrol/damiao.h (676-698,
843-848) and src/arm_record_node.cpp (439-444,529-534). See docs/vendor-handheld-findings.md.
"""
HANDHELD_LAYOUT='vendor-handheld-v1'
MOTOR_LAYOUT='damiao-7-v1'
CAN_ID=0x08
REQUEST=bytes([0x01]+[0xff]*7)

def decode(payload):
    if len(payload)!=8 or payload==REQUEST:return None
    adc=int.from_bytes(payload[:2],'big');joy=int.from_bytes(payload[2:4],'big')
    if adc>4095 or joy>4095:return None
    # Match executable source formula, not the conflicting +/-2.8798 comment.
    angle=(max(0,min(4000,adc))-2000)*.001
    return {'adc1_raw':adc,'joy_raw':joy,'buttons':[bool(payload[4]&(1<<i)) for i in range(5)],
        'buttons_raw':payload[4],'led_raw':payload[5],'reserved_hex':payload[6:].hex(),
        'j7_input_rad':angle,'source_kind':'handheld_adc','unit':'rad',
        'mapping':'vendor-adc-2000-times-0.001/v1','payload_hex':payload.hex()}
