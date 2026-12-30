package duckdb

import (
	"context"
	"database/sql"
	_ "embed"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"slices"
	"strings"
	"time"

	"github.com/yinhm/alphalake/internal/domain"
	"github.com/yinhm/alphalake/internal/source/portfolio"
)

const portfolioDataset = "portfolio_market"

type PortfolioReceipt struct {
	Through        string            `json:"through"`
	Artifacts      map[string]int64  `json:"artifacts"`
	Pairs          map[string]string `json:"issuer_pairs"`
	PairsFetchedAt time.Time         `json:"pairs_fetched_at"`
	IndexDays      map[string]int    `json:"index_days"`
	CalendarDays   int               `json:"calendar_days"`
}

func CurrentPortfolio(ctx context.Context, db *sql.DB) (r PortfolioReceipt, err error) {
	value, found, err := GetCheckpoint(ctx, db, "public", portfolioDataset, "current")
	if err != nil || !found {
		return r, err
	}
	err = json.Unmarshal([]byte(value), &r)
	return r, err
}

func PublishPortfolio(ctx context.Context, db *sql.DB, run int64, s portfolio.Snapshot, r *PortfolioReceipt) error {
	return withDailyWriteTransaction(ctx, db, func(c *sql.Conn) error {
		var prior PortfolioReceipt
		var previous string
		err := c.QueryRowContext(ctx, `SELECT checkpoint_value FROM meta.checkpoint WHERE source='public' AND dataset=? AND checkpoint_key='current'`, portfolioDataset).Scan(&previous)
		if err == nil {
			if err = json.Unmarshal([]byte(previous), &prior); err != nil {
				return err
			}
			if r.Through < prior.Through {
				return errors.New("cannot roll back market cutoff")
			}
		} else if !errors.Is(err, sql.ErrNoRows) {
			return err
		}

		r.Pairs = map[string]string{}
		rows, err := c.QueryContext(ctx, `SELECT symbol FROM classification.watchlist WHERE list_code IN ('southbound_100','portfolio_hk') AND provider='futu' ORDER BY symbol`)
		if err != nil {
			return err
		}
		for rows.Next() {
			var h string
			if err = rows.Scan(&h); err != nil {
				rows.Close()
				return err
			}
			if a, ok := s.Pairs[strings.TrimPrefix(h, "HK.")]; ok {
				r.Pairs[h] = a
			}
		}
		if err = rows.Err(); err != nil {
			return err
		}
		if len(r.Pairs) == 0 {
			return errors.New("no A/H matches for the Hong Kong watchlist")
		}
		for h, a := range prior.Pairs {
			if r.Pairs[h] != a {
				return fmt.Errorf("review changed A/H association %s %s", h, a)
			}
		}
		for _, h := range slices.Sorted(maps.Keys(r.Pairs)) {
			if err = linkIssuer(ctx, c, r.Pairs[h], h); err != nil {
				return fmt.Errorf("%s %s: %w", r.Pairs[h], h, err)
			}
		}

		r.CalendarDays = len(s.Days)
		days, err := json.Marshal(s.Days)
		if err != nil {
			return err
		}
		_, err = c.ExecContext(ctx, `INSERT INTO market.trading_calendar
   WITH days AS (SELECT unnest(?::STRUCT("Date" DATE,CN INTEGER,HK INTEGER,South INTEGER)[],recursive:=true))
   SELECT mic,"Date",hour_end>0,IF(hour_end>0,TIME '09:30',NULL),IF(hour_end>0,make_time(hour_end,0,0),NULL),src
   FROM days, LATERAL (VALUES ('XSHG',CN,'hkex'),('XSHE',CN,'hkex'),('XHKG',HK,'hkex'),('XHKG',South,'hkex_southbound')) x(mic,hour_end,src)
   ON CONFLICT DO UPDATE SET is_open=excluded.is_open,session_open=excluded.session_open,session_close=excluded.session_close
   WHERE row(trading_calendar.is_open,trading_calendar.session_open,trading_calendar.session_close)
   IS DISTINCT FROM row(excluded.is_open,excluded.session_open,excluded.session_close)`, string(days))
		if err != nil {
			return fmt.Errorf("calendar: %w", err)
		}
		r.IndexDays = map[string]int{}
		var bars []domain.DailyBar
		for _, symbol := range []string{"sh000300", "hkHSI"} {
			id, err := benchmarkID(ctx, c, symbol)
			if err != nil {
				return err
			}
			r.IndexDays[symbol] = len(s.Indices[symbol])
			for _, b := range s.Indices[symbol] {
				b.InstrumentID = id
				bars = append(bars, b)
			}
		}
		if err = mergeDailyBarsOnConn(ctx, c, bars, run, "daily_ohlcv"); err != nil {
			return err
		}
		raw, err := json.Marshal(r)
		if err != nil {
			return err
		}
		checkpoint := string(raw)
		if err = setCheckpointTx(ctx, c, "public", portfolioDataset, "current", checkpoint); err != nil {
			return err
		}
		return finishIngestRun(ctx, c, run, IngestRunCompleted, &checkpoint, nil)
	})
}

func benchmarkID(ctx context.Context, c *sql.Conn, symbol string) (int64, error) {
	// Reuse the CSI 300 security in the TDX master. Market data source is independent of identity.
	ident := domain.Identifier{Provider: "tdx", Type: "symbol", Value: symbol}
	mic, currency := "XSHG", "CNY"
	if symbol == "hkHSI" {
		ident.Provider = "tencent"
		mic, currency = "XHKG", "HKD"
	}
	id, _, found, err := resolveInstrumentIdentifierTx(ctx, c, ident)
	if err != nil {
		return 0, err
	}
	if !found && symbol == "hkHSI" {
		return upsertInstrumentTx(ctx, c, domain.InstrumentRef{Type: domain.InstrumentIndex, ExchangeMIC: mic, Currency: currency, Name: "恒生指数"}, ident)
	}
	var valid bool
	err = c.QueryRowContext(ctx, `SELECT EXISTS(SELECT 1 FROM core.instrument WHERE instrument_id=? AND instrument_type='index' AND exchange_mic=? AND currency=?)`, id, mic, currency).Scan(&valid)
	if err != nil {
		return 0, err
	}
	if !valid {
		return 0, fmt.Errorf("missing or conflicting benchmark identity %s", symbol)
	}
	return id, nil
}

func linkIssuer(ctx context.Context, c *sql.Conn, a, h string) error {
	mic := "XSHE"
	if strings.HasPrefix(a, "sh") {
		mic = "XSHG"
	}
	var aid, hid int64
	for _, v := range []struct {
		provider, symbol, mic, currency string
		id                              *int64
	}{{"tdx", a, mic, "CNY", &aid}, {"futu", h, "XHKG", "HKD", &hid}} {
		id, _, ok, err := resolveInstrumentIdentifierTx(ctx, c, domain.Identifier{Provider: v.provider, Type: "symbol", Value: v.symbol})
		if err != nil {
			return err
		}
		if !ok {
			return fmt.Errorf("missing identity %s", v.symbol)
		}
		err = c.QueryRowContext(ctx, `SELECT instrument_id FROM core.instrument WHERE instrument_id=? AND instrument_type='equity' AND exchange_mic=? AND currency=? AND status='active'`, id, v.mic, v.currency).Scan(v.id)
		if err != nil {
			return err
		}
	}
	var issuer sql.NullInt64
	var conflicts int
	err := c.QueryRowContext(ctx, `WITH ids AS (SELECT DISTINCT company_id FROM core.instrument WHERE instrument_id IN (?,?) AND company_id IS NOT NULL)
 SELECT min(company_id), (count(*)>1)::INT +
 (SELECT count(*) FROM core.instrument WHERE company_id IN (FROM ids) AND instrument_id NOT IN (?,?) AND instrument_type='equity' AND currency IN ('HKD','CNY')) FROM ids`, aid, hid, aid, hid).Scan(&issuer, &conflicts)
	if err != nil {
		return err
	}
	if conflicts != 0 {
		return errors.New("conflicting issuer association")
	}
	if issuer.Valid {
		var present bool
		if err = c.QueryRowContext(ctx, `SELECT EXISTS(SELECT 1 FROM core.company WHERE company_id=?)`, issuer.Int64).Scan(&present); err != nil {
			return err
		}
		if !present {
			return errors.New("dangling company identity")
		}
	} else {
		err = c.QueryRowContext(ctx, `INSERT INTO core.company(short_name,country_code) SELECT name,'CN' FROM core.instrument WHERE instrument_id=? RETURNING company_id`, aid).Scan(&issuer)
		if err != nil {
			return err
		}
	}
	_, err = c.ExecContext(ctx, `UPDATE core.instrument SET company_id=? WHERE instrument_id IN (?,?) AND company_id IS NULL`, issuer.Int64, aid, hid)
	return err
}

//go:embed portfolio_prices.sql
var portfolioSQL string

//go:embed portfolio_reports.sql
var portfolioReportsSQL string

func PortfolioPrices(ctx context.Context, db *sql.DB, date time.Time, symbols []string, since, first time.Time, fundamentals bool) (json.RawMessage, error) {
	var selection any
	if symbols != nil {
		if len(symbols) > 2000 || since.After(date) || since.IsZero() {
			return nil, errors.New("invalid price range or symbol count")
		}
		providerCodes := make([]string, len(symbols))
		for i, ticker := range symbols {
			code, market, _ := strings.Cut(ticker, ".")
			switch {
			case (market == "SH" || market == "SZ") && sixDigitProviderCode(code):
				providerCodes[i] = strings.ToLower(market) + code
			case market == "HK" && len(code) == 5 && sixDigitProviderCode("0"+code):
				providerCodes[i] = "HK." + code
			default:
				return nil, fmt.Errorf("invalid portfolio symbol %q", ticker)
			}
		}
		b, err := json.Marshal(providerCodes)
		if err != nil {
			return nil, err
		}
		selection = string(b)
	} else {
		since = date
	}
	var start any
	if !first.IsZero() {
		days := int(date.Sub(first)/(24*time.Hour)) + 1
		if symbols == nil || first.Before(since) || first.After(date) || days > 3660 || days*(len(symbols)+4) > 120000 {
			return nil, errors.New("invalid portfolio history range")
		}
		start = first.Format(time.DateOnly)
	}
	var result string
	if err := db.QueryRowContext(ctx, portfolioSQL, date.Format(time.DateOnly), selection, since.Format(time.DateOnly), start).Scan(&result); err != nil {
		return nil, err
	}
	if fundamentals && symbols != nil {
		var reports sql.NullString
		if err := db.QueryRowContext(ctx, portfolioReportsSQL, date.Format(time.DateOnly), selection).Scan(&reports); err != nil {
			return nil, err
		}
		if reports.Valid {
			var body map[string]json.RawMessage
			if err := json.Unmarshal([]byte(result), &body); err != nil {
				return nil, err
			}
			body["reports"] = json.RawMessage(reports.String)
			return json.Marshal(body)
		}
	}
	return json.RawMessage(result), nil
}

func PublishReturnLevels(ctx context.Context, db *sql.DB, runs map[string]int64, levels map[string][]domain.DailyBar, start, end time.Time) (map[string]int, error) {
	counts := map[string]int{}
	err := withDailyWriteTransaction(ctx, db, func(c *sql.Conn) error {
		for _, symbol := range []string{"H00300", "HSIGTR"} {
			source, mic, ccy, name := "csindex", "XSHG", "CNY", "沪深300全收益指数"
			if symbol == "HSIGTR" {
				source, mic, ccy, name = "hsi", "XHKG", "HKD", "恒生指数总股息累计指数"
			}
			id, err := upsertInstrumentTx(ctx, c, domain.InstrumentRef{Type: domain.InstrumentIndex, ExchangeMIC: mic, Currency: ccy, Name: name}, domain.Identifier{Provider: source, Type: "symbol", Value: symbol})
			if err != nil {
				return err
			}
			days, err := c.QueryContext(ctx, "SELECT trade_date::VARCHAR,is_open FROM market.trading_calendar WHERE source='hkex' AND exchange_mic=? AND trade_date BETWEEN ? AND ?", mic, start, end)
			if err != nil {
				return err
			}
			calendar := map[string]bool{}
			for days.Next() {
				var d string
				var open bool
				if err = days.Scan(&d, &open); err != nil {
					days.Close()
					return err
				}
				calendar[d] = open
			}
			if err = days.Err(); err != nil {
				return err
			}
			if len(calendar) != int(end.Sub(start).Hours()/24)+1 {
				return fmt.Errorf("%s calendar incomplete", symbol)
			}
			var bars []domain.DailyBar
			for _, b := range levels[symbol] {
				day := b.TradeDate.Format(time.DateOnly)
				open, ok := calendar[day]
				if !ok || b.Close <= 0 {
					return fmt.Errorf("%s duplicate or invalid %s", symbol, day)
				}
				delete(calendar, day)
				if open {
					b.InstrumentID = id
					bars = append(bars, b)
				}
			}
			for d, open := range calendar {
				if open {
					return fmt.Errorf("%s missing session %s", symbol, d)
				}
			}
			if len(bars) == 0 {
				return fmt.Errorf("no sessions %s", symbol)
			}
			if err = mergeDailyBarsOnConn(ctx, c, bars, runs[source], "daily_ohlcv"); err != nil {
				return err
			}
			counts[symbol] = len(bars)
			if err = finishIngestRun(ctx, c, runs[source], IngestRunCompleted, nil, nil); err != nil {
				return err
			}
		}
		return nil
	})
	return counts, err
}
