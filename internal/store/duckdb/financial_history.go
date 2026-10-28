package duckdb

import (
	"context"
	"database/sql"
)

// Earlier sample dates are not a restriction on unchanged official definitions.
// Extend only the first matching interval; later revisions and zero policies stay intact.
func insertFinancialHistory(ctx context.Context, tx *sql.Tx) (int64, error) {
	_, err := tx.ExecContext(ctx, `CREATE TEMP TABLE _financial_history_review AS
 SELECT p.* REPLACE(DATE '2015-01-01' AS valid_from,p.valid_from AS valid_to,
 'official-financial-history-v1;'||s.definition_reference AS notes)
 FROM fundamental.provider_field p JOIN fundamental.source_field s
 ON s.source=p.source AND s.provider_field=p.provider_field AND s.name=p.canonical_field
 AND s.unit=p.unit AND s.value_kind=p.value_kind AND s.period_basis=p.period_basis
 AND s.value_multiplier=p.value_multiplier AND s.definition_status='official'
 WHERE p.source='tdx' AND s.mapping_status='reviewed_mapping' AND p.valid_from>DATE '2015-01-01'
 AND NOT EXISTS (SELECT 1 FROM fundamental.provider_field earlier
 WHERE earlier.source=p.source AND earlier.provider_field=p.provider_field AND earlier.valid_from<p.valid_from)
 AND NOT EXISTS (SELECT 1 FROM fundamental.source_field alternate
 WHERE alternate.source=s.source AND alternate.name=s.name AND alternate.provider_field<>s.provider_field);
 INSERT INTO fundamental.provider_field SELECT * FROM _financial_history_review;`)
	if err != nil {
		return 0, err
	}
	var count int64
	if err = tx.QueryRowContext(ctx, `SELECT count(*) FROM _financial_history_review`).Scan(&count); err != nil {
		return 0, err
	}
	_, err = tx.ExecContext(ctx, `DROP TABLE _financial_history_review`)
	return count, err
}
