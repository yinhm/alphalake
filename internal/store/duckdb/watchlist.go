package duckdb

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"time"

	"github.com/yinhm/alphalake/internal/domain"
	"github.com/yinhm/alphalake/internal/source/futu"
)

type watchMember struct {
	id                           int64
	symbol, group, mic, currency string
}

// Frozen lists are projections of approved scopes, never a second selection policy.
func projectWatchlist(ctx context.Context, tx snapshotDB, run int64, code, name, provider string, day time.Time, path string, raw []byte, members []watchMember, replay bool) error {
	taxonomy := domain.ClassificationTaxonomy{Source: "alphalake", Code: code, Name: name, Type: "watchlist"}
	s := domain.ClassificationSnapshot{Taxonomy: taxonomy, Complete: true}
	groups := map[string]int{}
	expected := map[string]watchMember{}
	for _, m := range members {
		if m.id <= 0 || m.group == "" || expected[m.symbol].id != 0 {
			return fmt.Errorf("invalid or duplicate watchlist member %q", m.symbol)
		}
		expected[m.symbol] = m
		i, ok := groups[m.group]
		if !ok {
			i = len(s.Nodes)
			groups[m.group] = i
			s.Nodes = append(s.Nodes, domain.ClassificationNodeObservation{Taxonomy: taxonomy, SourceNodeCode: m.group, Name: m.group, Level: 1})
		}
		s.Nodes[i].Members = append(s.Nodes[i].Members, domain.Identifier{Provider: provider, Type: "symbol", Value: m.symbol})
	}
	digest := fmt.Sprintf("%x", sha256.Sum256(raw))
	var artifact int64
	if !replay {
		err := tx.QueryRowContext(ctx, `INSERT INTO meta.artifact(source,dataset,source_locator,fetched_at,sha256,content_length,media_type,local_path,parser_version,ingest_run_id)
 VALUES('alphalake','watchlist',?,now(),?,?,'application/json',?,'watchlist-v1',?)
 ON CONFLICT(source,dataset,source_locator,sha256) DO UPDATE SET sha256=excluded.sha256 RETURNING artifact_id`, code, digest, len(raw), path, run).Scan(&artifact)
		if err != nil {
			return err
		}
		result, err := applyClassification(ctx, tx, run, day, time.Now().UTC(), s, &artifact)
		if err != nil {
			return err
		}
		if result.Unresolved != 0 || result.Members != len(members) || result.Closed != 0 {
			return fmt.Errorf("watchlist %s changed or unresolved: %+v", code, result)
		}
	}
	rows, err := tx.QueryContext(ctx, `SELECT instrument_id,symbol,group_code,exchange_mic,quote_currency,
    coalesce(effective_from=? AND a.sha256=? AND instrument_type=IF(w.list_code='portfolio_funds','etf','equity') AND a.source='alphalake' AND a.dataset='watchlist' AND a.source_locator=w.list_code AND a.local_path=? AND a.content_length=?,false)
 FROM classification.watchlist w LEFT JOIN meta.artifact a USING(artifact_id)
 WHERE list_code=? AND provider=?`, day, digest, path, len(raw), code, provider)
	if err != nil {
		return err
	}
	defer rows.Close()
	for rows.Next() {
		var m watchMember
		var valid bool
		if err = rows.Scan(&m.id, &m.symbol, &m.group, &m.mic, &m.currency, &valid); err != nil {
			return err
		}
		if !valid || expected[m.symbol] != m {
			return fmt.Errorf("watchlist identity mismatch %s", m.symbol)
		}
		delete(expected, m.symbol)
	}
	if err = rows.Err(); err != nil {
		return err
	}
	if len(expected) != 0 {
		return fmt.Errorf("watchlist %s missing %d verified members", code, len(expected))
	}
	return nil
}

func trackSouthbound(ctx context.Context, tx snapshotDB, root string, stocks []futu.Stock, run int64, replay bool) (map[string]int64, error) {
	ids := map[string]int64{}
	day, err := time.Parse(time.DateOnly, futu.MembershipDate)
	if err != nil {
		return nil, err
	}
	var members, extra []watchMember
	for _, s := range stocks {
		symbol := domain.Identifier{Provider: "futu", Type: "symbol", Value: "HK." + s.Code}
		id, _, found, e := resolveInstrumentIdentifierTx(ctx, tx, symbol)
		if e != nil {
			return nil, e
		}
		if !found && !replay {
			id, e = upsertInstrumentTx(ctx, tx, domain.InstrumentRef{Type: domain.InstrumentEquity, ExchangeMIC: "XHKG", Currency: "HKD", Name: s.Name}, symbol)
			if e != nil {
				return nil, e
			}
		}
		ids[s.Code] = id
		m := watchMember{id, symbol.Value, s.Sector, "XHKG", "HKD"}
		if s.Sector == futu.PortfolioSector {
			extra = append(extra, m)
		} else {
			members = append(members, m)
		}
	}
	raw, err := os.ReadFile(filepath.Join(root, futu.MembershipFile))
	if err != nil {
		return nil, err
	}
	if len(extra) > 0 {
		if err = projectWatchlist(ctx, tx, run, "portfolio_hk", "组合港股", "futu", day, futu.MembershipFile, raw, extra, replay); err != nil {
			return nil, err
		}
	}
	return ids, projectWatchlist(ctx, tx, run, "southbound_100", "港股通追踪", "futu", day, futu.MembershipFile, raw, members, replay)
}

// ImportCoverageWatchlist reads the frozen formal scope only. No reserves or new selection.
func ImportCoverageWatchlist(ctx context.Context, db *sql.DB) error {
	_, err := coverageWatchlist(ctx, db, false)
	return err
}

func coverageWatchlist(ctx context.Context, db *sql.DB, verify bool) ([]watchMember, error) {
	root, err := FinancialArchiveRoot(ctx, db)
	if err != nil {
		return nil, err
	}
	raw, err := os.ReadFile(filepath.Join(root, "derived/coverage-universe/current.json"))
	if err != nil {
		return nil, err
	}
	var p struct {
		File      string    `json:"coverage_file"`
		SHA       string    `json:"coverage_sha256"`
		ScopeFile string    `json:"scope_file"`
		ScopeSHA  string    `json:"scope_sha256"`
		Frozen    time.Time `json:"frozen_at"`
	}
	if err = json.Unmarshal(raw, &p); err != nil {
		return nil, err
	}
	read := func(name, sha string) ([]byte, error) {
		if !filepath.IsLocal(name) {
			return nil, errors.New("invalid scope path")
		}
		b, e := os.ReadFile(filepath.Join(root, name))
		if e != nil {
			return nil, e
		}
		if fmt.Sprintf("%x", sha256.Sum256(b)) != sha {
			return nil, errors.New("coverage hash mismatch")
		}
		return b, nil
	}
	raw, err = read(p.File, p.SHA)
	if err != nil {
		return nil, err
	}
	scope, err := read(p.ScopeFile, p.ScopeSHA)
	if err != nil {
		return nil, err
	}
	type member struct {
		ID           int64 `json:"instrument_id"`
		Ticker, Pool string
	}
	var data struct {
		Formal []member
		Frozen time.Time `json:"frozen_at"`
	}
	var approved []member
	if err = json.Unmarshal(raw, &data); err != nil {
		return nil, err
	}
	if err = json.Unmarshal(scope, &approved); err != nil {
		return nil, err
	}
	if len(approved) != 500 || len(data.Formal) != 500 || p.Frozen.IsZero() || !p.Frozen.Equal(data.Frozen) {
		return nil, errors.New("unexpected coverage scope")
	}
	ids := map[string]int64{}
	for _, m := range approved {
		ids[m.Ticker] = m.ID
	}
	var members []watchMember
	core := 0
	for _, m := range data.Formal {
		if len(m.Ticker) != 9 || m.Ticker[6] != '.' || m.ID <= 0 || ids[m.Ticker] != m.ID {
			return nil, fmt.Errorf("invalid formal member %s", m.Ticker)
		}
		delete(ids, m.Ticker)
		prefix := map[string]string{"SH": "sh", "SZ": "sz"}[m.Ticker[7:]]
		if prefix == "" || !sixDigitCode.MatchString(m.Ticker[:6]) {
			return nil, fmt.Errorf("invalid ticker %s", m.Ticker)
		}
		switch m.Pool {
		case "core":
			core++
		case "expansion":
		default:
			return nil, fmt.Errorf("invalid tier %s", m.Pool)
		}
		members = append(members, watchMember{m.ID, prefix + m.Ticker[:6], m.Pool, map[string]string{"sh": "XSHG", "sz": "XSHE"}[prefix], "CNY"})
	}
	if core != 400 {
		return nil, fmt.Errorf("unexpected core count %d", core)
	}
	if verify {
		err = projectWatchlist(ctx, db, 0, "coverage_500", "沪深研究覆盖", "tdx", dateUTC(p.Frozen), p.File, raw, members, true)
		return members, err
	}
	return members, saveWatchlist(ctx, db, "coverage_500", "沪深研究覆盖", dateUTC(p.Frozen), p.File, raw, members)
}

func saveWatchlist(ctx context.Context, db *sql.DB, code, name string, day time.Time, path string, raw []byte, members []watchMember) error {
	tx, err := db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	var run int64
	if err = tx.QueryRowContext(ctx, `INSERT INTO meta.ingest_run(source,dataset,status) VALUES('alphalake','watchlist','running') RETURNING ingest_run_id`).Scan(&run); err != nil {
		return err
	}
	if err = projectWatchlist(ctx, tx, run, code, name, "tdx", day, path, raw, members, false); err != nil {
		return err
	}
	var overlap bool
	if err = tx.QueryRowContext(ctx, `SELECT EXISTS(SELECT 1 FROM classification.watchlist WHERE list_code IN ('portfolio_equities','coverage_500') AND provider='tdx' GROUP BY instrument_id HAVING count(*)>1)`).Scan(&overlap); err != nil {
		return err
	}
	if overlap {
		return errors.New("组合增补股票与研究池重复")
	}
	sha := fmt.Sprintf("%x", sha256.Sum256(raw))
	if err = finishIngestRun(ctx, tx, run, IngestRunCompleted, &sha, nil); err != nil {
		return err
	}
	return tx.Commit()
}

// CoverageInstruments verifies the stored projection against the frozen files.
// An empty, stale or incomplete projection must never widen a sync.
func CoverageInstruments(ctx context.Context, db *sql.DB) ([]domain.InstrumentObservation, error) {
	members, err := coverageWatchlist(ctx, db, true)
	if err != nil {
		return nil, err
	}
	out := make([]domain.InstrumentObservation, 0, len(members))
	for _, m := range members {
		out = append(out, domain.InstrumentObservation{
			Instrument: domain.InstrumentRef{InstrumentID: m.id, Type: domain.InstrumentEquity, ExchangeMIC: m.mic, Currency: m.currency},
			Identifier: domain.Identifier{InstrumentID: m.id, Provider: "tdx", Type: "symbol", Value: m.symbol},
		})
	}
	return out, nil
}

// PortfolioFunds keeps exchange-traded funds separate from the equity research universe.
func PortfolioFunds(ctx context.Context, db *sql.DB, register bool) ([]domain.InstrumentObservation, error) {
	return portfolioList(ctx, db, register, "funds", "组合场内基金", domain.InstrumentETF)
}

func PortfolioEquities(ctx context.Context, db *sql.DB, register bool) ([]domain.InstrumentObservation, error) {
	return portfolioList(ctx, db, register, "equities", "组合沪深股票", domain.InstrumentEquity)
}

func portfolioList(ctx context.Context, db *sql.DB, register bool, group, name string, kind domain.InstrumentType) ([]domain.InstrumentObservation, error) {
	path, code := "portfolio/"+group+".json", "portfolio_"+group
	root, err := FinancialArchiveRoot(ctx, db)
	if err != nil {
		return nil, err
	}
	raw, err := os.ReadFile(filepath.Join(root, path))
	if !register && os.IsNotExist(err) {
		var registered bool
		if err = db.QueryRowContext(ctx, "SELECT EXISTS(FROM classification.taxonomy WHERE source='alphalake' AND taxonomy_code=?)", code).Scan(&registered); err != nil {
			return nil, err
		}
		if registered {
			return nil, errors.New("portfolio list missing")
		}
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var list struct {
		Date    string
		Symbols []string
	}
	if err = json.Unmarshal(raw, &list); err != nil {
		return nil, err
	}
	day, err := time.Parse(time.DateOnly, list.Date)
	if err != nil || len(list.Symbols) == 0 || day.After(time.Now()) {
		return nil, errors.New("invalid portfolio list")
	}
	rows, err := ListTDXInstruments(ctx, db, list.Symbols...)
	if err != nil {
		return nil, err
	}
	if len(rows) != len(list.Symbols) {
		return nil, errors.New("incomplete or duplicate portfolio identities")
	}
	var members []watchMember
	for _, r := range rows {
		i, s := r.Instrument, r.Identifier.Value
		if i.Type != kind || i.Currency != "CNY" || len(s) != 8 || !sixDigitCode.MatchString(s[2:]) ||
			!((s[:2] == "sh" && i.ExchangeMIC == "XSHG") || (s[:2] == "sz" && i.ExchangeMIC == "XSHE")) {
			return nil, fmt.Errorf("unsupported portfolio %s member %s", group, s)
		}
		members = append(members, watchMember{i.InstrumentID, s, group, i.ExchangeMIC, i.Currency})
	}
	if register {
		err = saveWatchlist(ctx, db, code, name, day, path, raw, members)
	} else {
		err = projectWatchlist(ctx, db, 0, code, name, "tdx", day, path, raw, members, true)
	}
	return rows, err
}
