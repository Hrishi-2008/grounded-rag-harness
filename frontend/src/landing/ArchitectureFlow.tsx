import React, { useState } from 'react';
import { motion } from 'framer-motion';
import { ARCHITECTURE_BOXES } from './content';
import { EASE_OUT_EXPO, VIEWPORT_ONCE } from './motionConstants';

interface ArchitectureFlowProps {
  reducedMotion: boolean;
}

const ADJACENCY: Record<string, { nodes: string[]; edges: string[] }> = {
  A: { nodes: ['A', 'B'], edges: ['A-B'] },
  B: { nodes: ['A', 'B', 'C'], edges: ['A-B', 'C-B', 'B-C'] },
  C: { nodes: ['B', 'C', 'D', 'E'], edges: ['E-C', 'C-B', 'B-C', 'C-D'] },
  D: { nodes: ['C', 'D', 'E'], edges: ['C-D', 'D-E'] },
  E: { nodes: ['C', 'D', 'E'], edges: ['D-E', 'E-C'] },
};

const EDGES = [
  {
    id: 'A-B',
    d: 'M100 84 C 100 44, 300 44, 300 84',
    dur: '2.6s',
    begin: '0s',
    dashed: true,
    labelX: 200,
    labelY: 42,
    label: 'OFFLINE',
  },
  {
    id: 'E-C',
    d: 'M900 84 C 900 18, 500 18, 500 84',
    dur: '3.6s',
    begin: '0.3s',
    dashed: true,
    labelX: 700,
    labelY: 16,
    label: 'E → C BUDGET & RETRY',
  },
  {
    id: 'C-B',
    d: 'M500 84 C 500 56, 300 56, 300 84',
    dur: '2.4s',
    begin: '0s',
    dashed: false,
  },
  {
    id: 'B-C',
    d: 'M300 84 C 300 72, 500 72, 500 84',
    dur: '2.4s',
    begin: '1.2s',
    dashed: false,
  },
  {
    id: 'C-D',
    d: 'M500 84 C 500 54, 700 54, 700 84',
    dur: '2.2s',
    begin: '0.2s',
    dashed: false,
  },
  {
    id: 'D-E',
    d: 'M700 84 C 700 54, 900 54, 900 84',
    dur: '2.2s',
    begin: '0.9s',
    dashed: false,
  },
];

const ANCHORS = [100, 300, 500, 700, 900];

export const ArchitectureFlow: React.FC<ArchitectureFlowProps> = ({ reducedMotion }) => {
  const [hoveredNode, setHoveredNode] = useState<string | null>(null);

  const activeInfo = hoveredNode ? ADJACENCY[hoveredNode] : null;

  return (
    <div className="lp-arch-flow">
      {/* Desktop animated SVG connector strip aligned to the 5 column centers */}
      <svg
        className="lp-arch-svg"
        viewBox="0 0 1000 94"
        fill="none"
        aria-hidden="true"
      >
        {EDGES.map((edge) => {
          const isHighlighted = !activeInfo || activeInfo.edges.includes(edge.id);
          const isFocused = Boolean(activeInfo && activeInfo.edges.includes(edge.id));
          return (
            <g
              key={edge.id}
              style={{
                opacity: isHighlighted ? 1 : 0.16,
                transition: 'opacity 0.22s cubic-bezier(0.22, 1, 0.36, 1)',
              }}
            >
              <path
                d={edge.d}
                stroke={isFocused ? 'var(--ink)' : 'var(--line-strong)'}
                strokeWidth={isFocused ? '2.2' : '1.6'}
                strokeDasharray={edge.dashed ? '5 5' : undefined}
                strokeLinecap="round"
                style={{ transition: 'stroke 0.2s ease, stroke-width 0.2s ease' }}
              />
              {edge.label && (
                <text
                  x={edge.labelX}
                  y={edge.labelY}
                  textAnchor="middle"
                  fill="var(--text-muted)"
                  fontSize="9.5"
                  fontFamily="var(--font-mono)"
                  fontWeight="600"
                  letterSpacing="0.06em"
                >
                  {edge.label}
                </text>
              )}
              {!reducedMotion && isHighlighted && (
                <circle
                  r={isFocused ? '4.5' : '3.8'}
                  fill="var(--accent-lime)"
                  stroke="var(--ink)"
                  strokeWidth="1.25"
                >
                  <animateMotion dur={edge.dur} begin={edge.begin} repeatCount="indefinite" path={edge.d} />
                </circle>
              )}
            </g>
          );
        })}

        {/* Anchor dots pointing into each component card */}
        {ANCHORS.map((cx, idx) => {
          const id = ARCHITECTURE_BOXES[idx]?.id;
          const isLit = !activeInfo || activeInfo.nodes.includes(id);
          return (
            <circle
              key={cx}
              cx={cx}
              cy="84"
              r="4.2"
              fill={hoveredNode === id ? 'var(--accent-lime)' : 'var(--ink)'}
              style={{
                opacity: isLit ? 1 : 0.22,
                transition: 'fill 0.2s ease, opacity 0.22s ease',
              }}
            />
          );
        })}
      </svg>

      {/* 5 Interactive Component Cards */}
      <div className="lp-arch-row">
        {ARCHITECTURE_BOXES.map((box, idx) => {
          const isFocused = hoveredNode === box.id;
          const isDimmed = Boolean(activeInfo && !activeInfo.nodes.includes(box.id));
          return (
            <motion.article
              key={box.id}
              tabIndex={0}
              className={`lp-arch-box ${isFocused ? 'is-focused' : ''} ${isDimmed ? 'is-dimmed' : ''}`.trim()}
              onMouseEnter={() => setHoveredNode(box.id)}
              onMouseLeave={() => setHoveredNode(null)}
              onFocus={() => setHoveredNode(box.id)}
              onBlur={() => setHoveredNode(null)}
              initial={{ opacity: 0, y: 18 }}
              whileInView={{ opacity: 1, y: 0 }}
              viewport={VIEWPORT_ONCE}
              transition={{ duration: 0.44, delay: idx * 0.06, ease: EASE_OUT_EXPO }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span className="lp-arch-id">{box.id}</span>
                <span className="badge badge-slate">{box.lane}</span>
              </div>
              <h3 style={{ fontSize: 15, fontWeight: 600 }}>{box.name}</h3>
              <p style={{ fontSize: 12.5, color: 'var(--text-secondary)', lineHeight: 1.5 }}>
                {box.role}
              </p>
            </motion.article>
          );
        })}
      </div>
    </div>
  );
};
