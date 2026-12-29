package duckdb

import (
	"path/filepath"
	"testing"
)

func TestFinancialHistoryUsesOfficialDefinitionsAndKeepsExistingReviews(t *testing.T) {
	ctx := t.Context()
	db, err := OpenInitialized(ctx, filepath.Join(t.TempDir(), "history.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	for _, field := range []string{"total_operating_revenue", "cost_of_revenue", "selling_expenses", "administrative_expenses", "finance_costs", "net_income_ytd", "net_income_parent_ytd"} {
		var count int
		err = db.QueryRowContext(ctx, `SELECT count(*) FROM fundamental.provider_field
 WHERE canonical_field=? AND valid_from=DATE '2015-01-01' AND valid_to=DATE '2025-01-01'
 AND unit='CNY' AND period_basis='ytd' AND notes LIKE 'official-financial-history-v1;%'`, field).Scan(&count)
		if err != nil || count != 1 {
			t.Fatalf("%s history: %d %v", field, count, err)
		}
	}
	var count int
	if err = db.QueryRowContext(ctx, `SELECT count(*) FROM fundamental.provider_field WHERE canonical_field='total_operating_revenue' AND valid_from=DATE '2015-01-01' AND value_multiplier=10000 AND zero_policy='reject'`).Scan(&count); err != nil || count != 1 {
		t.Fatal("historical multiplier/zero policy changed", count, err)
	}
	var before, after string
	query := `SELECT CAST(to_json(list(p ORDER BY provider_field,valid_from)) AS VARCHAR) FROM fundamental.provider_field p WHERE notes NOT LIKE 'official-financial-history-v1;%'`
	if err = db.QueryRowContext(ctx, query).Scan(&before); err != nil {
		t.Fatal(err)
	}
	if _, err = db.ExecContext(ctx, `DELETE FROM fundamental.provider_field WHERE notes LIKE 'official-financial-history-v1;%'`); err != nil {
		t.Fatal(err)
	}
	inserted, err := ExtendFinancialHistory(ctx, db)
	if err != nil || inserted < 7 {
		t.Fatal("historical review was not restored", inserted, err)
	}
	if err = db.QueryRowContext(ctx, query).Scan(&after); err != nil || before != after {
		t.Fatal("existing dated reviews changed", err)
	}
	if inserted, err = ExtendFinancialHistory(ctx, db); err != nil || inserted != 0 {
		t.Fatal("non-idempotent history review", inserted, err)
	}
	// A field with a conflicting unit cannot acquire an earlier official mapping.
	if _, err = db.ExecContext(ctx, `DELETE FROM fundamental.provider_field WHERE canonical_field='total_operating_revenue' AND notes LIKE 'official-financial-history-v1;%'; UPDATE fundamental.source_field SET value_multiplier=1 WHERE name='total_operating_revenue'`); err != nil {
		t.Fatal(err)
	}
	if _, err = ExtendFinancialHistory(ctx, db); err != nil {
		t.Fatal(err)
	}
	if err = db.QueryRowContext(ctx, `SELECT count(*) FROM fundamental.provider_field WHERE source='tdx' AND canonical_field='total_operating_revenue' AND valid_from<DATE '2025-01-01'`).Scan(&count); err != nil || count != 0 {
		t.Fatal("unverified historical unit accepted", count, err)
	}
}
