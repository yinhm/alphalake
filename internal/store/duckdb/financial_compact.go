package duckdb

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

// CompactFinancialCopy copies the complete catalogue, data and sequences into a
// new file, reclaiming blocks retired by a verified unpublished rebuild.
func CompactFinancialCopy(ctx context.Context, source, target string) error {
	for _, path := range []string{target, target + ".wal"} {
		if _, err := os.Lstat(path); !os.IsNotExist(err) {
			return fmt.Errorf("compact target must not exist: %s", path)
		}
	}
	db, err := OpenReadOnly(ctx, source)
	if err != nil {
		return err
	}
	defer db.Close()
	db.SetMaxOpenConns(1)
	path, err := filepath.Abs(target)
	if err != nil {
		return err
	}
	// Bound per-column pinned buffers when copying hundreds of financial columns.
	if _, err = db.ExecContext(ctx, `ATTACH `+duckdbStringLiteral(path)+` AS compacted (BLOCK_SIZE 131072, ROW_GROUP_SIZE 16384); COPY FROM DATABASE alphalake TO compacted (SCHEMA)`); err != nil {
		return err
	}
	rows, err := db.QueryContext(ctx, `SELECT schema_name,table_name FROM duckdb_tables() WHERE database_name='alphalake' AND NOT internal ORDER BY schema_name,table_name`)
	if err != nil {
		return err
	}
	var pending []string
	dependencies := map[string][]string{}
	for rows.Next() {
		var schema, table string
		if err = rows.Scan(&schema, &table); err != nil {
			rows.Close()
			return err
		}
		pending = append(pending, schema+"."+table)
	}
	err = rows.Err()
	rows.Close()
	if err != nil {
		return err
	}
	rows, err = db.QueryContext(ctx, `SELECT schema_name,table_name,referenced_table FROM duckdb_constraints() WHERE database_name='alphalake' AND constraint_type='FOREIGN KEY'`)
	if err != nil {
		return err
	}
	for rows.Next() {
		var schema, table, parent string
		if err = rows.Scan(&schema, &table, &parent); err != nil {
			rows.Close()
			return err
		}
		if !strings.Contains(parent, ".") {
			parent = schema + "." + parent
		}
		key := schema + "." + table
		if key != parent {
			dependencies[key] = append(dependencies[key], parent)
		}
	}
	err = rows.Err()
	rows.Close()
	if err != nil {
		return err
	}
	copied := map[string]bool{}
	// Copy parent tables first; DuckDB's bulk database copy can visit children first.
	for len(pending) > 0 {
		remaining := []string{}
		for _, name := range pending {
			ready := true
			for _, parent := range dependencies[name] {
				if !copied[parent] {
					ready = false
				}
			}
			if !ready {
				remaining = append(remaining, name)
				continue
			}
			parts := strings.SplitN(name, ".", 2)
			quoted := `"` + strings.ReplaceAll(parts[0], `"`, `""`) + `"."` + strings.ReplaceAll(parts[1], `"`, `""`) + `"`
			query := `INSERT INTO compacted.` + quoted + ` SELECT * FROM alphalake.` + quoted
			if name == "market.ohlcv_daily" {
				query += " ORDER BY instrument_id,trade_date"
			}
			if _, err = db.ExecContext(ctx, query); err != nil {
				return fmt.Errorf("copy %s: %w", name, err)
			}
			var equal bool
			if err = db.QueryRowContext(ctx, `SELECT (SELECT row(count(*),bit_xor(hash(t))) FROM alphalake.`+quoted+` t) IS NOT DISTINCT FROM (SELECT row(count(*),bit_xor(hash(t))) FROM compacted.`+quoted+` t)`).Scan(&equal); err != nil {
				return err
			}
			if !equal {
				return fmt.Errorf("copy content mismatch: %s", name)
			}
			copied[name] = true
		}
		if len(remaining) == len(pending) {
			return fmt.Errorf("unresolved table dependencies: %v", remaining)
		}
		pending = remaining
	}
	var sequenceDifferences int
	if err = db.QueryRowContext(ctx, `WITH original AS (SELECT schema_name,sequence_name,coalesce(last_value,start_value-1)+1 AS next_value FROM duckdb_sequences() WHERE database_name='alphalake'),
 copied AS (SELECT schema_name,sequence_name,coalesce(last_value,start_value-1)+1 AS next_value FROM duckdb_sequences() WHERE database_name='compacted')
 SELECT count(*) FROM ((SELECT * FROM original EXCEPT SELECT * FROM copied) UNION ALL (SELECT * FROM copied EXCEPT SELECT * FROM original))`).Scan(&sequenceDifferences); err != nil {
		return err
	}
	if sequenceDifferences != 0 {
		return fmt.Errorf("compaction changed %d sequence positions", sequenceDifferences)
	}
	return db.Close()
}
