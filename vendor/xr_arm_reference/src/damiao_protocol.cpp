#include "xr_arm_core/damiao_protocol.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

namespace xr_arm_core {
namespace {

struct MotorLimits {
  double position;
  double velocity;
  double torque;
};

MotorLimits LimitsFor(const MotorModel model) {
  switch (model) {
    case MotorModel::kDm4310:
      return {12.5, 30.0, 10.0};
    case MotorModel::kDm4340:
      return {12.5, 8.0, 28.0};
  }
  return {0.0, 0.0, 0.0};
}

double UintToFloat(const std::uint32_t value, const double minimum,
                   const double maximum, const unsigned int bits) {
  const auto maximum_integer = (std::uint32_t{1} << bits) - 1U;
  return static_cast<double>(value) * (maximum - minimum) /
             static_cast<double>(maximum_integer) +
         minimum;
}

std::uint32_t FloatToUint(const double value, const double minimum,
                          const double maximum, const unsigned int bits) {
  const auto maximum_integer = (std::uint32_t{1} << bits) - 1U;
  return static_cast<std::uint32_t>(
      (value - minimum) * static_cast<double>(maximum_integer) /
      (maximum - minimum));
}

}  // namespace

std::array<std::uint8_t, 8> MakeStatusQuery(const std::uint8_t slave_id) {
  return {slave_id, 0x00, 0xCC, 0x00, 0x00, 0x00, 0x00, 0x00};
}

std::optional<std::array<std::uint8_t, 8>> EncodeMitCommand(
    const MotorSpec& motor, const MitCommand& command) {
  const auto limits = LimitsFor(motor.model);
  if (!std::isfinite(command.position_rad) ||
      !std::isfinite(command.velocity_rad_s) || !std::isfinite(command.kp) ||
      !std::isfinite(command.kd) || !std::isfinite(command.torque_nm) ||
      command.position_rad < -limits.position ||
      command.position_rad > limits.position ||
      command.velocity_rad_s < -limits.velocity ||
      command.velocity_rad_s > limits.velocity || command.kp < 0.0 ||
      command.kp > 500.0 || command.kd < 0.0 || command.kd > 5.0 ||
      command.torque_nm < -limits.torque ||
      command.torque_nm > limits.torque) {
    return std::nullopt;
  }

  const auto position = FloatToUint(
      command.position_rad, -limits.position, limits.position, 16);
  const auto velocity = FloatToUint(
      command.velocity_rad_s, -limits.velocity, limits.velocity, 12);
  const auto kp = FloatToUint(command.kp, 0.0, 500.0, 12);
  const auto kd = FloatToUint(command.kd, 0.0, 5.0, 12);
  const auto torque = FloatToUint(
      command.torque_nm, -limits.torque, limits.torque, 12);

  return std::array<std::uint8_t, 8>{
      static_cast<std::uint8_t>(position >> 8U),
      static_cast<std::uint8_t>(position),
      static_cast<std::uint8_t>(velocity >> 4U),
      static_cast<std::uint8_t>(((velocity & 0x0FU) << 4U) | (kp >> 8U)),
      static_cast<std::uint8_t>(kp),
      static_cast<std::uint8_t>(kd >> 4U),
      static_cast<std::uint8_t>(((kd & 0x0FU) << 4U) | (torque >> 8U)),
      static_cast<std::uint8_t>(torque),
  };
}

std::array<std::uint8_t, 8> MakeMotorEnableCommand() {
  return {0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFC};
}

std::array<std::uint8_t, 8> MakeMotorDisableCommand() {
  return {0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFD};
}

std::optional<std::array<std::uint8_t, 8>> EncodeGripperPositionCommand(
    const double normalized_position) {
  if (!std::isfinite(normalized_position) || normalized_position < 0.0 ||
      normalized_position > 1.0) {
    return std::nullopt;
  }

  // Current ArmApi 1.1 maps its closed-percentage to 0..48 in the gripper
  // motor's -10..55 MIT position range.  XR exposes the opposite convention
  // (0=closed, 1=open), hence 48 * (1-position).
  const double motor_position = kGripperTravel * (1.0 - normalized_position);
  const auto position = FloatToUint(motor_position, kGripperPositionMinimum,
                                    kGripperPositionMaximum, 16);
  return EncodeGripperRawPositionCommand(position);
}

std::array<std::uint8_t, 8> EncodeGripperRawPositionCommand(
    const std::uint16_t position_raw) {
  return std::array<std::uint8_t, 8>{
      static_cast<std::uint8_t>(position_raw >> 8U),
      static_cast<std::uint8_t>(position_raw),
      0x7F,
      0xF0,
      0xF5,
      0x19,
      0x97,
      0xFF,
  };
}

double GripperPositionFromRaw(const std::uint16_t position_raw) noexcept {
  const double motor_position = UintToFloat(
      position_raw, kGripperPositionMinimum, kGripperPositionMaximum, 16);
  const double closed_fraction =
      std::clamp(motor_position / kGripperTravel, 0.0, 1.0);
  return 1.0 - closed_fraction;
}

double GripperEffortFractionFromRaw(const std::uint16_t force_raw) noexcept {
  const auto bounded = std::min<std::uint16_t>(force_raw, 0x0FFFU);
  const int signed_delta = static_cast<int>(bounded) -
                           static_cast<int>(kGripperEffortCenterRaw);
  return std::clamp(std::abs(static_cast<double>(signed_delta)) /
                        kGripperEffortHalfRangeRaw,
                    0.0, 1.0);
}

bool IsMotorStatusHealthy(const std::uint8_t status_code) noexcept {
  // Fail closed for undocumented states. Damiao reports normal disabled and
  // enabled operation as 0 and 1; actual fault states are 0x8 through 0xE.
  return status_code == 0x00U || status_code == 0x01U;
}

std::optional<MotorFeedback> DecodeFeedback(
    const std::uint16_t arbitration_id, const std::uint8_t* payload,
    const std::size_t payload_size, const MotorSpec& expected_motor) {
  if (payload == nullptr || payload_size != 8U) {
    return std::nullopt;
  }

  const auto payload_motor_id = static_cast<std::uint8_t>(payload[0] & 0x0FU);
  const bool matching_master_id = arbitration_id == expected_motor.master_id;
  const bool matching_payload_id = payload_motor_id == expected_motor.slave_id;
  if (!matching_master_id || !matching_payload_id) {
    return std::nullopt;
  }

  const auto position_raw = static_cast<std::uint16_t>(
      (static_cast<std::uint16_t>(payload[1]) << 8U) | payload[2]);
  const auto velocity_raw = static_cast<std::uint16_t>(
      (static_cast<std::uint16_t>(payload[3]) << 4U) | (payload[4] >> 4U));
  const auto torque_raw = static_cast<std::uint16_t>(
      (static_cast<std::uint16_t>(payload[4] & 0x0FU) << 8U) | payload[5]);
  const auto limits = LimitsFor(expected_motor.model);

  return MotorFeedback{
      expected_motor.slave_id,
      static_cast<std::uint8_t>(payload[0] >> 4U),
      UintToFloat(position_raw, -limits.position, limits.position, 16),
      UintToFloat(velocity_raw, -limits.velocity, limits.velocity, 12),
      UintToFloat(torque_raw, -limits.torque, limits.torque, 12),
      payload[6],
      payload[7],
  };
}

std::optional<GripperRawFeedback> DecodeGripperFeedback(
    const std::uint16_t arbitration_id, const std::uint8_t* payload,
    const std::size_t payload_size) {
  if (payload == nullptr || payload_size != 8U ||
      arbitration_id != kGripperFeedbackId ||
      (payload[0] & 0x0FU) != kGripperSlaveId) {
    return std::nullopt;
  }

  const auto position_raw = static_cast<std::uint16_t>(
      (static_cast<std::uint16_t>(payload[1]) << 8U) | payload[2]);
  const auto velocity_raw = static_cast<std::uint16_t>(
      (static_cast<std::uint16_t>(payload[3]) << 4U) | (payload[4] >> 4U));
  const auto force_raw = static_cast<std::uint16_t>(
      (static_cast<std::uint16_t>(payload[4] & 0x0FU) << 8U) | payload[5]);

  return GripperRawFeedback{
      kGripperSlaveId,
      kGripperFeedbackId,
      position_raw,
      velocity_raw,
      force_raw,
      static_cast<std::uint8_t>(payload[0] >> 4U),
      payload[6],
      payload[7],
  };
}

std::array<MotorSpec, 7> DefaultA1MotorSpecs() {
  return {{{1, 0x11, MotorModel::kDm4340},
           {2, 0x12, MotorModel::kDm4340},
           {3, 0x13, MotorModel::kDm4340},
           {4, 0x14, MotorModel::kDm4340},
           {5, 0x15, MotorModel::kDm4310},
           {6, 0x16, MotorModel::kDm4310},
           {7, 0x17, MotorModel::kDm4310}}};
}

}  // namespace xr_arm_core
