#include "xr_arm_core/damiao_protocol.hpp"
#include "xr_arm_core/joint_calibration.hpp"
#include <cmath>
extern "C" {
int leader_decode(int joint, unsigned short id, const unsigned char* bytes, double* out) {
 if(joint<1 || joint>7) return 0;
 auto f=xr_arm_core::DecodeFeedback(id,bytes,8,xr_arm_core::DefaultA1MotorSpecs()[joint-1]);
 if(!f) return 0;
 out[0]=f->motor_position_rad;out[1]=f->motor_velocity_rad_s;out[2]=f->motor_torque_nm;
 out[3]=f->error_code;out[4]=f->mos_temperature_c;out[5]=f->rotor_temperature_c;return 1;
}
double leader_position(double raw,double zero,int direction,double ratio,double reference) {
 xr_arm_core::JointCalibration c;c.joint_name="leader";c.motor_reference_rad=zero;c.direction=direction;c.joint_rad_per_motor_rad=ratio;c.joint_reference_rad=reference;
 if(!std::isfinite(raw)||!xr_arm_core::ValidateCalibration(c).valid) return NAN;
 return xr_arm_core::MotorToJointPosition(raw,c);
}
int leader_payload(int joint,int query,unsigned char* bytes) {
 if(joint<1||joint>7) return 0;
 auto p=query ? xr_arm_core::MakeStatusQuery(joint) : xr_arm_core::MakeMotorDisableCommand();
 for(int i=0;i<8;i++) bytes[i]=p[i];return query?0x7ff:joint;
}
int leader_home_payload(int joint,int enable,double position,double kp,double kd,unsigned char* bytes) {
 if(joint<1||joint>6||!std::isfinite(position)||!std::isfinite(kp)||!std::isfinite(kd)) return 0;
 if(enable!=0 && enable!=1) return 0;
 if(kp<0||kp>(joint<=4?40.0:12.0)||kd<0||kd>(joint<=4?1.0:0.3)) return 0;
 if(enable) {auto p=xr_arm_core::MakeMotorEnableCommand();for(int i=0;i<8;i++)bytes[i]=p[i];return joint;}
 auto p=xr_arm_core::EncodeMitCommand(xr_arm_core::DefaultA1MotorSpecs()[joint-1],xr_arm_core::MitCommand{position,0.0,kp,kd,0.0});
 if(!p)return 0;
 for(int i=0;i<8;i++)bytes[i]=(*p)[i];return joint;
}
// The official handheld motors quantize MIT torque over +/-30 N m.
static void handheld_effort(unsigned char* bytes, double torque_ff) {
 const auto bits = static_cast<unsigned int>(((static_cast<float>(torque_ff) + 30.f) / 60.f) * 4095.f);
 bytes[6] = static_cast<unsigned char>((bytes[6] & 0xf0U) | (bits >> 8U));
 bytes[7] = static_cast<unsigned char>(bits & 0xffU);
}
int leader_compensated_hold_payload(int joint,double position,double kp,double kd,double torque_ff,unsigned char* bytes) {
 if(!std::isfinite(torque_ff)||std::fabs(torque_ff)>(joint<=4?8.0:2.5)) return 0;
 const int id = leader_home_payload(joint,0,position,kp,kd,bytes);
 if(id) handheld_effort(bytes,torque_ff);
 return id;
}
int leader_gravity_payload(int joint,double kd,double torque_ff,unsigned char* bytes) {
 if(joint<1||joint>6||!std::isfinite(kd)||kd<0||kd>(joint<=4?0.5:0.2)) return 0;
 return leader_compensated_hold_payload(joint,0.0,0.0,kd,torque_ff,bytes);
}
}
