// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { FC, ReactNode } from 'react';
import styled from 'styled-components';

const LabelRow = styled.div`
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin-block-end: 0.5rem;

  .cds--label {
    margin-block-end: 0;
  }
`;

interface LabeledFieldProps {
  label: string;
  info: ReactNode;
  children: ReactNode;
}

/**
 * Carbon inputs must not hold interactive content in their label, so the info
 * button sits beside a visible copy of the label. The wrapped field should pass
 * `hideLabel` so its own (visually hidden) label stays the accessible name.
 */
const LabeledField: FC<LabeledFieldProps> = ({ label, info, children }) => (
  <div>
    <LabelRow>
      <span className='cds--label' aria-hidden='true'>
        {label}
      </span>
      {info}
    </LabelRow>
    {children}
  </div>
);

export default LabeledField;
