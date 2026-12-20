import type { ValuationResponse } from '../types/valuation';

/** Read the calculation's resolved values; never invent a display default. */
export function forecastValue(data: ValuationResponse, name: string): number | null {
  return data.dcf?.forecast_parameters?.[name]?.value ?? null;
}

export function growthStage(data: ValuationResponse, zh = false): string {
  const { high_growth_years: high, projection_years: years, annual_forecast } = data.inputs.valuation_assumptions;
  if (annual_forecast) return zh ? '逐年预测（不使用标量）' : 'Annual path (scalar unused)';
  if (years === 1) return zh ? '仅预测首年' : 'Year 1 only';
  if (high === 1) return zh ? '过渡起点' : 'Transition Anchor';
  const end = Math.min(high, years);
  if (end === 2) return zh ? '第 2 年' : 'Year 2';
  return zh ? `第 2–${end} 年` : `Years 2-${end}`;
}
