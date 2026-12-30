// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Button } from '@carbon/react';
import { Close } from '@carbon/icons-react';
import { FC, ReactNode, useEffect, useId, useRef } from 'react';
import { useTranslation } from 'react-i18next';

export interface SidePanelProps {
  open: boolean;
  title: string;
  subtitle?: string;
  onClose: () => void;
  /** Blocks closing, e.g. while an upload is running. */
  locked?: boolean;
  footer?: ReactNode;
  children: ReactNode;
  testId?: string;
}

/** Right-hand drawer used by the Videos page. */
const SidePanel: FC<SidePanelProps> = ({ open, title, subtitle, onClose, locked, footer, children, testId }) => {
  const { t } = useTranslation();
  const titleId = useId();
  const panelRef = useRef<HTMLElement>(null);

  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement as HTMLElement | null;
    panelRef.current?.focus();
    return () => previous?.focus?.();
  }, [open]);

  // Listen on the document so Escape still works after focus falls back to <body>
  // (e.g. when the focused button unmounts once an upload finishes).
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      // A Carbon modal opened on top handles its own Escape.
      if (document.querySelector('.cds--modal.is-visible')) return;
      if (!locked) onClose();
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [open, locked, onClose]);

  if (!open) return null;

  const requestClose = () => {
    if (!locked) onClose();
  };

  return (
    <div
      className='vlib-panel-overlay'
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) requestClose();
      }}
    >
      <aside
        ref={panelRef}
        className='vlib-panel'
        role='dialog'
        aria-modal='true'
        aria-labelledby={titleId}
        tabIndex={-1}
        data-testid={testId}
      >
        <div className='vlib-panel__head'>
          <div>
            <h3 id={titleId}>{title}</h3>
            {subtitle && <p>{subtitle}</p>}
          </div>
          <Button
            kind='ghost'
            size='sm'
            hasIconOnly
            renderIcon={Close}
            iconDescription={t('close')}
            tooltipPosition='left'
            disabled={locked}
            onClick={requestClose}
          />
        </div>
        <div className='vlib-panel__body'>{children}</div>
        {footer && <div className='vlib-panel__foot'>{footer}</div>}
      </aside>
    </div>
  );
};

export default SidePanel;
