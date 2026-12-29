package safe

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

func TestDualCurrencyConversion(t *testing.T) {
	python, err := exec.LookPath("python3")
	if err != nil {
		t.Skip(err)
	}
	s, _, err := Parse(t.Context(), python, "parse.py", "testdata/window.html")
	if err != nil {
		t.Fatal(err)
	}
	if s.Start != "2026-08-27" || s.End != "2026-09-09" || len(s.Observations) != 20 ||
		s.Observations[14].Date != "2026-08-31" || s.Observations[14].Value != "6.782800000000" || s.Observations[15].Value != "0.865100000000" {
		t.Fatal(s)
	}
	if _, _, err := Parse(t.Context(), python, "parse.py", "testdata/rates.html"); err == nil {
		t.Fatal("default page accepted as a window")
	}
	for _, bad := range []func(*Snapshot){
		func(s *Snapshot) { s.Start = "2026-01-01" },
		func(s *Snapshot) { s.End = "2026-09-08" },
		func(s *Snapshot) { s.Observations[1].Currency = "USD" },
		func(s *Snapshot) { s.Observations = s.Observations[:19] },
		func(s *Snapshot) { s.Observations[0].Value = "86.458000000000" },
		func(s *Snapshot) { s.Observations[2].Date = s.Observations[0].Date },
		func(s *Snapshot) { s.Observations[0].SourceLocator = "USD" },
		func(s *Snapshot) { s.Observations[0].RawValue = "0"; s.Observations[0].Value = "0.000000000000" },
	} {
		copy := s
		copy.Observations = append([]Rate(nil), s.Observations...)
		bad(&copy)
		if Validate(copy) == nil {
			t.Fatal("invalid FX accepted")
		}
	}
	body, err := os.ReadFile("testdata/window.html")
	if err != nil {
		t.Fatal(err)
	}
	p := filepath.Join(t.TempDir(), "bad.html")
	if err := os.WriteFile(p, []byte(strings.ReplaceAll(string(body), "港元", "美元")), 0600); err != nil {
		t.Fatal(err)
	}
	if _, _, err := Parse(t.Context(), python, "parse.py", p); err == nil {
		t.Fatal("wrong currency accepted")
	}
}
