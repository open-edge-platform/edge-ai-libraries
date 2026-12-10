// SPDX-License-Identifier: Apache-2.0
// Copyright (C) 2025 Intel Corporation

/**
 * @file ruckig_planner.cpp
 *
 * Maintainer: Yu Yan <yu.yan@intel.com>
 *
 */

#include <algo/public/include/ruckig_planner.hpp>
#include <fb/common/include/logging.hpp>
#include <chrono>

using namespace RTmotion;

namespace trajectory_processing
{
RTmotion::MC_ERROR_CODE RuckigPlanner::plan()
{
  waypoint_error_ = mcErrorCodeGood;
  position_scale_ = 1.0;
  otg_.reset();
  signTransforms(condition_);
  input_.control_interface = ruckig::ControlInterface::Position;
  input_.min_acceleration.reset();

  // Set input parameters
  input_.max_velocity     = { condition_.v_max };
  input_.max_acceleration = { condition_.a_max };
  input_.max_jerk         = { condition_.j_max };

  input_.current_position     = { condition_.q0 };
  input_.current_velocity     = { condition_.v0 };
  input_.current_acceleration = { condition_.a0 };

  input_.target_position     = { condition_.q1 };
  input_.target_velocity     = { condition_.v1 };
  input_.target_acceleration = { condition_.a1 };

  // printf("Debug condition_.a0 %f \n", condition_.a0);

  return otg_.validate_input(input_) ? RTmotion::mcErrorCodeGood :
                                       RTmotion::mcErrorCodeScurveInvalidInput;
}

RTmotion::MC_ERROR_CODE RuckigPlanner::trackVelocity(double delta_time,
                                                     double min_acceleration)
{
  input_.control_interface    = ruckig::ControlInterface::Velocity;
  input_.current_position     = { condition_.q0 };
  input_.current_velocity     = { condition_.v0 };
  input_.current_acceleration = { condition_.a0 };
  input_.target_position      = { 0 };
  input_.target_velocity      = { condition_.v1 };
  input_.target_acceleration  = { condition_.a1 };
  input_.max_acceleration     = { condition_.a_max };
  input_.min_acceleration     = std::array<double, RUCKIG_AXIS_NUM>{
    std::isnan(min_acceleration) ? -condition_.a_max : min_acceleration
  };
  input_.max_jerk                    = { condition_.j_max };
  const double configured_delta_time = otg_.delta_time;
  otg_.delta_time                    = delta_time;
  const auto result                  = otg_.update(input_, output_);
  otg_.delta_time                    = configured_delta_time;
  if (result == ruckig::Result::ErrorInvalidInput)
    return mcErrorCodeScurveInvalidInput;
  if (result < 0)
    return mcErrorCodeScurveNotFeasible;
  point_[mcPositionId]     = output_.new_position[0];
  point_[mcSpeedId]        = output_.new_velocity[0];
  point_[mcAccelerationId] = output_.new_acceleration[0];
  point_[mcJerkId] = (output_.new_acceleration[0] - condition_.a0) / delta_time;
  return mcErrorCodeGood;
}

double* RuckigPlanner::getWaypoint(double t)
{
  if (waypoint_error_ != mcErrorCodeGood)
    return point_;
  auto result = otg_.update(input_, output_);
  if (result == ruckig::Result::ErrorExecutionTimeCalculation &&
      position_scale_ == 1.0)
  {
    // Change only the length unit, not the clock or the physical trajectory.
    // Keep Ruckig in these units until the next position plan.
    position_scale_ = 0.001;
    for (auto* quantity :
         { &input_.current_position, &input_.current_velocity,
           &input_.current_acceleration, &input_.target_position,
           &input_.target_velocity, &input_.target_acceleration,
           &input_.max_velocity, &input_.max_acceleration, &input_.max_jerk })
      (*quantity)[0] *= position_scale_;
    otg_.reset();
    result = otg_.update(input_, output_);
  }
  if (result < 0)
  {
    waypoint_error_          = result == ruckig::Result::ErrorInvalidInput ?
                                   mcErrorCodeScurveInvalidInput :
                                   mcErrorCodeScurveNotFeasible;
    point_[mcPositionId]     = input_.current_position[0] / position_scale_;
    point_[mcSpeedId]        = input_.current_velocity[0] / position_scale_;
    point_[mcAccelerationId] = input_.current_acceleration[0] / position_scale_;
    point_[mcJerkId]         = 0;
    pointSignTransform(point_);
    return point_;
  }
  point_[mcPositionId]     = output_.new_position[0] / position_scale_;
  point_[mcSpeedId]        = output_.new_velocity[0] / position_scale_;
  point_[mcAccelerationId] = output_.new_acceleration[0] / position_scale_;
  point_[mcJerkId] =
      (output_.new_acceleration[0] - input_.current_acceleration[0]) * t /
      position_scale_;

  input_.current_position     = output_.new_position;
  input_.current_velocity     = output_.new_velocity;
  input_.current_acceleration = output_.new_acceleration;

  // printf("Debug t %f, sk %f, vk %f, ak %f, jk %f.\n", output_.time,
  //         point_[mcPositionId], point_[mcSpeedId], point_[mcAccelerationId],
  //         point_[mcJerkId]);

  pointSignTransform(point_);

  return point_;
}

RTmotion::MC_ERROR_CODE RuckigPlanner::getWaypointError() const
{
  return waypoint_error_;
}

void RuckigPlanner::setFrequency(double f)
{
  otg_.delta_time = 1.0 / f;
}

}  // namespace trajectory_processing
