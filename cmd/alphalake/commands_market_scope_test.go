package main

import (
	"testing"

	"github.com/yinhm/alphalake/internal/domain"
)

func TestMarketScope(t *testing.T) {
	s, force, err := parseMarketScope("sync-daily-all", nil)
	if err != nil || s.AllMarket || s.Symbols != nil || force {
		t.Fatal(s, force, err)
	}
	s, force, err = parseMarketScope("sync-actions", []string{"--force", "--symbols", "sh600519,sz300866"})
	if err != nil || s.AllMarket || len(s.Symbols) != 2 || !force {
		t.Fatal(s, force, err)
	}
	s, _, err = parseMarketScope("calc-adjustments", []string{"--all-market"})
	if err != nil || !s.AllMarket {
		t.Fatal(s, err)
	}
	for _, args := range [][]string{{"--symbols="}, {"--symbols", "sh600519,"}, {"--force"}, {"--symbols", "sh600519", "--all-market"}, {"unexpected"}} {
		if _, _, err = parseMarketScope("sync-daily-all", args); err == nil {
			t.Fatal("accepted", args)
		}
	}
}

func TestGuidanceSampleIntersection(t *testing.T) {
	members := []domain.InstrumentObservation{
		{Instrument: domain.InstrumentRef{ExchangeMIC: "XSHG"}, Identifier: domain.Identifier{Value: "sh600519"}},
		{Instrument: domain.InstrumentRef{ExchangeMIC: "XSHE"}, Identifier: domain.Identifier{Value: "sz300866"}},
	}
	got := guidanceSample([]string{"SZSE:600519", "SHSE:600519", "SZSE:000001"}, members)
	if len(got) != 1 || got[0] != "SHSE:600519" {
		t.Fatal(got)
	}
}
