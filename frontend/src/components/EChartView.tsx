"use client";

import { useEffect, useRef } from "react";
import * as echarts from "echarts";

interface EChartViewProps {
  option: Record<string, unknown>;
  height?: number;
}

export function EChartView({ option, height = 300 }: EChartViewProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const chart = echarts.init(el);
    chart.setOption(option, true);

    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.dispose();
    };
  }, [option]);

  return <div ref={containerRef} style={{ width: "100%", height }} />;
}
