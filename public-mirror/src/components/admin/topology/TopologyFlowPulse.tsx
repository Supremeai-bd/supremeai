import React from 'react';
import type { MeshEdge } from '../meshGraphLayout';

// বাংলা মন্তব্য: market-lab-এর beads/lines ধারণা থেকে অনুপ্রাণিত টপোলজি ডেটা-ফ্লো পালস —
// প্রতিটি এজ বরাবর source→target দিকে চলমান ছোট বিড, যাতে কোন দিকে ডেটা যাচ্ছে এক নজরে বোঝা যায়।

// Reduced-motion পছন্দ থাকলে ডিফল্টে ফ্লো অ্যানিমেশন বন্ধ (market-lab-এর "lighter" দর্শন)।
export function prefersReducedFlowMotion(): boolean {
  try {
    return (
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    );
  } catch {
    return false;
  }
}

// EDGE_COLORS-এর muted rgba-র বদলে পালসের জন্য উজ্জ্বল solid রং (kind অনুযায়ী)।
export const FLOW_PULSE_COLORS: Record<MeshEdge['kind'], string> = {
  control: '#38bdf8',
  runtime: '#60a5fa',
  data: '#a78bfa',
  deploy: '#fbbf24',
};

const BASE_DURATIONS = [3.2, 3.8, 4.4, 5.0];

// প্রতিটি এজের পালস যাতে একসাথে না চলে, তাই index অনুযায়ী dur/begin stagger করা হয়।
export function flowPulseTiming(index: number, slowed = false): { dur: string; begin: string } {
  const base = BASE_DURATIONS[index % BASE_DURATIONS.length];
  const offset = (index % 5) * 0.7;
  return {
    dur: `${(slowed ? base * 1.5 : base).toFixed(1)}s`,
    begin: offset === 0 ? '0s' : `-${offset.toFixed(1)}s`,
  };
}

interface TopologyFlowPulseProps {
  /** SVG path (বা line) ডেটা যার বরাবর পালস ভ্রমণ করবে — source→target দিকেই। */
  path: string;
  color: string;
  index?: number;
  /** সতর্কতা (degraded/warning) এজে ধীর পালস। */
  slowed?: boolean;
  /** traced/selected/hover-সংযুক্ত এজে বড় ও উজ্জ্বল বিড। */
  emphasized?: boolean;
  testId?: string;
}

export const TopologyFlowPulse: React.FC<TopologyFlowPulseProps> = ({
  path,
  color,
  index = 0,
  slowed = false,
  emphasized = false,
  testId,
}) => {
  const { dur, begin } = flowPulseTiming(index, slowed);
  return (
    <g data-testid={testId} pointerEvents="none">
      <animateMotion dur={dur} begin={begin} repeatCount="indefinite" path={path} />
      <circle r={emphasized ? 5 : 4} fill={color} opacity={emphasized ? 0.28 : 0.18} />
      <circle r={emphasized ? 2.8 : 2.1} fill={color} opacity={emphasized ? 0.95 : 0.8} />
    </g>
  );
};
