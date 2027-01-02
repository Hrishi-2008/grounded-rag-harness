import React, { useRef } from 'react';
import { motion, useInView, useScroll, useSpring } from 'framer-motion';
import { EASE_OUT_EXPO, VIEWPORT_ONCE } from './motionConstants';

interface AnimatedSwashProps {
  width?: number;
  className?: string;
  trigger?: 'mount' | 'inView';
  delay?: number;
}

export const AnimatedSwash: React.FC<AnimatedSwashProps> = ({
  width = 88,
  className = '',
  trigger = 'inView',
  delay = 0.08,
}) => {
  const ref = useRef<SVGSVGElement | null>(null);
  const inView = useInView(ref, { once: true, amount: 'some' });
  const show = trigger === 'mount' || inView;

  return (
    <svg
      ref={ref}
      className={`section-swash ${className}`.trim()}
      width={width}
      height={10}
      viewBox="0 0 88 10"
      fill="none"
      aria-hidden="true"
      focusable="false"
    >
      <motion.path
        d="M2.5 6.8C18.4 3.1 44.2 2.2 85.5 5.4"
        stroke="var(--accent-lime, #B5F23D)"
        strokeWidth="4.2"
        strokeLinecap="round"
        initial={{ pathLength: 0, opacity: 0 }}
        animate={show ? { pathLength: 1, opacity: 1 } : { pathLength: 0, opacity: 0 }}
        transition={{ duration: 0.62, delay, ease: EASE_OUT_EXPO }}
      />
    </svg>
  );
};

interface SpotlightCardProps {
  children: React.ReactNode;
  className?: string;
  style?: React.CSSProperties;
  delay?: number;
}

export const SpotlightCard: React.FC<SpotlightCardProps> = ({
  children,
  className = '',
  style,
  delay = 0,
}) => {
  const ref = useRef<HTMLElement | null>(null);

  const handleMouseMove = (e: React.MouseEvent<HTMLElement>) => {
    const el = ref.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    el.style.setProperty('--spot-x', `${e.clientX - rect.left}px`);
    el.style.setProperty('--spot-y', `${e.clientY - rect.top}px`);
  };

  return (
    <motion.article
      ref={ref}
      className={`lp-card lp-spotlight-card ${className}`.trim()}
      style={style}
      onMouseMove={handleMouseMove}
      initial={{ opacity: 0, y: 20 }}
      whileInView={{ opacity: 1, y: 0 }}
      viewport={VIEWPORT_ONCE}
      transition={{ duration: 0.48, delay, ease: EASE_OUT_EXPO }}
    >
      {children}
    </motion.article>
  );
};

export const ScrollProgressBar: React.FC = () => {
  const { scrollYProgress } = useScroll();
  const scaleX = useSpring(scrollYProgress, {
    stiffness: 280,
    damping: 34,
    restDelta: 0.001,
  });

  return <motion.div className="lp-scroll-progress" style={{ scaleX }} aria-hidden="true" />;
};
