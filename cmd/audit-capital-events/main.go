// Read-only TDX event check for explicit share-date to quote-date windows.
package main

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"strings"
	"time"

	"github.com/yinhm/alphalake/internal/domain"
	"github.com/yinhm/alphalake/internal/source/tdx"
)

type window struct {
	Ticker string `json:"ticker"`
	Start  string `json:"share_date"`
	End    string `json:"close_date"`
}

// Only observations with share semantics verified by the source adapter qualify.
type anchor struct {
	Date     string `json:"date"`
	Total    int64  `json:"total_shares"`
	Conflict bool   `json:"conflict"`
}

func (a *anchor) observe(row *domain.ShareCapital) {
	day := row.EffectiveDate.Format(time.DateOnly)
	if day > a.Date {
		*a = anchor{Date: day, Total: row.TotalShares}
	} else if day == a.Date && row.TotalShares != a.Total {
		a.Conflict = true
	}
}

type result struct {
	window
	Checked time.Time                `json:"checked_at"`
	Status  string                   `json:"status"`
	Reason  string                   `json:"reason,omitempty"`
	Records int                      `json:"history_records"`
	Base    anchor                   `json:"base"`
	Latest  anchor                   `json:"latest"`
	Events  []domain.CorporateAction `json:"events,omitempty"`
}

func (w window) symbol() (string, error) {
	prefix, code, _ := strings.Cut(w.Ticker, ":")
	market := map[string]string{"SHSE": "sh", "SZSE": "sz"}[prefix]
	key, err := tdx.NormalizeSymbol(market + code)
	if market == "" || err != nil {
		return "", fmt.Errorf("invalid SH/SZ ticker: %s", w.Ticker)
	}
	return key.ProviderSymbol, nil
}

func inspect(w window, fetch func(string) ([]domain.CorporateActionObservation, error)) result {
	r := result{window: w, Status: "unknown"}
	start, a := time.Parse(time.DateOnly, w.Start)
	end, b := time.Parse(time.DateOnly, w.End)
	symbol, err := w.symbol()
	if err != nil || a != nil || b != nil || start.After(end) || end.After(time.Now()) {
		r.Reason = "invalid_or_missing_window"
		return r
	}
	rows, err := fetch(symbol)
	r.Checked = time.Now().UTC()
	if err != nil {
		r.Reason = err.Error()
		return r
	}
	if len(rows) == 0 {
		r.Reason = "empty_history"
		return r
	}
	r.Records = len(rows)
	r.Status = "no_event_observed"
	for _, row := range rows {
		event := row.Action
		if cap := row.ShareCapital; cap != nil && !cap.EffectiveDate.After(end) {
			r.Latest.observe(cap)
			if !cap.EffectiveDate.After(start) {
				r.Base.observe(cap)
			}
		}
		if event.ActionDate.After(start) && !event.ActionDate.After(end) {
			r.Events = append(r.Events, event)
			r.Status = "review_events"
		}
	}
	return r
}

func run() error {
	var windows []window
	dec := json.NewDecoder(os.Stdin)
	dec.DisallowUnknownFields()
	if err := dec.Decode(&windows); err != nil {
		return err
	}
	if dec.Decode(new(any)) != io.EOF || len(windows) == 0 {
		return fmt.Errorf("expected one nonempty JSON array")
	}
	seen := map[string]bool{}
	for _, w := range windows {
		if _, err := w.symbol(); err != nil {
			return err
		}
		if seen[w.Ticker] {
			return fmt.Errorf("duplicate ticker %s", w.Ticker)
		}
		seen[w.Ticker] = true
	}
	c, err := tdx.DialDefault()
	if err != nil {
		return err
	}
	defer c.Close()
	fetch := func(code string) ([]domain.CorporateActionObservation, error) {
		ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
		defer cancel()
		return c.CorporateActions(ctx, code)
	}
	enc := json.NewEncoder(os.Stdout)
	for _, w := range windows {
		if err := enc.Encode(inspect(w, fetch)); err != nil {
			return err
		}
	}
	return nil
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
