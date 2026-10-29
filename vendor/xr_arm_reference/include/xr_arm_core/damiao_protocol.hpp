#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>

namespace xr_arm_core {

enum class MotorModel {
  kDm4310,
  kDm4340,
};

struct MotorSpec {
  std::uint8_t slave_id;
  std::uint16_t master_id;
  MotorModel model;
};

struct MotorFeedback {
  std::uint8_t slave_id;
  // The high nibble is a motor status code, not an error-only field:
  // 0=disabled, 1=enabled, and documented faults occupy 0x8..0xE.
  std::uint8_t error_code;
  double motor_position_rad;
  double motor_velocity_rad_s;
  double motor_torque_nm;
  std::uint8_t mos_temperature_c;
  std::uint8_t rotor_temperature_c;
};

struct MitCommand {
  double position_rad;
  double velocity_rad_s;
  double kp;
  double kd;
  double torque_nm;
};

struct GripperRawFeedback {
  std::uint8_t slave_id;
  std::uint16_t feedback_id;
  std::uint16_t position_raw;
  std::uint16_t velocity_raw;
  std::uint16_t force_raw;
  std::uint8_t error_code;
  std::uint8_t mos_temperature_c;
  std::uint8_t rotor_temperature_c;
};

constexpr std::uint16_t kStatusQueryCanId = 0x7FF;
constexpr std::uint8_t kGripperSlaveId = 0x08;
constexpr std::uint16_t kGripperFeedbackId = 0x18;

// The arm-owned Damiao gripper uses the same MIT frame shape as the joints,
// but with its own working range and fixed position-hold gains.  The public
// XR convention is 0=closed and 1=open; the vendor controller uses a
// 0..100 closed-percentage internally, so this adapter performs the reversal.
constexpr double kGripperPositionMinimum = -10.0;
constexpr double kGripperPositionMaximum = 55.0;
constexpr double kGripperTravel = 48.0;
constexpr std::uint16_t kGripperEffortCenterRaw = 0x07FF;
constexpr double kGripperEffortHalfRangeRaw = 2048.0;

std::array<std::uint8_t, 8> MakeStatusQuery(std::uint8_t slave_id);

std::optional<std::array<std::uint8_t, 8>> EncodeMitCommand(
    const MotorSpec& motor, const MitCommand& command);

std::array<std::uint8_t, 8> MakeMotorEnableCommand();
std::array<std::uint8_t, 8> MakeMotorDisableCommand();

std::optional<std::array<std::uint8_t, 8>> EncodeGripperPositionCommand(
    double normalized_position);

std::array<std::uint8_t, 8> EncodeGripperRawPositionCommand(
    std::uint16_t position_raw);

double GripperPositionFromRaw(std::uint16_t position_raw) noexcept;

// The gripper reuses the signed 12-bit MIT torque field.  Expose its
// magnitude as a unitless fraction of protocol full scale until an end-effector
// load-cell calibration is available; this must not be labelled as newtons.
double GripperEffortFractionFromRaw(std::uint16_t force_raw) noexcept;

bool IsMotorStatusHealthy(std::uint8_t status_code) noexcept;

std::optional<MotorFeedback> DecodeFeedback(
    std::uint16_t arbitration_id,
    const std::uint8_t* payload,
    std::size_t payload_size,
    const MotorSpec& expected_motor);

std::optional<GripperRawFeedback> DecodeGripperFeedback(
    std::uint16_t arbitration_id,
    const std::uint8_t* payload,
    std::size_t payload_size);

std::array<MotorSpec, 7> DefaultA1MotorSpecs();

}  // namespace xr_arm_core
