import React from 'react';
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import TouchstoneCard, { TouchstoneChip } from './Touchstone';

const FLAGGED = {
  verdict: 'out_of_bounds',
  kinds: ['broken', 'range'],
  reasons: ['3 sections skipped', 'recall 0.41 below its usual 0.62–0.80'],
  metrics: {
    recall: { value: 0.41, low: 0.33, high: 0.5, held_out: { value: 0.38, low: 0.2, high: 0.55 } },
    repeat_rate: { value: 0.12, low: 0.05, high: 0.2 },
  },
  canaries_regressed: ['session-fixation'],
  config_hash: 'a1b2c3d4e5f6a7b8',
  labels: { commit: 'bc814c4aa', count: 150 },
};

describe('Touchstone', () => {
  it('shows a flagged run\'s verdict, reasons, metrics and missed canaries', () => {
    render(<TouchstoneCard touchstone={FLAGGED} />);
    const card = screen.getByRole('region', { name: 'Touchstone' });
    expect(card).toHaveTextContent('Out of bounds');
    expect(card).toHaveTextContent('Broken run');
    expect(card).toHaveTextContent('3 sections skipped');
    expect(card).toHaveTextContent('Recall of known-valid findings0.41 (0.33–0.50)held out 0.38 (0.20–0.55)');
    expect(card).toHaveTextContent('Known-valid findings it missed: session-fixation');
    expect(card).toHaveTextContent('config a1b2c3d4e5f6 · 150 labels at bc814c4');
    expect(card).not.toHaveTextContent('Precision');
  });

  it('shows nothing without a known verdict', () => {
    const { container } = render(<><TouchstoneCard touchstone={{ verdict: 'great' }} /><TouchstoneCard /></>);
    expect(container).toBeEmptyDOMElement();
  });

  it('marks only flagged runs in lists', () => {
    const { container, rerender } = render(<TouchstoneChip touchstone={{ verdict: 'ok', reasons: [] }} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<TouchstoneChip touchstone={FLAGGED} />);
    expect(screen.getByText('Touchstone: out of bounds')).toBeInTheDocument();
  });
});
