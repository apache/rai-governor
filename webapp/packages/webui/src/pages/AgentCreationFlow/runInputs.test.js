import { describe, expect, it } from 'vitest';
import { prefillText } from './runInputs';

describe('prefillText', () => {
  it('starts a secret blank and everything else as it was', () => {
    expect(prefillText('[REDACTED:secret]')).toBe('');
    expect(prefillText('[REDACTED:github_token]')).toBe('');
    expect(prefillText(null)).toBe('');
    expect(prefillText(undefined)).toBe('');
    expect(prefillText('apache/airflow')).toBe('apache/airflow');
    expect(prefillText(5)).toBe('5');
    expect(prefillText('see [REDACTED:secret] here')).toBe('see [REDACTED:secret] here');
  });
});
