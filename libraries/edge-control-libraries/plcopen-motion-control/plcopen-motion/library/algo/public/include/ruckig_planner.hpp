// SPDX-License-Identifier: Apache-2.0
// Copyright (C) 2025 Intel Corporation

/**
 * @file ruckig_planner.hpp
 *
 * Maintainer: Yu Yan <yu.yan@intel.com>
 *
 */

#pragma once

#include <algo/common/include/scurve_planner.hpp>
#include <ruckig/ruckig.hpp>

#define RUCKIG_DEFAULT_FREQUENCY 0.001
#define RUCKIG_AXIS_NUM 1

namespace trajectory_processing
{
class RuckigPlanner : public ScurvePlanner
{
public:
  RuckigPlanner()  = default;
  ~RuckigPlanner() = default;

  RTmotion::MC_ERROR_CODE plan() override;
  // Tracking has a per-call timestep; it must not change the position clock.
  // NAN selects the symmetric lower acceleration bound.
  RTmotion::MC_ERROR_CODE trackVelocity(double delta_time,
                                        double min_acceleration = NAN);
  // On failure the returned point is the last input state; check the error
  // before using it. A numerical failure gets one equivalent scaled solve.
  double* getWaypoint(double t) override;
  void setFrequency(double f) override;
  RTmotion::MC_ERROR_CODE getWaypointError() const;

  ruckig::Ruckig<RUCKIG_AXIS_NUM> otg_ =
      ruckig::Ruckig<RUCKIG_AXIS_NUM>(RUCKIG_DEFAULT_FREQUENCY);
  ruckig::InputParameter<RUCKIG_AXIS_NUM> input_;
  ruckig::OutputParameter<RUCKIG_AXIS_NUM> output_;

private:
  RTmotion::MC_ERROR_CODE waypoint_error_ = RTmotion::mcErrorCodeGood;
  double position_scale_                  = 1.0;
};

}  // namespace trajectory_processing
