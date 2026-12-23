// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { useEffect, useState, type FC } from 'react';
import { useTranslation } from 'react-i18next';
import styled from 'styled-components';
import { Asleep, Light } from '@carbon/icons-react';
import { applyTheme, getStoredTheme, persistTheme, type Theme } from '../../utils/theme';

const ToggleButton = styled.button`
  display: inline-grid;
  place-items: center;
  width: 2.25rem;
  height: 2.25rem;
  padding: 0;
  border: 1px solid var(--oep-input);
  border-radius: var(--oep-radius-sm);
  background: var(--oep-background);
  color: var(--oep-foreground);
  cursor: pointer;

  &:hover {
    background: var(--oep-accent);
  }

  svg {
    fill: currentColor;
  }
`;

export const ThemeToggle: FC = () => {
  const { t } = useTranslation();
  const [theme, setTheme] = useState<Theme>(getStoredTheme);

  useEffect(() => {
    applyTheme(theme);
  }, [theme]);

  const next: Theme = theme === 'dark' ? 'light' : 'dark';
  const label = next === 'dark' ? t('switchToDarkTheme') : t('switchToLightTheme');

  return (
    <ToggleButton
      type='button'
      aria-label={label}
      title={label}
      data-testid='theme-toggle'
      onClick={() => {
        persistTheme(next);
        setTheme(next);
      }}
    >
      {theme === 'dark' ? <Light size={16} /> : <Asleep size={16} />}
    </ToggleButton>
  );
};

export default ThemeToggle;
