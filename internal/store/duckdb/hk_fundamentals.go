package duckdb

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"time"

	"github.com/yinhm/alphalake/internal/source/futu"
)

// SyncHKFundamentals observes issued shares today, never backdates a live snapshot.
func SyncHKFundamentals(ctx context.Context, db *sql.DB, day string) (int, error) {
	today := func() string { return time.Now().UTC().Add(8 * time.Hour).Format(time.DateOnly) }
	if day != today() {
		return 0, errors.New("股本快照须使用香港今日日期")
	}
	root, err := FinancialArchiveRoot(ctx, db)
	if err != nil {
		return 0, err
	}
	stocks, err := futu.PriceUniverse(root)
	if err != nil {
		return 0, err
	}
	ids := map[string]int64{}
	rows, err := db.QueryContext(ctx, "SELECT symbol,instrument_id FROM classification.watchlist WHERE provider='futu' AND list_code IN ('southbound_100','portfolio_hk')")
	if err != nil {
		return 0, err
	}
	for rows.Next() {
		var code string
		var id int64
		if err = rows.Scan(&code, &id); err != nil {
			rows.Close()
			return 0, err
		}
		ids[code] = id
	}
	rows.Close()
	if err = rows.Err(); err != nil {
		return 0, err
	}
	for _, s := range stocks {
		if ids["HK."+s.Code] == 0 {
			return 0, fmt.Errorf("请先同步追踪范围 HK.%s", s.Code)
		}
	}
	pages, shares, err := futu.Fundamentals(ctx, root, stocks)
	if err != nil {
		return 0, err
	}
	if day != today() {
		return 0, errors.New("港股采集跨日，请重试")
	}
	run, err := StartIngestRun(ctx, db, "futu", "hk_fundamentals", nil)
	if err != nil {
		return 0, err
	}
	n := 0
	err = withDailyWriteTransaction(ctx, db, func(c *sql.Conn) error {
		if _, e := c.ExecContext(ctx, futuStageSQL); e != nil {
			return e
		}
		var backfill bool
		if e := c.QueryRowContext(ctx, `SELECT NOT EXISTS(SELECT 1 FROM meta.ingest_run WHERE source='futu' AND dataset='hk_fundamentals' AND status='completed')`).Scan(&backfill); e != nil {
			return e
		}
		if backfill {
			if e := stageFutuArchives(ctx, c, root, `SELECT s.instrument_id,substr(l.provider_code,4),r.statement_type,l.artifact_id,a.sha256,a.content_length,a.local_path,min(s.ingest_run_id)
FROM fundamental.report_context r JOIN fundamental.statement_snapshot s USING(source_record_id)
JOIN fundamental.source_record l USING(source_record_id) JOIN meta.artifact a USING(artifact_id)
JOIN classification.watchlist w ON w.instrument_id=s.instrument_id AND w.list_code='southbound_100'
WHERE a.source='futu' AND r.statement_type IN ('income','balance') GROUP BY ALL`, stageReportsSQL); e != nil {
				return e
			}
			if _, e := c.ExecContext(ctx, `DELETE FROM hk_reports h WHERE NOT EXISTS(SELECT 1 FROM fundamental.report_context r WHERE r.source_record_id=h.artifact_id*65536+h.report_index);
DELETE FROM fundamental.statement_snapshot WHERE source_record_id IN (SELECT artifact_id*65536+report_index FROM hk_reports);
DELETE FROM fundamental.report_context WHERE source_record_id IN (SELECT artifact_id*65536+report_index FROM hk_reports);`); e != nil {
				return e
			}
		}
		for _, p := range pages {
			a, e := saveHKPage(ctx, c, p, run)
			if e != nil {
				return e
			}
			if p.Kind == "snapshot" {
				for code, count := range shares {
					if count == 0 {
						continue
					}
					if _, e = c.ExecContext(ctx, `INSERT INTO market.share_capital(instrument_id,effective_date,total_shares,source_category,source,source_record_id,artifact_id,ingest_run_id)
VALUES(?,?,?,0,'futu',?,?,?) ON CONFLICT DO UPDATE SET total_shares=excluded.total_shares,artifact_id=excluded.artifact_id,ingest_run_id=excluded.ingest_run_id`, ids[code], day, count, code+"/issued_shares", a, run); e != nil {
						return e
					}
					n++
				}
				continue
			}
			raw, e := p.Read(root)
			if e != nil {
				return e
			}
			payload, e := futu.DecimalPayload(raw, p.Kind)
			if e != nil {
				return e
			}
			if _, e = c.ExecContext(ctx, stageReportsSQL, ids["HK."+p.Code], p.Kind, a, run, payload, day); e != nil {
				return e
			}
		}
		if _, e := c.ExecContext(ctx, futuReportsSQL); e != nil {
			return e
		}
		return finishIngestRun(ctx, c, run, IngestRunCompleted, &day, nil)
	})
	if err != nil {
		return 0, errors.Join(err, FinishIngestRun(context.WithoutCancel(ctx), db, run, IngestRunFailed, nil, err))
	}
	return n, nil
}
