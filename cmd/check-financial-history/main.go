// check-financial-history verifies that a historical backfill only adds standard values.
package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"

	store "github.com/yinhm/alphalake/internal/store/duckdb"
)

type periodResult struct {
	Period   string `json:"period"`
	Rows     int64  `json:"rows"`
	Retained int64  `json:"retained_cells"`
	Added    int64  `json:"added_cells"`
}

func compare(ctx context.Context, db *sql.DB) ([]periodResult, error) {
	fields, err := store.LoadSnapshotFields(ctx, db)
	if err != nil {
		return nil, err
	}
	var changedCatalog bool
	if err = db.QueryRowContext(ctx, `SELECT EXISTS(
 (SELECT * FROM previous.fundamental.field EXCEPT SELECT * FROM fundamental.field)
 UNION ALL (SELECT * FROM fundamental.field EXCEPT SELECT * FROM previous.fundamental.field))`).Scan(&changedCatalog); err != nil {
		return nil, err
	}
	if changedCatalog || len(fields) == 0 {
		return nil, fmt.Errorf("standard field definitions changed or are empty")
	}
	rows, err := db.QueryContext(ctx, `SELECT report_period FROM previous.fundamental.statement_snapshot UNION SELECT report_period FROM fundamental.statement_snapshot ORDER BY 1`)
	if err != nil {
		return nil, err
	}
	var periods []time.Time
	for rows.Next() {
		var p time.Time
		if err = rows.Scan(&p); err != nil {
			rows.Close()
			return nil, err
		}
		periods = append(periods, p)
	}
	err = rows.Err()
	rows.Close()
	if err != nil {
		return nil, err
	}
	names := make([]string, len(fields))
	for i, field := range fields {
		names[i] = `"` + field.Name + `"`
	}
	values := `[` + strings.Join(names, ",") + `] AS values`
	// Compare one numeric vector per report instead of hundreds of aggregate states.
	query := `WITH old AS (SELECT source_record_id,instrument_id,report_period,` + values + ` FROM previous.fundamental.statement_snapshot WHERE report_period=?),
 new AS (SELECT source_record_id,instrument_id,report_period,` + values + ` FROM fundamental.statement_snapshot WHERE report_period=?)
 SELECT count(*),count(*) FILTER(WHERE old.source_record_id IS NOT NULL AND old.values IS DISTINCT FROM
 list_transform(list_zip(old.values,new.values),x->CASE WHEN x[1] IS NULL THEN NULL ELSE x[2] END)),
 coalesce(sum(coalesce(list_count(old.values),0)),0),
 coalesce(sum(coalesce(list_count(new.values),0)-coalesce(list_count(old.values),0)),0),
 count(*) FILTER(WHERE old.source_record_id IS NOT NULL AND (new.source_record_id IS NULL OR old.instrument_id IS DISTINCT FROM new.instrument_id OR old.report_period IS DISTINCT FROM new.report_period))
 FROM old FULL JOIN new USING(source_record_id)`
	var result []periodResult
	for _, period := range periods {
		p := periodResult{Period: period.Format("2006-01-02")}
		var differences, identities int64
		if err = db.QueryRowContext(ctx, query, period, period).Scan(&p.Rows, &differences, &p.Retained, &p.Added, &identities); err != nil {
			return nil, err
		}
		if differences != 0 || identities != 0 {
			return nil, fmt.Errorf("%s changed %d retained cells / %d source identities", p.Period, differences, identities)
		}
		result = append(result, p)
		fmt.Fprintf(os.Stderr, "%s: retained=%d added=%d\n", p.Period, p.Retained, p.Added)
	}
	return result, nil
}

func run(ctx context.Context, previous, candidate string) error {
	db, err := store.OpenReadOnly(ctx, candidate)
	if err != nil {
		return err
	}
	defer db.Close()
	db.SetMaxOpenConns(1)
	path, err := filepath.Abs(previous)
	if err != nil {
		return err
	}
	if _, err = db.ExecContext(ctx, `ATTACH '`+strings.ReplaceAll(path, "'", "''")+`' AS previous (READ_ONLY)`); err != nil {
		return err
	}
	result, err := compare(ctx, db)
	if err != nil {
		return err
	}
	rows, err := db.QueryContext(ctx, `SELECT CAST(to_json(s) AS VARCHAR) FROM pragma_database_size() s WHERE database_name IN ('alphalake','previous')`)
	if err != nil {
		return err
	}
	defer rows.Close()
	for rows.Next() {
		var size string
		if err = rows.Scan(&size); err != nil {
			return err
		}
		fmt.Fprintln(os.Stderr, size)
	}
	if err = rows.Err(); err != nil {
		return err
	}
	return json.NewEncoder(os.Stdout).Encode(result)
}

func main() {
	if len(os.Args) != 3 {
		fmt.Fprintln(os.Stderr, "usage: check-financial-history PREVIOUS_DB CANDIDATE_DB")
		os.Exit(2)
	}
	if err := run(context.Background(), os.Args[1], os.Args[2]); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
