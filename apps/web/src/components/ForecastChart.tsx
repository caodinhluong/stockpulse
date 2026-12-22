import React, { useEffect, useRef } from "react";
import * as echarts from "echarts";
import type { ForecastResponse } from "../lib/api";

interface ForecastChartProps {
  data: ForecastResponse;
}

export default function ForecastChart({ data }: ForecastChartProps) {
  const demandRef = useRef<HTMLDivElement | null>(null);
  const stockRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!demandRef.current || !stockRef.current) return;

    const demandChart = echarts.init(demandRef.current);
    const stockChart = echarts.init(stockRef.current);

    const histDates = data.history.map((h) => h.date);
    const fcDates = data.forecast.points.map((p) => p.date);
    const allDates = [...histDates, ...fcDates];

    const histSeries: Array<number | null> = [
      ...data.history.map((h) => h.units_sold),
      ...fcDates.map(() => null),
    ];
    const lastHistVal = data.history[data.history.length - 1]?.units_sold ?? 0;

    const p50Series: Array<number | null> = [
      ...histDates.slice(0, -1).map(() => null),
      lastHistVal,
      ...data.forecast.points.map((p) => p.p50),
    ];
    const p10Series: Array<number | null> = [
      ...histDates.map(() => null),
      ...data.forecast.points.map((p) => p.p10),
    ];
    const bandSpread: Array<number | null> = [
      ...histDates.map(() => null),
      ...data.forecast.points.map((p) => Math.max(0, Number((p.p90 - p.p10).toFixed(2)))),
    ];

    demandChart.setOption({
      backgroundColor: "transparent",
      tooltip: { trigger: "axis", backgroundColor: "#0f172a", borderColor: "#334155", textStyle: { color: "#f8fafc", fontSize: 11 } },
      legend: { top: 4, textStyle: { color: "#94a3b8", fontSize: 11 } },
      grid: { left: 42, right: 16, top: 36, bottom: 28 },
      xAxis: {
        type: "category",
        data: allDates,
        axisLabel: { color: "#64748b", fontSize: 10 },
        axisLine: { lineStyle: { color: "#334155" } },
      },
      yAxis: {
        type: "value",
        name: "Units/Day",
        nameTextStyle: { color: "#64748b", fontSize: 10 },
        axisLabel: { color: "#64748b", fontSize: 10 },
        splitLine: { lineStyle: { color: "#1e293b" } },
      },
      series: [
        {
          name: "Historical Sales (90d)",
          type: "line",
          data: histSeries,
          smooth: 0.15,
          showSymbol: false,
          lineStyle: { color: "#38bdf8", width: 2 },
        },
        {
          name: "90% CI Lower",
          type: "line",
          stack: "ci-band",
          data: p10Series,
          showSymbol: false,
          lineStyle: { opacity: 0 },
        },
        {
          name: "90% Forecast Band",
          type: "line",
          stack: "ci-band",
          data: bandSpread,
          showSymbol: false,
          lineStyle: { opacity: 0 },
          areaStyle: { color: "rgba(99, 102, 241, 0.22)" },
        },
        {
          name: "Forecast p50 (30d)",
          type: "line",
          data: p50Series,
          smooth: 0.2,
          showSymbol: false,
          lineStyle: { color: "#818cf8", width: 2.5, type: "dashed" },
        },
      ],
    });

    stockChart.setOption({
      backgroundColor: "transparent",
      tooltip: { trigger: "axis", backgroundColor: "#0f172a", borderColor: "#334155", textStyle: { color: "#f8fafc", fontSize: 11 } },
      legend: { top: 4, textStyle: { color: "#94a3b8", fontSize: 11 } },
      grid: { left: 48, right: 16, top: 36, bottom: 28 },
      xAxis: {
        type: "category",
        data: data.inventory_projection.map((p) => p.date),
        axisLabel: { color: "#64748b", fontSize: 10 },
        axisLine: { lineStyle: { color: "#334155" } },
      },
      yAxis: {
        type: "value",
        name: "On-Hand Qty",
        nameTextStyle: { color: "#64748b", fontSize: 10 },
        axisLabel: { color: "#64748b", fontSize: 10 },
        splitLine: { lineStyle: { color: "#1e293b" } },
      },
      series: [
        {
          name: "Projected Inventory Burn-Down",
          type: "line",
          data: data.inventory_projection.map((p) => p.projected_on_hand),
          showSymbol: false,
          areaStyle: { color: "rgba(16, 185, 129, 0.16)" },
          lineStyle: { color: "#10b981", width: 2.5 },
        },
        {
          name: `Reorder Point (${data.sku.reorder_point})`,
          type: "line",
          data: data.inventory_projection.map(() => data.sku.reorder_point),
          showSymbol: false,
          lineStyle: { color: "#f59e0b", width: 1.8, type: "dashed" },
        },
        {
          name: `Safety Stock (${data.sku.safety_stock})`,
          type: "line",
          data: data.inventory_projection.map(() => data.sku.safety_stock),
          showSymbol: false,
          lineStyle: { color: "#f43f5e", width: 1.5, type: "dotted" },
        },
      ],
    });

    const onResize = () => {
      demandChart.resize();
      stockChart.resize();
    };
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      demandChart.dispose();
      stockChart.dispose();
    };
  }, [data]);

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
        <div className="mb-1 flex flex-wrap items-center justify-between gap-2 px-2">
          <span className="text-xs font-bold text-slate-200">
            Daily Demand History &amp; 30-Day Forecast ({data.forecast.model})
          </span>
          <span className="font-mono text-[11px] text-indigo-300">
            14d Backtest WAPE: {data.forecast.wape_pct}% • MAE: {data.forecast.mae_units} u/day
          </span>
        </div>
        <div ref={demandRef} className="h-64 w-full" />
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
        <div className="mb-1 flex items-center justify-between px-2">
          <span className="text-xs font-bold text-slate-200">
            30-Day Inventory Burn-Down vs Reorder Point &amp; Safety Stock
          </span>
          <span className="font-mono text-[11px] text-amber-300">
            On-Hand: {data.sku.on_hand_qty} • ROP: {data.sku.reorder_point} • SS: {data.sku.safety_stock}
          </span>
        </div>
        <div ref={stockRef} className="h-52 w-full" />
      </div>
    </div>
  );
}
