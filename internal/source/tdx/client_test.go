package tdx

import (
	"context"
	"encoding/hex"
	"errors"
	"testing"
	"time"

	"github.com/injoyai/tdx/v2/protocol"
)

type fakeDailyClient struct {
	resp *protocol.KlineResp
	err  error
}

func (f fakeDailyClient) GetKlineDayAll(string) (*protocol.KlineResp, error) {
	return f.resp, f.err
}

func TestDailyWindowSDKUnits(t *testing.T) {
	// Re-encode the 2026-11-02 sz300866 bar with 83,396 lots on the wire.
	body, err := hex.DecodeString("0100ee2835018ef60cd840bc0fe65800e2a247ce674b4e")
	if err != nil {
		t.Fatal(err)
	}
	c, err := DialHosts([]string{reportTestServer(t, protocol.TypeKline, body, 0)})
	if err != nil {
		t.Fatal(err)
	}
	defer c.Close()
	day := time.Date(2026, 11, 2, 0, 0, 0, 0, time.UTC)
	bars, err := c.StockDailyBarsWindow(t.Context(), 1, "sz300866", day, day)
	if err != nil || len(bars) != 1 {
		t.Fatal(bars, err)
	}
	b := bars[0]
	if b.Open != 105.87 || b.High != 106.89 || b.Low != 100.2 || b.Close != 101.75 ||
		b.Volume != 8339600 || b.Amount != 853144448 {
		t.Fatalf("wrong SDK units: %+v", b)
	}
}

func TestFetchStockDailyBarsNormalizesSDKTypes(t *testing.T) {
	loc := time.FixedZone("UTC-10", -10*60*60)
	sdkTime := time.Date(2026, 9, 3, 15, 0, 0, 0, loc)
	fake := fakeDailyClient{resp: &protocol.KlineResp{List: []*protocol.Kline{{
		Open:   10.01,
		High:   10.25,
		Low:    9.95,
		Close:  10.12,
		Volume: 12300,
		Amount: 987654.321,
		Time:   sdkTime,
	}}}}

	bars, err := fetchStockDailyBars(context.Background(), fake, 42, "sh600519")
	if err != nil {
		t.Fatalf("fetchStockDailyBars() error = %v", err)
	}
	if len(bars) != 1 {
		t.Fatalf("len(bars) = %d, want 1", len(bars))
	}
	bar := bars[0]
	if bar.InstrumentID != 42 || bar.Source != Provider {
		t.Fatalf("identity/source = (%d, %q)", bar.InstrumentID, bar.Source)
	}
	if bar.Open != 10.01 || bar.Close != 10.12 {
		t.Fatalf("prices = open %.3f close %.3f", bar.Open, bar.Close)
	}
	if bar.Amount != 987654.321 || bar.High != 10.25 || bar.Low != 9.95 {
		t.Fatalf("daily amounts = %+v", bar)
	}
	if bar.Volume != 12300 {
		t.Fatalf("volume = %d, want 12300 shares", bar.Volume)
	}
	wantDate := time.Date(2026, 9, 3, 0, 0, 0, 0, time.UTC)
	if !bar.TradeDate.Equal(wantDate) {
		t.Fatalf("trade date = %v, want calendar date %v", bar.TradeDate, wantDate)
	}
	fake.resp.List[0].Volume = -1
	if _, err := fetchStockDailyBars(t.Context(), fake, 42, "sh600519"); err == nil {
		t.Fatal("negative SDK volume accepted")
	}
}

func TestFetchStockDailyBarsHonorsCanceledContext(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	cancel()

	_, err := fetchStockDailyBars(ctx, fakeDailyClient{}, 1, "sh600519")
	if !errors.Is(err, context.Canceled) {
		t.Fatalf("error = %v, want context.Canceled", err)
	}
}
