package futu

import (
	"encoding/json"
	"strings"
	"testing"
	"time"
)

func TestDividendWindowReplay(t *testing.T) {
	old := Dividend{Statement: "cash", Process: "Implementation", Amount: "1", Paid: "2001/05/01"}
	recent := old
	recent.Paid = "2026/06/01"
	missing := old
	missing.Paid = "--"
	test := func(mode string) ([]DividendPage, error) {
		return DividendHistory("HK.00002", func(route string) (Page, []byte, error) {
			var rows []Dividend
			switch {
			case strings.HasSuffix(route, "?max_payable_date=2026-06-01"):
				for range 48 {
					rows = append(rows, old)
				}
				if mode == "omit" {
					rows = rows[1:]
				}
			case strings.HasSuffix(route, "?min_payable_date=2026-06-01"):
				for range 51 {
					rows = append(rows, recent)
				}
				if mode == "outside" {
					rows[0] = old
				}
			case route == "HK.00002/corporate-actions/dividends":
				for i := range 100 {
					v := recent
					if mode != "single" {
						if i < 48 {
							v = old
						}
						if i == 99 {
							v = missing
						}
					}
					rows = append(rows, v)
				}
			default:
				t.Fatal(route)
			}
			raw, _ := json.Marshal(map[string]any{"ret_code": 0, "data": map[string]any{"dividend_list": rows}, "pagination": map[string]any{"limit_reached": len(rows) == 100, "has_more": false}})
			return Page{Code: "HK.00002", Kind: "dividends", RequestSHA256: digest([]byte(route)), Retrieved: time.Now()}, raw, nil
		})
	}
	parts, err := test("")
	if err != nil || len(parts) != 3 || parts[0].Items[0].Process != "" || parts[0].Items[99].Process == "" || len(parts[1].Items) != 48 || len(parts[2].Items) != 51 {
		t.Fatal(err, len(parts))
	}
	for _, k := range []string{"omit", "single", "outside"} {
		if _, err := test(k); err == nil {
			t.Fatal(k)
		}
	}
	for _, bad := range []string{`{"ret_code":0,"data":{"dividend_list":[]},"pagination":{}}`, `{"ret_code":0,"data":{"dividend_list":[]},"pagination":{"limit_reached":false,"has_more":true}}`} {
		if _, _, err := decodeDividendPage([]byte(bad)); err == nil {
			t.Fatal(bad)
		}
	}
}
