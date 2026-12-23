import { MetricChart } from "@/features/metrics/MetricChart";
import { RunPhaseToggle } from "@/features/metrics/RunPhaseOverlay";
import {
  CHART_MAX_DATA_POINTS,
  type DashboardChartCommonProps,
} from "@/features/metrics/charts";
import { useAppSelector } from "@/store/hooks.ts";
import { selectRunPhasesVisible } from "@/store/reducers/uiConfig.ts";

interface FrameRateChartProps extends DashboardChartCommonProps {
  data: Array<{
    timestamp: number;
    value: number;
    phase?: number;
    streams?: number;
  }>;
  yAxisMax: number;
  showPhases?: boolean;
}

export const FrameRateChart = ({
  data,
  yAxisMax,
  showPhases = false,
  isSummary = false,
  forceDark = false,
  useDemoStyles = false,
}: FrameRateChartProps) => {
  const phasesVisible = useAppSelector(selectRunPhasesVisible);

  return (
    <MetricChart
      title="Frame Rate Over Time"
      titleAction={showPhases ? <RunPhaseToggle /> : undefined}
      data={data}
      dataKeys={["value"]}
      colors={["var(--color-magenta-chart)"]}
      unit=" fps"
      yAxisDomain={[0, yAxisMax]}
      showLegend={false}
      labels={["Frame Rate"]}
      maxDataPoints={CHART_MAX_DATA_POINTS}
      showPhases={showPhases && phasesVisible}
      isSummary={isSummary}
      forceDark={forceDark}
      useDemoStyles={useDemoStyles}
    />
  );
};
