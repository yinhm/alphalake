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
