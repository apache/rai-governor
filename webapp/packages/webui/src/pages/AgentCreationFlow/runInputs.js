// A past run's text input as the form's starting value. A secret's record
// holds only a marker: start blank, so it is asked for again rather than the
// marker being sent as the password.
export const prefillText = (stored) => (
  stored == null || /^\[REDACTED:[^\]]*\]$/.test(stored) ? '' : String(stored)
);
