#pragma once

#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace xr_arm_core {

// A reference-pair mapping keeps the mechanical reference explicit. It does
// not assume that the motor's electrical zero is the robot joint zero.
struct JointCalibration {
  std::string joint_name;
  double motor_reference_rad{0.0};
  double joint_reference_rad{0.0};
  std::int8_t direction{1};
  double joint_rad_per_motor_rad{1.0};
  double home_position_rad{0.0};
  double home_enter_tolerance_rad{0.01};
  double home_exit_tolerance_rad{0.02};
};

struct CalibrationValidation {
  bool valid{false};
  std::string reason;
};

struct ProfileJointCalibration {
  std::string source_motor_name;
  JointCalibration calibration;
};

// File parsing stays in the ROS/configuration adapter. This ROS-independent
// representation owns the safety validation and conversion semantics.
struct CalibrationProfile {
  std::uint32_t schema_version{0};
  std::string profile_id;
  std::string robot_serial;
  std::string status;
  std::string verified_at;
  std::string verified_by;
  std::string reviewed_by;
  std::string model_id;
  std::string profile_sha256;
  std::string supersedes_profile_id;
  std::vector<ProfileJointCalibration> joints;
};

struct RawJointSample {
  std::string motor_name;
  double position_rad{0.0};
  double velocity_rad_s{0.0};
};

struct CalibratedJointStateResult {
  bool valid{false};
  std::string reason;
  std::vector<std::string> joint_names;
  std::vector<double> positions_rad;
  std::vector<double> velocities_rad_s;
};

const std::array<std::string, 14>& ExpectedRobotJointNames();
const std::array<std::string, 14>& ExpectedRawMotorNames();

CalibrationValidation ValidateCalibration(const JointCalibration& calibration);

// 运行时数据可用性校验(总纲 runtime-governance-split.md §10 阶段 C):
// 只校验数据能否安全驱动标定关节状态(schema/14 轴/映射/方向/比例/有限/
// 滞回);签核、serial/model_id 绑定与 profile SHA 等证据完备性检查已移至
// tools/ci/validate-calibration.py --require-verified(合并/交付层)。
// 函数名与签名保持不变,便于历史调用点与当前 Driver1/守卫链路继续复用。
CalibrationValidation ValidateVerifiedCalibrationProfile(
    const CalibrationProfile& profile,
    const std::string& expected_robot_serial);

CalibratedJointStateResult CalibrateJointState(
    const CalibrationProfile& profile,
    const std::string& expected_robot_serial,
    const std::vector<RawJointSample>& raw_samples);

// Converts raw motor feedback into robot joint space. This never snaps values
// to zero; the returned value preserves the measured position.
double MotorToJointPosition(double motor_position_rad,
                            const JointCalibration& calibration);

// Hysteresis avoids a noisy home/not-home result around the boundary:
// - outside -> inside uses the smaller enter tolerance
// - inside -> outside uses the larger exit tolerance
bool UpdateHomeRegion(double joint_position_rad,
                      const JointCalibration& calibration,
                      bool was_inside_home_region);

double HomePositionError(double joint_position_rad,
                         const JointCalibration& calibration);

}  // namespace xr_arm_core
