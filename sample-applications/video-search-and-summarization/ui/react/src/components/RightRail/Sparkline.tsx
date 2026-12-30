// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { FC, useId } from 'react';

interface SparklineProps {
  values: (number | null | undefined)[];
  /** Fixed upper bound (100 for percentages); defaults to the series max. */
  max?: number;
  width?: number;
  height?: number;
  className?: string;
}

/** Tiny inline trend line. Gaps (null) break the line instead of dropping to 0. */
const Sparkline: FC<SparklineProps> = ({ values, max, width = 56, height = 18, className }) => {
  const gradientId = `spark-${useId().replace(/[^A-Za-z0-9_-]/g, '')}`;
  const finite = values.filter((v): v is number => typeof v === 'number' && Number.isFinite(v));
  const top = max ?? Math.max(1, ...finite) * 1.15;
  const step = values.length > 1 ? width / (values.length - 1) : width;

  const segments: string[] = [];
  let current = '';
  values.forEach((value, index) => {
    if (typeof value !== 'number' || !Number.isFinite(value)) {
      if (current) segments.push(current);
      current = '';
      return;
    }
    const x = (index * step).toFixed(1);
    const y = (height - (Math.min(value, top) / top) * (height - 1) - 0.5).toFixed(1);
    current += `${current ? 'L' : 'M'}${x} ${y} `;
  });
  if (current) segments.push(current);
  const line = segments.join('');
  const single = segments.length === 1 ? segments[0].trim() : '';
  const area =
    single && finite.length > 1
      ? `${single} L${((values.length - 1) * step).toFixed(1)} ${height} L${(values.findIndex((v) => typeof v === 'number') * step).toFixed(1)} ${height} Z`
      : '';

  return (
    <svg
      className={className}
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio='none'
      aria-hidden='true'
      focusable='false'
      data-testid='sparkline'
    >
      <defs>
        <linearGradient id={gradientId} x1='0' y1='0' x2='0' y2='1'>
          <stop offset='0%' stopColor='currentColor' stopOpacity='0.28' />
          <stop offset='100%' stopColor='currentColor' stopOpacity='0' />
        </linearGradient>
      </defs>
      {area && <path d={area} fill={`url(#${gradientId})`} stroke='none' />}
      {line && <path d={line} fill='none' stroke='currentColor' strokeWidth='1.25' strokeLinejoin='round' />}
    </svg>
  );
};

export default Sparkline;
