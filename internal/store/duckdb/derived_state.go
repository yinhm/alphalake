package duckdb

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
)

type AdjustmentSignature struct {
	Input, Previous string
}

// AdjustmentSignatures returns entries only for instruments with synced history.
// Aggregate each input separately so simultaneous actions cannot multiply bars.
// Keep the content-v1 encoding independent of ingestion IDs and timestamps.
func AdjustmentSignatures(ctx context.Context, db *sql.DB, ids []int64, dataset, source, method string) (map[int64]AdjustmentSignature, error) {
	dataset, source, method = strings.TrimSpace(dataset), strings.TrimSpace(source), strings.TrimSpace(method)
	if db == nil || dataset == "" || source == "" || method == "" {
		return nil, errors.New("adjustment signatures require database, dataset, source and method")
	}
	for _, id := range ids {
		if id <= 0 {
			return nil, errors.New("instrument ID must be positive")
		}
	}
	out := make(map[int64]AdjustmentSignature, len(ids))
	if len(ids) == 0 {
		return out, nil
	}
	raw, _ := json.Marshal(ids)
	rows, err := db.QueryContext(ctx, `
 WITH selected AS (SELECT unnest(?::BIGINT[]) AS instrument_id),
 daily AS (
  SELECT instrument_id, count(*) AS daily_count,
       md5(string_agg(
           CAST(trade_date AS VARCHAR) || '|' ||
           COALESCE(CAST(open AS VARCHAR), '<null>') || '|' ||
           COALESCE(CAST(high AS VARCHAR), '<null>') || '|' ||
           COALESCE(CAST(low AS VARCHAR), '<null>') || '|' ||
           COALESCE(CAST(close AS VARCHAR), '<null>') || '|' ||
           COALESCE(CAST(volume AS VARCHAR), '<null>') || '|' ||
           COALESCE(CAST(amount AS VARCHAR), '<null>') || '|' ||
           COALESCE(CAST(up_count AS VARCHAR), '<null>') || '|' ||
           COALESCE(CAST(down_count AS VARCHAR), '<null>'),
           ';' ORDER BY trade_date
       )) AS daily_hash
  FROM market.ohlcv_daily
  WHERE history_synced AND instrument_id IN (FROM selected) AND source=?
  GROUP BY instrument_id
 ), actions AS (
  SELECT instrument_id,count(*) AS action_count,
       md5(string_agg(
           COALESCE(
               source_record_id,
               CAST(action_date AS VARCHAR) || '|' ||
               COALESCE(CAST(source_category AS VARCHAR), '<null>') || '|' ||
               action_type || '|' ||
               COALESCE(CAST(raw_c1 AS VARCHAR), '<null>') || '|' ||
               COALESCE(CAST(raw_c2 AS VARCHAR), '<null>') || '|' ||
               COALESCE(CAST(raw_c3 AS VARCHAR), '<null>') || '|' ||
               COALESCE(CAST(raw_c4 AS VARCHAR), '<null>')
           ),
           ';' ORDER BY action_date, source_category, source_record_id
       )) AS action_hash
  FROM market.corporate_action
  WHERE instrument_id IN (FROM selected) AND source=?
  GROUP BY instrument_id
 )
 SELECT d.instrument_id,daily_count,daily_hash,coalesce(action_count,0),coalesce(action_hash,'-'),coalesce(s.input_signature,'')
 FROM daily d LEFT JOIN actions USING(instrument_id)
 LEFT JOIN meta.derived_state s ON s.instrument_id=d.instrument_id AND s.dataset=? AND s.source=? AND s.method=?
 `, string(raw), source, source, dataset, source, method)
	if err != nil {
		return nil, fmt.Errorf("query adjustment signatures: %w", err)
	}
	defer rows.Close()
	for rows.Next() {
		var id, dailyCount, actionCount int64
		var dailyHash, actionHash, previous string
		if err := rows.Scan(&id, &dailyCount, &dailyHash, &actionCount, &actionHash, &previous); err != nil {
			return nil, err
		}
		out[id] = AdjustmentSignature{
			Input:    fmt.Sprintf("content-v1:daily:%d:%s:actions:%d:%s", dailyCount, dailyHash, actionCount, actionHash),
			Previous: previous,
		}
	}
	return out, rows.Err()
}
