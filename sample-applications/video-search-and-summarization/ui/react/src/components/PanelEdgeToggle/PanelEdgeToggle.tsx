// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { ChevronLeft, ChevronRight } from '@carbon/icons-react';
import { FC } from 'react';
import './PanelEdgeToggle.scss';

export interface PanelEdgeToggleProps {
  /** Which side of the layout the panel sits on; the handle straddles its inner border. */
  side: 'start' | 'end';
  expanded: boolean;
  onToggle: () => void;
  label: string;
  /** Human-readable shortcut shown in the tooltip, e.g. "Ctrl+B". */
  shortcut: string;
  /** ARIA form of the shortcut, e.g. "Control+B". */
  ariaShortcut: string;
  controls: string;
  testId: string;
}

/**
 * Collapse control that lives on a side panel's inner border: a round chevron
 * handle (keyboard reachable) plus the whole border as a mouse hit target.
 * The parent panel must be `position: relative`.
 */
const PanelEdgeToggle: FC<PanelEdgeToggleProps> = ({
  side,
  expanded,
  onToggle,
  label,
  shortcut,
  ariaShortcut,
  controls,
  testId,
}) => {
  // The chevron points the way the panel will move.
  const pointsLeft = side === 'start' ? expanded : !expanded;
  const Chevron = pointsLeft ? ChevronLeft : ChevronRight;
  const tip = `${label} (${shortcut})`;
  const state = expanded ? '' : ' is-collapsed';

  return (
    <>
      <div
        className={`vss-edge vss-edge--${side}${state}`}
        aria-hidden='true'
        data-peek-ignore=''
        title={tip}
        onClick={onToggle}
        data-testid={`${testId}-edge`}
      />
      <button
        type='button'
        className={`vss-edge-handle vss-edge-handle--${side}${state}`}
        aria-label={label}
        aria-expanded={expanded}
        aria-controls={controls}
        aria-keyshortcuts={ariaShortcut}
        data-peek-ignore=''
        title={tip}
        onClick={onToggle}
        data-testid={testId}
      >
        <Chevron size={16} aria-hidden='true' />
      </button>
    </>
  );
};

export default PanelEdgeToggle;
