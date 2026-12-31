export interface StockCompany {
  ticker: string; name: string; industry: string | null; financial: number;
  latest_report_period: string | null; stock_price: string | null; quote_date: string | null;
  total_shares: string | null; share_date: string | null; financial_status: string;
  source_identity_status: string;
}
export interface StockRelease {
  release_id: string; scope_count: number; information_as_of: string; built_at: string;
  statement_scope: string; report_rows: number;
}
export interface StockDirectory {
  release_id: string; total: number; scope_count: number; offset: number; limit: number; status_labels: Record<string, string>;
  results: (StockCompany & { quarter: Record<string, StockPoint> })[];
}
export interface StockDetail { release: StockRelease; company: StockCompany }
export interface StockPoint {
  period_end: string; value: string | null; status: string; warning: string | null;
  yoy: string | null; change: string | null; comparison_status: string | null;
}
export interface StockSeries {
  metric_id: string; field: string; name: string; unit: string; period_basis: string;
  term_id: string | null; source_fields: string[]; points: StockPoint[];
}
export interface StockFinancials {
  release_id: string; ticker: string; basis: string; view: string;
  periods: { start: string; end: string; label: string }[];
  series: StockSeries[]; cards: StockSeries[]; status_labels: Record<string, string>;
  reports: { report_period: string; available_at: string | null; announcement_source: string; source_observed_at: string | null; artifact_sha256: string; source_record_id: string }[];
  limitations: string[]; statement_scope: string;
}
