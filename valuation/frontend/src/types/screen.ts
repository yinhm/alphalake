export interface ScreenDataset {
  progress?: {
    latest: string; yield_date: string; maintenance?: string; guidance?: string;
    macro?: string; macro_page?: string; native: Record<string, number>;
    roles: Record<string, number>; research_periods: Record<string, number>;
  };
  id: string; title: string; source_report_id: string; report_url: string; csv_url: string | null;
  research_date: string | null; financial_period: string | null; information_as_of: string | null;
  research_frozen_at: string | null; company_evidence_acquired_at: string | null;
  share_dates: Record<string, number>; quote_dates: Record<string, number>;
  condition_type: string; sqlite_sha256: string | null; reference_snapshot_id: string | null;
  runtime_stages: Record<string, string>; build_version: string; built_at: string;
  limitations: string[]; content_hash: string;
}

export interface ScreenRow {
  research?: {
    files: Record<string, string>; scenarios: Record<string, number>;
    date: string; published_at: string; summary: string; counterevidence?: string | null; reasons: string[]; limitations: string[];
    history: {id: string; date: string; period: string}[]; previous_id: string | null;
    stages: Record<string, string>; reference_id: string | null; current_period: string;
    source_price: number | null; archived_value: number | null; native_value: number | null;
    notice: string | null;
  };
  ticker: string; name: string; reference_industry: string | null; admission: string;
  financial_admission: string | null; missing_fields: string[]; reason: string;
  report_id: string; url: string; mode: string | null;
  condition_value_cny_per_share: number | null; close_cny: number | null; close_date: string | null;
  descriptive_difference_pct: number | null; price_comparison_status: string; price_comparison_reason: string;
  financial_period: string | null; share_date: string | null; information_as_of: string | null; research_frozen_at: string | null;
  run_id: string | null; assumptions: Record<string, number | null>; assumption_missing_reasons: Record<string, string>;
  review_flags: string[]; comparison_display_status: string; comparison_display_reason: string;
  model_source: { path: string | null; sha256: string | null };
}

export interface ScreenCatalog {
  contract: 'alphalake-valuation-results-v1'; current: string | null;
  datasets: (ScreenDataset & { universe_count: number })[];
}

export interface ScreenResults {
  contract: 'alphalake-valuation-results-v1'; dataset: ScreenDataset;
  universe_count: number; filtered_count: number; admission_counts: Record<string, number>;
  labels: Record<'admission' | 'flag' | 'comparison', Record<string, string>>;
  facets: Record<'admission' | 'industry' | 'flag' | 'comparison', Record<string, number>>;
  range_unknown_counts: Record<string, number>; offset: number; limit: number; rows: ScreenRow[];
  issues: { code: string; message: string }[];
}
