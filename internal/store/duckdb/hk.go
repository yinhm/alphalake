package duckdb

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"strings"
	"time"

	"github.com/yinhm/alphalake/internal/domain"
	"github.com/yinhm/alphalake/internal/source/futu"
)

type HKResult struct {
	Run                                          int64
	Replayed                                     bool
	Stocks, Daily, Excluded, Statements, Actions int
	Quota                                        futu.Quota
}

func SyncHKTracking(ctx context.Context, db *sql.DB, end string, log io.Writer) (HKResult, error) {
	root, err := FinancialArchiveRoot(ctx, db)
	if err != nil {
		return HKResult{}, err
	}
	stocks, err := futu.Universe(root)
	if err != nil {
		return HKResult{}, err
	}
	var last string
	err = db.QueryRowContext(ctx, `SELECT coalesce(max(checkpoint_after),'') FROM meta.ingest_run
 WHERE source='futu' AND dataset='daily_ohlcv' AND status='completed'`).Scan(&last)
	if err != nil {
		return HKResult{}, err
	}
	start := futu.Since
	if last != "" {
		parts := strings.Split(last, ":")
		if len(parts) != 3 || end < parts[0] {
			return HKResult{}, errors.New("拒绝回退港股追踪截止日")
		}
		start = parts[0]
		if end == parts[0] {
			start = parts[1]
		}
	}
	batch, err := futu.Acquire(ctx, root, start, end, log)
	if err != nil {
		return HKResult{}, err
	}
	return publishHK(ctx, db, root, stocks, batch, last)
}

func publishHK(ctx context.Context, db *sql.DB, root string, stocks []futu.Stock, b futu.Batch, last string) (HKResult, error) {
	out := HKResult{Quota: b.After}
	if len(stocks) == 0 || len(stocks) != len(b.Pages) {
		return out, errors.New("港股范围不一致")
	}
	raw, err := json.Marshal(b.Pages)
	if err != nil {
		return out, err
	}
	key := fmt.Sprintf("%s:%s:%x", b.End, b.Start, sha256.Sum256(raw))
	out.Replayed = last == key
	if last != "" && strings.HasPrefix(last, b.End+":") && !out.Replayed {
		return out, errors.New("同日归档变更，需复核后重建")
	}
	if !out.Replayed {
		out.Run, err = StartIngestRun(ctx, db, "futu", "daily_ohlcv", &last)
		if err != nil {
			return out, err
		}
	}
	err = withDailyWriteTransaction(ctx, db, func(c *sql.Conn) error {
		var current string
		if e := c.QueryRowContext(ctx, `SELECT coalesce(max(checkpoint_after),'')
 FROM meta.ingest_run WHERE source='futu' AND dataset='daily_ohlcv' AND status='completed'`).Scan(&current); e != nil {
			return e
		}
		if current != last {
			return errors.New("追踪基线已变化")
		}
		if out.Replayed {
			if e := c.QueryRowContext(ctx, `SELECT ingest_run_id FROM meta.ingest_run WHERE source='futu' AND dataset='daily_ohlcv' AND checkpoint_after=? AND status='completed'`, key).Scan(&out.Run); e != nil {
				return e
			}
		}
		if !out.Replayed {
			if _, e := c.ExecContext(ctx, futuStageSQL); e != nil {
				return e
			}
		}
		ids, err := trackSouthbound(ctx, c, root, stocks, out.Run, out.Replayed)
		if err != nil {
			return err
		}
		var bars []domain.DailyBar
		for _, s := range stocks {
			id := ids[s.Code]
			err := b.Replay(root, s, func(p futu.Page, data []byte) error {
				if out.Replayed {
					return nil
				}
				var artifact int64
				if e := c.QueryRowContext(ctx, `INSERT INTO meta.artifact(source,dataset,source_locator,fetched_at,sha256,content_length,media_type,local_path,parser_version,ingest_run_id)
 VALUES ('futu',?,?,?,?,?,'application/json',?,'futu-hk-v1',?)
 ON CONFLICT(source,dataset,source_locator,sha256) DO UPDATE SET sha256=excluded.sha256 RETURNING artifact_id`,
					p.Kind, "HK."+p.Code+"/"+p.Kind+"/"+p.RequestSHA256, p.Retrieved, p.SHA256, p.Size, p.File(), out.Run).Scan(&artifact); e != nil {
					return e
				}
				var payload string
				if p.Kind != "daily" {
					var e error
					payload, e = futu.DecimalPayload(data, p.Kind)
					if e != nil {
						return e
					}
				}
				switch p.Kind {
				case "daily":
					var page struct {
						Data struct {
							Bars []struct {
								Date                             int
								Open, High, Low, Close, Turnover *float64
								Volume                           *int64
							} `json:"kline_list"`
						}
					}
					if e := json.Unmarshal(data, &page); e != nil {
						return e
					}
					for _, r := range page.Data.Bars {
						day, e := time.Parse("20060102", fmt.Sprint(r.Date))
						if e != nil || day.Format(time.DateOnly) < b.Start || day.Format(time.DateOnly) > b.End {
							return fmt.Errorf("日线日期越界 %d", r.Date)
						}
						if r.Open == nil || r.High == nil || r.Low == nil || r.Close == nil || r.Volume == nil || r.Turnover == nil || *r.Volume < 0 || *r.Turnover < 0 || *r.Low <= 0 || min(*r.Open, *r.Close) < *r.Low || max(*r.Open, *r.Close) > *r.High {
							if _, e = c.ExecContext(ctx, `INSERT INTO meta.validation_result(ingest_run_id,source,dataset,rule_code,severity,subject_type,subject_key,passed,details)
 VALUES(?,'futu','daily_ohlcv','invalid_ohlcv','warning','bar',?,false,?)`, out.Run, fmt.Sprintf("HK.%s/%d", p.Code, r.Date), p.File()); e != nil {
								return e
							}
							continue
						}
						bars = append(bars, domain.DailyBar{InstrumentID: id, TradeDate: day, Open: *r.Open, High: *r.High, Low: *r.Low, Close: *r.Close, Volume: *r.Volume, Amount: *r.Turnover, Source: "futu"})
					}
				case "rehab":
					_, err := c.ExecContext(ctx, `INSERT INTO hk_actions
 SELECT ?,r.ex_div_date,r.action_types,r.desc_sc,r.per_cash_div,r.cum_forward_adj_factorA,r.cum_forward_adj_factorB,r.cum_backward_adj_factorA,r.cum_backward_adj_factorB,?,?
 FROM (SELECT unnest(from_json_strict(?,
 '[{"ex_div_date":"DATE","action_types":["VARCHAR"],"desc_sc":"VARCHAR","per_cash_div":"DECIMAL(30,12)","cum_forward_adj_factorA":"DOUBLE","cum_forward_adj_factorB":"DOUBLE","cum_backward_adj_factorA":"DOUBLE","cum_backward_adj_factorB":"DOUBLE"}]')) r) WHERE r.ex_div_date <= ?::DATE`, id, artifact, out.Run, payload, b.End)
					return err
				default:
					_, err := c.ExecContext(ctx, stageReportsSQL, id, p.Kind, artifact, out.Run, payload, b.End)
					return err
				}
				return nil
			})
			if err != nil {
				return fmt.Errorf("HK.%s: %w", s.Code, err)
			}
			if len(bars) >= 20000 {
				if e := mergeDailyBarsOnConn(ctx, c, bars, out.Run, "daily_ohlcv"); e != nil {
					return e
				}
				bars = bars[:0]
			}
		}
		if len(bars) > 0 {
			if e := mergeDailyBarsOnConn(ctx, c, bars, out.Run, "daily_ohlcv"); e != nil {
				return e
			}
		}
		if !out.Replayed {
			if _, e := c.ExecContext(ctx, futuPublishSQL); e != nil {
				return e
			}
			if e := applyFutuActionTerms(ctx, c, root); e != nil {
				return e
			}
			if e := applyDividends(ctx, c, root, "futu", 0, out.Run); e != nil {
				return e
			}
		}
		if e := c.QueryRowContext(ctx, `SELECT count(*),coalesce(sum(daily_rows),0),coalesce(sum(statements),0),coalesce(sum(actions),0),
 (SELECT count(*) FROM meta.validation_result WHERE ingest_run_id=? AND rule_code='invalid_ohlcv')
 FROM market.tracking_status WHERE list_code='southbound_100' AND provider='futu' AND daily_rows>0 AND income_through IS NOT NULL AND balance_through IS NOT NULL AND cashflow_through IS NOT NULL`, out.Run).Scan(&out.Stocks, &out.Daily, &out.Statements, &out.Actions, &out.Excluded); e != nil {
			return e
		}
		if out.Stocks != len(stocks) {
			return fmt.Errorf("港股日线及三表仅 %d/%d 齐备", out.Stocks, len(stocks))
		}
		if out.Replayed {
			return nil
		}
		return finishIngestRun(ctx, c, out.Run, IngestRunCompleted, &key, nil)
	})
	if err != nil && !out.Replayed {
		err = errors.Join(err, FinishIngestRun(context.WithoutCancel(ctx), db, out.Run, IngestRunFailed, nil, err))
	}
	return out, err
}

const stageReportsSQL = `INSERT INTO hk_reports
 SELECT ?,?,(epoch_ms(r.date_time)+INTERVAL 8 HOUR)::DATE,r.financial_type,r.fiscal_year,r.period_text,r.currency_code,
 r.accounting_standards,r.structure_name,r.auditor_report,r.item_list,?,idx,?
 FROM (SELECT unnest(reports) r,generate_subscripts(reports,1) idx FROM (
 SELECT from_json_strict(?,
 '[{"date_time":"BIGINT","financial_type":"INTEGER","fiscal_year":"INTEGER","period_text":"VARCHAR","currency_code":"VARCHAR","accounting_standards":"VARCHAR","structure_name":"VARCHAR","auditor_report":"VARCHAR","item_list":[{"field_id":"BIGINT","display_name":"VARCHAR","value_type":"VARCHAR","data":"DECIMAL(38,12)"}]}]') reports))
 WHERE r.fiscal_year>=2016 AND (epoch_ms(r.date_time)+INTERVAL 8 HOUR)::DATE<=?::DATE`

// CurrentReportSources exposes unabridged source items without maintaining a second numeric store.
func CurrentReportSources(ctx context.Context, db *sql.DB, symbol string, period time.Time) ([]map[string]any, error) {
	root, err := FinancialArchiveRoot(ctx, db)
	if err != nil {
		return nil, err
	}
	rows, err := db.QueryContext(ctx, `SELECT a.dataset,a.sha256,a.content_length,r.source_row,a.local_path
 FROM fundamental.report r JOIN meta.artifact a USING(artifact_id)
 WHERE r.source='futu' AND r.provider_code=? AND r.report_period=?
 ORDER BY r.fiscal_year,r.fiscal_period,r.statement_type`, symbol, period)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var out []map[string]any
	for rows.Next() {
		p := futu.Page{Code: strings.TrimPrefix(symbol, "HK.")}
		var idx int
		var path string
		if err = rows.Scan(&p.Kind, &p.SHA256, &p.Size, &idx, &path); err != nil {
			return nil, err
		}
		raw, e := p.Read(root)
		if e != nil {
			return nil, e
		}
		var page struct {
			Data struct {
				Reports []json.RawMessage `json:"report_list"`
			}
		}
		if e = json.Unmarshal(raw, &page); e != nil {
			return nil, e
		}
		if path != p.File() || idx < 1 || idx > len(page.Data.Reports) {
			return nil, errors.New("invalid report locator")
		}
		out = append(out, map[string]any{"symbol": symbol, "statement_type": p.Kind, "sha256": p.SHA256, "source_row": idx, "report": page.Data.Reports[idx-1]})
	}
	if err = rows.Err(); err != nil {
		return nil, err
	}
	if len(out) == 0 {
		return nil, sql.ErrNoRows
	}
	return out, nil
}
