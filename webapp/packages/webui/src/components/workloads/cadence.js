// How a schedule's cadence reads. Monday is 0, as the API counts.
export const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

export function cadenceText(c) {
  const at = `${c.time} UTC`;
  return c.every === 'week' ? `Every ${WEEKDAYS[c.weekday]} at ${at}` : `Every day at ${at}`;
}
