import React from 'react';

interface SwashProps {
  width?: number;
  className?: string;
}

export const Swash: React.FC<SwashProps> = ({ width = 88, className = '' }) => (
  <svg
    className={`section-swash ${className}`.trim()}
    width={width}
    height={10}
    viewBox="0 0 88 10"
    fill="none"
    aria-hidden="true"
    focusable="false"
  >
    <path
      d="M2.5 6.8C18.4 3.1 44.2 2.2 85.5 5.4"
      stroke="var(--accent-lime, #B5F23D)"
      strokeWidth="4.2"
      strokeLinecap="round"
    />
  </svg>
);
