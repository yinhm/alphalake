package duckdb

import (
	"bytes"
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"time"

	"github.com/yinhm/alphalake/internal/source/futu"
)

type DividendResult struct {
	Run                                                                  int64
	Stocks, Pages, CashActions, Matched, Records, PayDates, SplitWindows int
}

func SyncDividends(ctx context.Context, db *sql.DB, list string, log io.Writer) (out DividendResult, err error) {
	root, err := FinancialArchiveRoot(ctx, db)
	if err != nil {
		return out, err
	}
	ids := map[string]int64{}
	switch list {
	case "southbound_100":
		stocks, e := futu.Universe(root)
		if e != nil {
			return out, e
		}
		hk, e := trackSouthbound(ctx, db, root, stocks, 0, true)
		if e != nil {
			return out, e
		}
		for code, id := range hk {
			ids["HK."+code] = id
		}
	case "coverage_500":
		members, e := coverageWatchlist(ctx, db, true)
		if e != nil {
			return out, e
		}
		for _, m := range members {
			ids[strings.ToUpper(m.symbol[:2])+"."+m.symbol[2:]] = m.id
		}
	default:
		return out, errors.New("expected coverage_500 or southbound_100")
	}
	var symbols []string
	for s := range ids {
		symbols = append(symbols, s)
	}
	sort.Strings(symbols)
	out.Stocks = len(symbols)
	out.Run, err = StartIngestRun(ctx, db, "futu", "dividends", nil)
	if err != nil {
		return out, err
	}
	defer func() {
		if err != nil {
			err = errors.Join(err, FinishIngestRun(context.WithoutCancel(ctx), db, out.Run, IngestRunFailed, nil, err))
		}
	}()
	pages, err := futu.AcquireDividends(ctx, root, symbols, log)
	if err != nil {
		return out, err
	}
	tx, err := db.BeginTx(ctx, nil)
	if err != nil {
		return out, err
	}
	defer tx.Rollback()
	for _, s := range symbols {
		if len(pages[s]) > 1 {
			out.SplitWindows++
		}
		out.Pages += len(pages[s])
		if err = saveDividendPages(ctx, tx, ids[s], s, pages[s], out.Run); err != nil {
			return out, err
		}
	}
	provider := "tdx"
	if list == "southbound_100" {
		provider = "futu"
	}
	if err = applyDividends(ctx, tx, root, provider, 0, out.Run); err != nil {
		return out, err
	}
	err = tx.QueryRowContext(ctx, `SELECT count(*),count(c.dividend_artifact_id),count(c.record_date),count(c.payable_date)
 FROM market.corporate_action c JOIN classification.watchlist w ON c.instrument_id=w.instrument_id AND c.source=w.provider
 WHERE w.list_code=? AND w.provider=? AND (cash_dividend_per_10>0 OR special_dividend_per_10>0)`, list, provider).Scan(&out.CashActions, &out.Matched, &out.Records, &out.PayDates)
	if err != nil {
		return out, err
	}
	if err = finishIngestRun(ctx, tx, out.Run, IngestRunCompleted, &list, nil); err != nil {
		return out, err
	}
	return out, tx.Commit()
}

func saveDividendPages(ctx context.Context, tx snapshotDB, id int64, symbol string, pages []futu.DividendPage, run int64) error {
	var artifacts []int64
	for _, p := range pages {
		var artifact int64
		err := tx.QueryRowContext(ctx, `INSERT INTO meta.artifact(source,dataset,source_locator,fetched_at,sha256,content_length,media_type,local_path,parser_version,ingest_run_id)
 VALUES ('futu','dividends',?,?,?,?,'application/json',?,'dividends-v1',?)
 ON CONFLICT(source,dataset,source_locator,sha256) DO UPDATE SET sha256=excluded.sha256 RETURNING artifact_id`,
			p.Route, p.Retrieved, p.SHA256, p.Size, p.File(), run).Scan(&artifact)
		if err != nil {
			return err
		}
		artifacts = append(artifacts, artifact)
	}
	if len(artifacts) == 0 {
		return errors.New("missing dividend pages")
	}
	data, _ := json.Marshal(artifacts)
	_, err := tx.ExecContext(ctx, `INSERT INTO meta.checkpoint(source,dataset,checkpoint_key,checkpoint_value)
 VALUES('futu','dividends',?,?) ON CONFLICT(source,dataset,checkpoint_key)
 DO UPDATE SET checkpoint_value=excluded.checkpoint_value,updated_at=now()`, fmt.Sprintf("%d/%s", id, symbol), string(data))
	return err
}

// A price refresh replaces event IDs. Rematch only the bound instrument's active
// source pages inside the same transaction, never an older superseded version.
func applyDividends(ctx context.Context, tx snapshotDB, root, provider string, id, run int64) error {
	rows, err := tx.QueryContext(ctx, `WITH active AS (
 SELECT d.instrument_id,CASE WHEN d.provider='tdx' THEN upper(left(d.identifier_value,2))||'.'||substr(d.identifier_value,3) ELSE d.identifier_value END AS symbol
 FROM core.instrument_identifier d WHERE d.provider=? AND (d.instrument_id=? OR ?=0)
 AND d.is_primary AND d.valid_to IS NULL AND d.identifier_type='symbol'
 AND (?<>0 OR EXISTS(SELECT 1 FROM classification.watchlist w WHERE w.instrument_id=d.instrument_id AND w.provider=d.provider AND w.list_code=if(d.provider='tdx','coverage_500','southbound_100')))
 ), links AS (
 SELECT instrument_id,symbol,unnest(c.checkpoint_value::BIGINT[]) AS aid FROM active
 JOIN meta.checkpoint c ON c.checkpoint_key=instrument_id||'/'||symbol AND c.source='futu' AND c.dataset='dividends')
 SELECT instrument_id,symbol,a.artifact_id,a.source_locator,a.sha256,a.content_length,a.local_path,a.fetched_at
 FROM links LEFT JOIN meta.artifact a ON aid=a.artifact_id AND a.source='futu' AND a.dataset='dividends'`, provider, id, id, id)
	if err != nil {
		return err
	}
	defer rows.Close()
	type archived struct {
		key  int64
		page futu.Page
	}
	bound := map[int64]map[string]archived{}
	symbols := map[int64]string{}
	for rows.Next() {
		var a archived
		var instrument int64
		var route, path string
		p := &a.page
		if err = rows.Scan(&instrument, &p.Code, &a.key, &route, &p.SHA256, &p.Size, &path, &p.Retrieved); err != nil {
			return err
		}
		p.Kind = "dividends"
		p.RequestSHA256 = fmt.Sprintf("%x", sha256.Sum256([]byte(route)))
		if len(p.SHA256) != 64 || path != p.File() {
			return errors.New("invalid dividend archive path")
		}
		if bound[instrument] == nil {
			bound[instrument] = map[string]archived{}
		}
		if _, exists := bound[instrument][route]; exists || symbols[instrument] != "" && symbols[instrument] != p.Code {
			return errors.New("ambiguous dividend archive binding")
		}
		bound[instrument][route] = a
		symbols[instrument] = p.Code
	}
	if err = rows.Err(); err != nil || len(bound) == 0 {
		return err
	}
	if root == "" {
		root, err = archiveRoot(ctx, tx)
		if err != nil {
			return err
		}
	}
	var inputs []dividendInput
	var ids []int64
	for instrument, byRoute := range bound {
		ids = append(ids, instrument)
		symbol := symbols[instrument]
		pages, e := futu.DividendHistory(symbol, func(route string) (futu.Page, []byte, error) {
			p := byRoute[route].page
			raw, e := p.Read(root)
			return p, raw, e
		})
		if e != nil {
			return e
		}
		if len(pages) != len(byRoute) {
			return fmt.Errorf("unexpected dividend pages for %s", symbol)
		}
		for _, page := range pages {
			a := byRoute[page.Route]
			for i, v := range page.Items {
				if v.Process == "" {
					continue
				}
				inputs = append(inputs, dividendInput{instrument, a.key, i + 1, v})
			}
		}
	}
	if err = matchDividends(ctx, tx, provider, run, ids, inputs); err != nil {
		return err
	}
	if provider == "futu" {
		return applyIssuerRecords(ctx, tx, root, run)
	}
	return nil
}

type dividendInput struct {
	ID, Artifact int64
	Position     int
	futu.Dividend
}

// Match once per cash event. Failed matches must also clear superseded evidence.
func matchDividends(ctx context.Context, tx snapshotDB, provider string, run int64, ids []int64, inputs []dividendInput) error {
	if inputs == nil {
		inputs = []dividendInput{}
	}
	raw, err := json.Marshal(inputs)
	if err != nil {
		return err
	}
	scope, _ := json.Marshal(ids)
	_, err = tx.ExecContext(ctx, `UPDATE market.corporate_action c SET
 dividend_match=m.reason,distribution_currency=CASE WHEN c.source='tdx' THEN m.ccy ELSE c.distribution_currency END,
 dividend_artifact_id=m.artifact,dividend_index=m.pos,dividend_status=m.process,dividend_fiscal_year=m.fy,
 announcement_date=m.pub,reported_record_date=m.rec,record_date=CASE WHEN c.source='tdx' THEN m.rec END,
 payable_date=m.paid,record_evidence_id=NULL,transfer_deadline=NULL
 FROM (
 WITH input AS (
 SELECT unnest(from_json_strict(?, '[{"ID":"BIGINT","Artifact":"BIGINT","Position":"INTEGER","ex_date":"VARCHAR","record_date":"VARCHAR","dividend_payable_date":"VARCHAR","pub_date":"VARCHAR","fiscal_year":"VARCHAR","currency":"VARCHAR","statement":"VARCHAR","process":"VARCHAR","dividend_per_share":"DECIMAL(30,12)"}]'),recursive:=true)
 ), terms AS (
 SELECT ID,Artifact,Position as pos,nullif(ex_date,'')::DATE AS ex,nullif(record_date,'')::DATE AS rec,
 nullif(dividend_payable_date,'')::DATE AS paid,nullif(pub_date,'')::DATE AS pub, fiscal_year AS fy,process,
 currency,dividend_per_share AS total,len(regexp_extract_all(statement,'Dividend:')) AS terms_count,
 try_cast(regexp_extract(statement,'(?:^|,)(?:Cash|Special) Dividend: ([0-9]+[.][0-9]{2}) CNY Per 10 Shares \(Before Tax\)(?:,|$)',1) as DECIMAL(30,10)) AS per_ten,
 coalesce(try_cast(regexp_extract(statement,'(?:^|,)Cash Dividend: ([0-9]+[.][0-9]+) HKD Per Share',1) as DECIMAL(30,12)),0) AS ordinary,
 coalesce(try_cast(regexp_extract(statement,'(?:^|,)Special Dividend: ([0-9]+[.][0-9]+) HKD Per Share',1) as DECIMAL(30,12)),0) AS special,
 count(*) over(partition by ID,ex_date) AS choices
 FROM input WHERE contains(statement,'Dividend:') OR dividend_per_share>0 QUALIFY row_number() over(partition by ID,ex_date order by Artifact,Position)=1
 ), actions AS (
 SELECT *,count(*) over(partition by instrument_id,action_date) AS events FROM market.corporate_action
 WHERE source=? AND instrument_id IN (SELECT unnest(?::BIGINT[])) AND (cash_dividend_per_10>0 OR special_dividend_per_10>0)
 ), checked AS (
 SELECT a.corporate_action_id, t.*, CASE WHEN a.source='tdx' THEN 'CNY' ELSE currency END AS ccy,
 CASE WHEN choices>1 OR events>1 THEN 'ambiguous'
 WHEN t.ID IS NULL THEN 'no_disclosure'
 WHEN process<>'Implementation' THEN 'not_implemented'
 WHEN pub>ex OR paid<ex OR paid<rec OR NOT regexp_full_match(fy,'[0-9]{4}') OR try_cast(fy AS INTEGER)>year(ex)
   OR (a.source='tdx' AND rec>=ex) OR (a.source='futu' AND rec<ex) THEN 'date_conflict'
 WHEN a.source='tdx' AND a.action_type='distribution' AND a.source_category=1 AND total=0 AND currency='' AND per_ten>0 AND terms_count=1
 THEN CASE WHEN per_ten::FLOAT=a.cash_dividend_per_10::FLOAT THEN 'source_precision'
           WHEN round(a.cash_dividend_per_10,2)=per_ten THEN 'rounded_statement' ELSE 'terms_conflict' END
 WHEN a.source='futu' AND currency IS DISTINCT FROM a.distribution_currency THEN 'currency_conflict'
 WHEN a.source='futu' AND a.action_type='distribution' AND currency='HKD' AND total>0
 AND terms_count=(ordinary>0)::INT+(special>0)::INT
 AND ordinary*10=coalesce(a.cash_dividend_per_10,0) AND special*10=coalesce(a.special_dividend_per_10,0)
 THEN if(total=ordinary+special,'exact','source_total_conflict')
 ELSE 'terms_conflict' END AS reason
 FROM actions a LEFT JOIN terms t ON a.instrument_id=t.ID AND a.action_date=t.ex
 ), result AS (
 SELECT *,reason IN ('source_precision','rounded_statement','exact') AS ok FROM checked
 )
 SELECT corporate_action_id,reason,if(ok,artifact,NULL) AS artifact,if(ok,pos,NULL) AS pos,if(ok,process,NULL) AS process,
 if(ok,fy,NULL) AS fy,if(ok,pub,NULL) AS pub,if(ok,rec,NULL) AS rec,if(ok,paid,NULL) AS paid,if(ok,ccy,NULL) AS ccy
 FROM result
 ) m WHERE c.corporate_action_id=m.corporate_action_id`, string(raw), provider, string(scope))
	if err != nil {
		return err
	}
	_, err = tx.ExecContext(ctx, `INSERT INTO meta.validation_result(ingest_run_id,source,dataset,rule_code,severity,subject_type,subject_key,passed,details)
 SELECT ?, 'futu','dividends',c.dividend_match,'warning','corporate_action',c.source_record_id,false,c.source||'/'||c.instrument_id||'/'||c.action_date
 FROM market.corporate_action c WHERE c.source=? AND c.instrument_id IN (SELECT unnest(?::BIGINT[])) AND c.dividend_match IS NOT NULL
 AND c.dividend_artifact_id IS NULL AND NOT EXISTS (SELECT 1 FROM meta.validation_result v WHERE v.dataset='dividends'
 AND v.subject_key=c.source_record_id AND v.rule_code=c.dividend_match)`, run, provider, string(scope))
	return err
}

// Optional, reviewed page-one issuer notices. An absent or superseded review
// cannot confer a record date on a new dividend.
func applyIssuerRecords(ctx context.Context, tx snapshotDB, root string, run int64) error {
	raw, err := os.ReadFile(filepath.Join(root, "hkex", "dividend-records.json"))
	if os.IsNotExist(err) {
		var existing bool
		if err = tx.QueryRowContext(ctx, `SELECT EXISTS(SELECT 1 FROM meta.artifact WHERE source='hkex' AND dataset='dividend_record')`).Scan(&existing); err != nil {
			return err
		}
		if existing {
			return errors.New("missing reviewed issuer notices")
		}
		return nil
	}
	if err != nil {
		return err
	}
	var notices []struct {
		Symbol, URL, SHA256, Ex, PerShare, Deadline, Record, Pay, FiscalYear string
		Retrieved                                                            time.Time
	}
	if err = json.Unmarshal(raw, &notices); err != nil {
		return err
	}
	if notices == nil {
		return errors.New("invalid issuer review list")
	}
	seen := map[string]bool{}
	for _, n := range notices {
		key := n.Symbol + "/" + n.Ex
		if seen[key] {
			return fmt.Errorf("duplicate record-date review %s", key)
		}
		seen[key] = true
		name := filepath.Base(n.URL)
		if !strings.HasPrefix(n.Symbol, "HK.") || !(strings.HasPrefix(n.URL, "https://www.hkexnews.hk/listedco/listconews/sehk/") || strings.HasPrefix(n.URL, "https://www1.hkexnews.hk/listedco/listconews/sehk/")) || !strings.HasSuffix(name, ".pdf") || n.Retrieved.IsZero() || !strings.HasSuffix(n.Deadline, "+08:00") {
			return errors.New("invalid issuer notice")
		}
		file := filepath.Join("hkex", name)
		pdf, err := os.ReadFile(filepath.Join(root, file))
		if err != nil {
			return err
		}
		if !bytes.HasPrefix(pdf, []byte("%PDF-")) || fmt.Sprintf("%x", sha256.Sum256(pdf)) != n.SHA256 {
			return fmt.Errorf("issuer notice hash mismatch: %s", name)
		}
		var artifact int64
		if err = tx.QueryRowContext(ctx, `INSERT INTO meta.artifact(source,dataset,source_locator,fetched_at,sha256,content_length,media_type,local_path,parser_version,ingest_run_id)
 VALUES ('hkex','dividend_record',?,?,?,?,'application/pdf',?,'page-one-review-v1',?)
 ON CONFLICT(source,dataset,source_locator,sha256) DO UPDATE SET sha256=excluded.sha256 RETURNING artifact_id`, n.URL+"#page=1", n.Retrieved, n.SHA256, len(pdf), file, run).Scan(&artifact); err != nil {
			return err
		}
		_, err = tx.ExecContext(ctx, `UPDATE market.corporate_action c SET record_date=r.rec,transfer_deadline=r.deadline,record_evidence_id=r.art
 FROM core.instrument_identifier i,(SELECT ?::BIGINT art,?::DATE rec,?::TIMESTAMPTZ deadline) r
 WHERE i.instrument_id=c.instrument_id AND i.provider=c.source AND i.identifier_type='symbol' AND i.is_primary AND i.valid_to IS NULL AND i.identifier_value=?
 AND c.source='futu' AND c.dividend_match='exact' AND c.action_date=?::DATE AND c.payable_date=?::DATE AND c.dividend_fiscal_year=?
 AND c.distribution_currency='HKD' AND c.cash_dividend_per_10=?::DECIMAL(30,12)*10 AND coalesce(c.special_dividend_per_10,0)=0
 AND c.reported_record_date=(r.deadline AT TIME ZONE 'Asia/Hong_Kong')::DATE AND r.rec BETWEEN c.reported_record_date AND c.payable_date`, artifact, n.Record, n.Deadline, n.Symbol, n.Ex, n.Pay, n.FiscalYear, n.PerShare)
		if err != nil {
			return err
		}
	}
	return nil
}
