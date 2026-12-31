export function formatSignedFlow(val: number): string {
  if (!Number.isFinite(val)) return '0.00';
  if (Math.abs(val) < 0.005) return '0.00';
  return `${val > 0 ? '+' : ''}${val.toFixed(2)}`;
}

export function formatPct(val: number): string {
  if (!Number.isFinite(val)) return '0.00%';
  if (Math.abs(val) < 0.005) return '0.00%';
  return `${val > 0 ? '+' : ''}${val.toFixed(2)}%`;
}

export function getFlowColorClass(val: number): string {
  if (val > 0.005) return 'text-up';
  if (val < -0.005) return 'text-down';
  return 'text-neutral';
}
