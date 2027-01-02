import React, { useMemo, useState } from 'react';
import type { LiveTelemetryPoint } from '../api/client';
import { TELEMETRY_SERIES } from '../data/mockCorpus';

interface LatencyBarChartProps {
  telemetry: LiveTelemetryPoint[];
  reducedMotion?: boolean;
  height?: number;
  allowSampleFallback?: boolean;
}

interface BarDatum {
  label: string;
  total: number;
  b_ms: number;
  c_ms: number;
  d_ms: number;
  e_ms: number;
  outcome?: string;
}

export const LatencyBarChart: React.FC<LatencyBarChartProps> = ({
  telemetry,
  reducedMotion = false,
  height = 200,
  allowSampleFallback = true,
}) => {
  const isSample = telemetry.length === 0 && allowSampleFallback;

  const data: BarDatum[] = useMemo(() => {
    if (telemetry.length > 0) {
      return telemetry.slice(-10).map((pt) => {
        const b = Math.round(pt.b_ms);
        const c = Math.round(pt.c_ms);
        const d = Math.round(pt.d_ms);
        const e = Math.round(pt.e_ms);
        return {
          label: pt.label,
          total: b + c + d + e,
          b_ms: b,
          c_ms: c,
          d_ms: d,
          e_ms: e,
          outcome: pt.outcome,
        };
      });
    }
    if (!allowSampleFallback) return [];
    return TELEMETRY_SERIES.map((pt) => ({
      label: pt.label,
      total: Math.round(pt.b_ms + pt.c_ms + pt.d_ms + pt.e_ms),
      b_ms: Math.round(pt.b_ms),
      c_ms: Math.round(pt.c_ms),
      d_ms: Math.round(pt.d_ms),
      e_ms: Math.round(pt.e_ms),
    }));
  }, [telemetry, allowSampleFallback]);

  const peakIndex = useMemo(() => {
    if (data.length === 0) return -1;
    let best = 0;
    for (let i = 1; i < data.length; i++) {
      if (data[i].total >= data[best].total) best = i;
    }
    return best;
  }, [data]);

  const [hoveredIndex, setHoveredIndex] = useState<number | null>(null);
  const activeIndex = hoveredIndex ?? peakIndex;

  if (data.length === 0) {
    return (
      <div className="empty-state" style={{ padding: '28px 16px' }}>
        <div className="empty-state-title" style={{ fontSize: 14 }}>No telemetry yet</div>
        <div className="empty-state-desc">
          Run a query in the Query Harness Console to capture live stage latencies.
        </div>
      </div>
    );
  }

  const maxVal = Math.max(100, ...data.map((d) => d.total));
  const chartW = 560;
  const chartH = height;
  const padLeft = 42;
  const padRight = 14;
  const padTop = 34;
  const padBottom = 30;
  const innerW = chartW - padLeft - padRight;
  const innerH = chartH - padTop - padBottom;
  const slotW = innerW / data.length;
  const barW = Math.min(36, Math.max(16, slotW * 0.56));
  const active = activeIndex >= 0 ? data[activeIndex] : null;
  const activeX = activeIndex >= 0 ? padLeft + activeIndex * slotW + slotW / 2 : 0;
  const activeBarH = active ? Math.max(6, (active.total / maxVal) * innerH) : 0;
  const activeY = padTop + innerH - activeBarH;
  const tooltipW = 92;
  const tooltipX = Math.max(padLeft, Math.min(chartW - padRight - tooltipW, activeX - tooltipW / 2));

  const ticks = [0, 0.25, 0.5, 0.75, 1];

  return (
    <div className="latency-chart">
      <div className="latency-chart-meta">
        <div className="row-wrap">
          {isSample ? (
            <span className="badge badge-sample">
              <span className="badge-dot" aria-hidden="true" />
              Sample data
            </span>
          ) : (
            <span className="badge badge-emerald">
              <span className="badge-dot" aria-hidden="true" />
              Live telemetry · {data.length} run{data.length === 1 ? '' : 's'}
            </span>
          )}
          <span className="mono" style={{ fontSize: 10.5, color: 'var(--text-muted)' }}>
            Total online pipeline ms (B + C + D nominal + E)
          </span>
        </div>
      </div>

      <svg
        viewBox={`0 0 ${chartW} ${chartH}`}
        className="latency-svg"
        role="img"
        aria-label={
          isSample
            ? 'Sample data latency bar chart across pipeline runs'
            : 'Live latency bar chart across recent pipeline runs'
        }
      >
        {ticks.map((t) => {
          const y = padTop + innerH - t * innerH;
          const val = Math.round(t * maxVal);
          return (
            <g key={t}>
              <line
                x1={padLeft}
                x2={chartW - padRight}
                y1={y}
                y2={y}
                stroke="rgba(17,17,17,0.06)"
                strokeDasharray={t === 0 ? undefined : '3 4'}
              />
              <text
                x={padLeft - 8}
                y={y + 3.5}
                textAnchor="end"
                fontSize="10"
                fill="#6B7280"
                fontFamily="JetBrains Mono, monospace"
              >
                {val}
              </text>
            </g>
          );
        })}

        {data.map((d, idx) => {
          const cx = padLeft + idx * slotW + slotW / 2;
          const x = cx - barW / 2;
          const h = Math.max(6, (d.total / maxVal) * innerH);
          const y = padTop + innerH - h;
          const isHighlight = idx === activeIndex;
          return (
            <g
              key={`${d.label}-${idx}`}
              onMouseEnter={() => setHoveredIndex(idx)}
              onMouseLeave={() => setHoveredIndex(null)}
              style={{ cursor: 'pointer' }}
            >
              <rect
                x={x}
                y={y}
                width={barW}
                height={h}
                rx={10}
                fill={isHighlight ? '#B5F23D' : '#E7EAE8'}
                style={{
                  transition: reducedMotion ? 'none' : 'fill 0.16s ease, height 0.25s ease, y 0.25s ease',
                }}
              />
              <text
                x={cx}
                y={chartH - 10}
                textAnchor="middle"
                fontSize="10"
                fill={isHighlight ? '#111111' : '#6B7280'}
                fontWeight={isHighlight ? 600 : 400}
                fontFamily="JetBrains Mono, monospace"
              >
                {d.label.slice(-5)}
              </text>
            </g>
          );
        })}

        {active && (
          <g transform={`translate(${tooltipX}, ${Math.max(4, activeY - 30)})`} pointerEvents="none">
            <rect width={tooltipW} height={24} rx={12} fill="#1C1C1C" />
            <text
              x={tooltipW / 2}
              y={15.5}
              textAnchor="middle"
              fontSize="11"
              fontWeight="600"
              fill="#FFFFFF"
              fontFamily="JetBrains Mono, monospace"
            >
              {active.total} ms
            </text>
          </g>
        )}
      </svg>
    </div>
  );
};
