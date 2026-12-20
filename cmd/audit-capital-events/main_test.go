package main

import (
	"github.com/yinhm/alphalake/internal/domain"
	"testing"
	"time"
)

func TestWindow(t *testing.T) {
	w := window{"SHSE:600019", "2025-09-30", "2025-10-09"}
	fetch := func(code string) ([]domain.CorporateActionObservation, error) {
		if code != "sh600019" {
			t.Fatal(code)
		}
		var rows []domain.CorporateActionObservation
		for _, d := range []string{"2025-09-30", "2025-10-09", "2025-10-10"} {
			date, _ := time.Parse(time.DateOnly, d)
			rows = append(rows, domain.CorporateActionObservation{Action: domain.CorporateAction{ActionDate: date}})
		}
		return rows, nil
	}
	if r := inspect(w, fetch); r.Status != "review_events" || len(r.Events) != 1 || r.Events[0].ActionDate.Day() != 9 {
		t.Fatal(r)
	}
	if r := inspect(w, func(string) ([]domain.CorporateActionObservation, error) { return nil, nil }); r.Status != "unknown" {
		t.Fatal(r)
	}
	w.End = "2025-10-08"
	if r := inspect(w, fetch); r.Status != "no_event_observed" {
		t.Fatal(r)
	}
	w.Ticker = "BJSE:920001"
	if r := inspect(w, nil); r.Status != "unknown" {
		t.Fatal(r)
	}
}

func TestAnchors(t *testing.T) {
	w := window{"SZSE:300866", "2025-09-30", "2025-12-18"}
	fetch := func(string) ([]domain.CorporateActionObservation, error) {
		var rows []domain.CorporateActionObservation
		for i, d := range []string{"2025-12-18", "2025-09-30", "2025-12-19", "2025-09-30", "2025-06-30"} {
			date, _ := time.Parse(time.DateOnly, d)
			rows = append(rows, domain.CorporateActionObservation{Action: domain.CorporateAction{ActionDate: date}, ShareCapital: &domain.ShareCapital{EffectiveDate: date, TotalShares: int64(100 + i)}})
		}
		return rows, nil
	}
	r := inspect(w, fetch)
	if !r.Base.Conflict || r.Base.Date != w.Start || r.Latest.Conflict || r.Latest.Date != w.End || r.Latest.Total != 100 || len(r.Events) != 1 {
		t.Fatal(r)
	}
}
