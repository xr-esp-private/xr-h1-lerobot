#include "xr_arm_core/joint_calibration.hpp"

#include <cmath>
#include <stdexcept>
#include <unordered_map>
#include <utility>

namespace xr_arm_core {
namespace {

const std::array<std::string, 14> kExpectedRobotJointNames{
    "left_joint_1",  "left_joint_2",  "left_joint_3",  "left_joint_4",
    "left_joint_5",  "left_joint_6",  "left_joint_7",  "right_joint_1",
    "right_joint_2", "right_joint_3", "right_joint_4", "right_joint_5",
    "right_joint_6", "right_joint_7",
};

const std::array<std::string, 14> kExpectedRawMotorNames{
    "left_motor_1",  "left_motor_2",  "left_motor_3",  "left_motor_4",
    "left_motor_5",  "left_motor_6",  "left_motor_7",  "right_motor_1",
    "right_motor_2", "right_motor_3", "right_motor_4", "right_motor_5",
    "right_motor_6", "right_motor_7",
};

}  // namespace

const std::array<std::string, 14>& ExpectedRobotJointNames() {
  return kExpectedRobotJointNames;
}

const std::array<std::string, 14>& ExpectedRawMotorNames() {
  return kExpectedRawMotorNames;
}

CalibrationValidation ValidateCalibration(
    const JointCalibration& calibration) {
  if (calibration.joint_name.empty()) {
    return {false, "joint_name is empty"};
  }
  if (!std::isfinite(calibration.motor_reference_rad) ||
      !std::isfinite(calibration.joint_reference_rad) ||
      !std::isfinite(calibration.joint_rad_per_motor_rad) ||
      !std::isfinite(calibration.home_position_rad) ||
      !std::isfinite(calibration.home_enter_tolerance_rad) ||
      !std::isfinite(calibration.home_exit_tolerance_rad)) {
    return {false, "all calibration numbers must be finite"};
  }
  if (calibration.direction != 1 && calibration.direction != -1) {
    return {false, "direction must be +1 or -1"};
  }
  if (calibration.joint_rad_per_motor_rad <= 0.0) {
    return {false, "joint_rad_per_motor_rad must be positive"};
  }
  if (calibration.home_enter_tolerance_rad < 0.0) {
    return {false, "home_enter_tolerance_rad cannot be negative"};
  }
  if (calibration.home_exit_tolerance_rad <
      calibration.home_enter_tolerance_rad) {
    return {false,
            "home_exit_tolerance_rad must be greater than or equal to the "
            "enter tolerance"};
  }
  return {true, {}};
}

CalibrationValidation ValidateVerifiedCalibrationProfile(
    const CalibrationProfile& profile,
    const std::string& expected_robot_serial) {
  // 运行时数据可用性合同(docs/runtime-governance-split.md §10 阶段 C):
  // 只回答"这份数据能否安全驱动标定关节状态"。证据完备性(双人签核、
  // serial/model_id 绑定、profile SHA)已移至 tools/ci/validate-calibration.py
  // --require-verified(合并/交付层)。函数名与签名保持不变,便于历史接口与
  // 当前 Driver1/守卫链路继续复用。
  (void)expected_robot_serial;
  if (profile.schema_version != 1) {
    return {false, "schema_version must be 1"};
  }
  if (profile.joints.size() != kExpectedRobotJointNames.size()) {
    return {false, "calibration profile must contain exactly 14 joints"};
  }

  for (std::size_t index = 0; index < profile.joints.size(); ++index) {
    const auto& joint = profile.joints[index];
    if (joint.calibration.joint_name != kExpectedRobotJointNames[index]) {
      return {false, "unexpected joint order or name at index " +
                         std::to_string(index)};
    }
    if (joint.source_motor_name != kExpectedRawMotorNames[index]) {
      return {false, "unexpected source motor for " +
                         joint.calibration.joint_name};
    }
    const auto joint_validation = ValidateCalibration(joint.calibration);
    if (!joint_validation.valid) {
      return {false, joint.calibration.joint_name + ": " +
                         joint_validation.reason};
    }
  }
  return {true, {}};
}

CalibratedJointStateResult CalibrateJointState(
    const CalibrationProfile& profile,
    const std::string& expected_robot_serial,
    const std::vector<RawJointSample>& raw_samples) {
  const auto profile_validation =
      ValidateVerifiedCalibrationProfile(profile, expected_robot_serial);
  if (!profile_validation.valid) {
    return {false, profile_validation.reason, {}, {}, {}};
  }
  if (raw_samples.size() != kExpectedRawMotorNames.size()) {
    return {false, "raw state must contain exactly 14 motor samples", {}, {},
            {}};
  }

  std::unordered_map<std::string, const RawJointSample*> samples_by_name;
  samples_by_name.reserve(raw_samples.size());
  for (const auto& sample : raw_samples) {
    if (!std::isfinite(sample.position_rad) ||
        !std::isfinite(sample.velocity_rad_s)) {
      return {false, sample.motor_name + " contains a non-finite value", {},
              {}, {}};
    }
    const auto inserted = samples_by_name.emplace(sample.motor_name, &sample);
    if (!inserted.second) {
      return {false, "duplicate raw motor sample: " + sample.motor_name, {},
              {}, {}};
    }
  }

  CalibratedJointStateResult result;
  result.joint_names.reserve(profile.joints.size());
  result.positions_rad.reserve(profile.joints.size());
  result.velocities_rad_s.reserve(profile.joints.size());
  for (const auto& joint : profile.joints) {
    const auto sample = samples_by_name.find(joint.source_motor_name);
    if (sample == samples_by_name.end()) {
      return {false, "missing raw motor sample: " + joint.source_motor_name,
              {}, {}, {}};
    }
    const auto& calibration = joint.calibration;
    const auto signed_scale = static_cast<double>(calibration.direction) *
                              calibration.joint_rad_per_motor_rad;
    result.joint_names.push_back(calibration.joint_name);
    result.positions_rad.push_back(
        MotorToJointPosition(sample->second->position_rad, calibration));
    result.velocities_rad_s.push_back(sample->second->velocity_rad_s *
                                      signed_scale);
  }
  result.valid = true;
  return result;
}

double MotorToJointPosition(const double motor_position_rad,
                            const JointCalibration& calibration) {
  const auto validation = ValidateCalibration(calibration);
  if (!validation.valid) {
    throw std::invalid_argument("invalid joint calibration: " +
                                validation.reason);
  }
  if (!std::isfinite(motor_position_rad)) {
    throw std::invalid_argument("motor_position_rad must be finite");
  }

  const auto signed_scale =
      static_cast<double>(calibration.direction) *
      calibration.joint_rad_per_motor_rad;
  return calibration.joint_reference_rad +
         (motor_position_rad - calibration.motor_reference_rad) * signed_scale;
}

bool UpdateHomeRegion(const double joint_position_rad,
                      const JointCalibration& calibration,
                      const bool was_inside_home_region) {
  const auto validation = ValidateCalibration(calibration);
  if (!validation.valid) {
    throw std::invalid_argument("invalid joint calibration: " +
                                validation.reason);
  }
  if (!std::isfinite(joint_position_rad)) {
    return false;
  }

  const auto tolerance =
      was_inside_home_region ? calibration.home_exit_tolerance_rad
                             : calibration.home_enter_tolerance_rad;
  return std::abs(HomePositionError(joint_position_rad, calibration)) <=
         tolerance;
}

double HomePositionError(const double joint_position_rad,
                         const JointCalibration& calibration) {
  return joint_position_rad - calibration.home_position_rad;
}

}  // namespace xr_arm_core
