"use client";

import { useEffect, useId, useMemo, useRef } from "react";
import {
  CategoryScale,
  Chart,
  Filler,
  Legend,
  LinearScale,
  LineController,
  LineElement,
  PointElement,
  Tooltip,
} from "chart.js";

Chart.register(
  LineController,
  LineElement,
  PointElement,
  LinearScale,
  CategoryScale,
  Tooltip,
  Legend,
  Filler,
);

export type DemandPoint = { month: string; index: number };

type NormalizedSeries = {
  labels: string[];
  values: Array<number | null>;
};

function expandMonthlySeries(series: DemandPoint[]): NormalizedSeries {
  if (series.length === 0) return { labels: [], values: [] };
  const sorted = [...series].sort((a, b) => a.month.localeCompare(b.month));
  const byMonth = new Map<string, number>();
  for (const pt of sorted) {
    byMonth.set(pt.month, pt.index);
  }
  const first = sorted[0]?.month ?? "";
  const last = sorted[sorted.length - 1]?.month ?? "";
  const ym = /^(\d{4})-(\d{2})$/;
  const startMatch = ym.exec(first);
  const endMatch = ym.exec(last);
  if (!startMatch || !endMatch) {
    return {
      labels: sorted.map((p) => p.month),
      values: sorted.map((p) => p.index),
    };
  }
  let year = Number(startMatch[1]);
  let month = Number(startMatch[2]);
  const endYear = Number(endMatch[1]);
  const endMonth = Number(endMatch[2]);

  const labels: string[] = [];
  const values: Array<number | null> = [];
  let guard = 0;
  while ((year < endYear || (year === endYear && month <= endMonth)) && guard < 120) {
    const key = `${year}-${String(month).padStart(2, "0")}`;
    labels.push(key);
    values.push(byMonth.has(key) ? (byMonth.get(key) ?? null) : null);
    month += 1;
    if (month > 12) {
      month = 1;
      year += 1;
    }
    guard += 1;
  }
  return { labels, values };
}

export function DemandChart({
  series,
  keyword,
}: {
  series: DemandPoint[];
  keyword: string;
}) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const chartRef = useRef<Chart<"line", Array<number | null>, string> | null>(null);
  const captionId = useId();
  const summaryId = useId();

  const normalized = useMemo(() => expandMonthlySeries(series), [series]);
  const summaryText = useMemo(() => {
    const valid = normalized.values.filter((v): v is number => v !== null);
    if (valid.length === 0) {
      return `No monthly demand observations recorded for ${keyword}.`;
    }
    const minVal = Math.min(...valid);
    const maxVal = Math.max(...valid);
    const firstLabel = normalized.labels[0] ?? "";
    const lastLabel = normalized.labels[normalized.labels.length - 1] ?? "";
    return `Monthly relative interest (0–100) for ${keyword} from ${firstLabel} to ${lastLabel}: min ${minVal}, peak ${maxVal}. Missing months are shown as gaps.`;
  }, [keyword, normalized]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || normalized.labels.length === 0) return;

    const readThemeColors = () => {
      const meta = document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]')?.content;
      const isDark =
        meta === "dark" ||
        (meta !== "light" && window.matchMedia("(prefers-color-scheme: dark)").matches);
      return {
        accent: isDark ? "#9fe870" : "#1c6b33",
        muted: isDark ? "#a3aba0" : "#454745",
        grid: isDark ? "#282f26" : "#dfe4d8",
      };
    };

    const colors = readThemeColors();

    chartRef.current?.destroy();
    chartRef.current = new Chart(canvas, {
      type: "line",
      data: {
        labels: normalized.labels,
        datasets: [
          {
            label: "Relative interest (0–100)",
            data: normalized.values,
            borderColor: colors.accent,
            backgroundColor: "rgba(159, 232, 112, 0.22)",
            pointBackgroundColor: colors.accent,
            pointRadius: 3,
            pointHoverRadius: 5,
            borderWidth: 2,
            tension: 0.2,
            spanGaps: false,
            fill: true,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        layout: {
          padding: { top: 12, right: 8, bottom: 4, left: 4 },
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (ctx) => {
                const raw = ctx.parsed.y;
                return raw === null
                  ? "Relative interest: No reading"
                  : `Relative interest: ${raw}/100`;
              },
            },
          },
        },
        scales: {
          y: {
            min: 0,
            max: 100,
            ticks: { stepSize: 25, color: colors.muted },
            grid: { color: colors.grid },
            title: { display: false },
          },
          x: {
            ticks: { maxRotation: 0, autoSkip: true, maxTicksLimit: 8, color: colors.muted },
            grid: { color: colors.grid },
          },
        },
      },
    });

    const syncChartTheme = () => {
      const chart = chartRef.current;
      if (!chart) return;
      const next = readThemeColors();
      const dataset = chart.data.datasets[0];
      if (dataset) {
        dataset.borderColor = next.accent;
        dataset.pointBackgroundColor = next.accent;
      }
      if (chart.options.scales?.y?.ticks) chart.options.scales.y.ticks.color = next.muted;
      if (chart.options.scales?.y?.grid) chart.options.scales.y.grid.color = next.grid;
      if (chart.options.scales?.x?.ticks) chart.options.scales.x.ticks.color = next.muted;
      if (chart.options.scales?.x?.grid) chart.options.scales.x.grid.color = next.grid;
      chart.update("none");
    };

    const mql = window.matchMedia("(prefers-color-scheme: dark)");
    window.addEventListener("color-scheme-change", syncChartTheme);
    mql.addEventListener("change", syncChartTheme);

    return () => {
      window.removeEventListener("color-scheme-change", syncChartTheme);
      mql.removeEventListener("change", syncChartTheme);
      chartRef.current?.destroy();
      chartRef.current = null;
    };
  }, [normalized]);

  if (normalized.labels.length === 0) {
    return <p className="muted">No monthly demand series available.</p>;
  }

  return (
    <figure className="mi-chart-figure">
      <p className="mi-chart-subtitle">Relative interest (0–100)</p>
      <div className="mi-chart-canvas-wrap">
        <canvas
          ref={canvasRef}
          aria-describedby={summaryId}
          aria-label={`Monthly relative interest chart for ${keyword}`}
          role="img"
        />
      </div>
      <figcaption id={summaryId} className="muted">
        {summaryText}
      </figcaption>
      <details className="mi-chart-table-details">
        <summary>View monthly demand table</summary>
        <div
          tabIndex={0}
          role="region"
          aria-labelledby={captionId}
          className="table-wrap"
        >
          <table>
            <caption id={captionId}>
              Monthly relative interest (0–100) for {keyword}
            </caption>
            <thead>
              <tr>
                <th scope="col">Month</th>
                <th scope="col">Relative interest (0–100)</th>
              </tr>
            </thead>
            <tbody>
              {normalized.labels.map((label, idx) => (
                <tr key={label}>
                  <th scope="row">{label}</th>
                  <td>{normalized.values[idx] === null ? "Missing" : normalized.values[idx]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  );
}
