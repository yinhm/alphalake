package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"github.com/yinhm/alphalake/internal/ingest"
	tdx "github.com/yinhm/alphalake/internal/source/tdx"
	duckstore "github.com/yinhm/alphalake/internal/store/duckdb"
	"io"
	"os"
	"path/filepath"
	"strings"
	"time"
)

func runValuationQuote(ctx context.Context, args []string) error {
	if len(args) < 2 {
		return usageError("usage: export-valuation-quote <db> <tdx-symbol> --date YYYY-MM-DD --as-of RFC3339")
	}
	fs := flag.NewFlagSet("export-valuation-quote", flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	dateText := fs.String("date", "", "exact market date")
	atText := fs.String("as-of", "", "information cutoff")
	if err := fs.Parse(args[2:]); err != nil {
		return parseError(err)
	}
	if fs.NArg() != 0 {
		return usageError("unexpected arguments")
	}
	day, err := time.Parse("2006-01-02", *dateText)
	if err != nil {
		return parseError(err)
	}
	at, err := time.Parse(time.RFC3339Nano, *atText)
	if err != nil {
		return parseError(err)
	}
	if _, err = os.Stat(args[0]); err != nil {
		return err
	}
	db, err := duckstore.OpenReadOnly(ctx, args[0])
	if err != nil {
		return err
	}
	defer db.Close()
	result, err := duckstore.ExportValuationQuote(ctx, db, args[1], day, at)
	if err != nil {
		return err
	}
	return json.NewEncoder(os.Stdout).Encode(result)
}

func runMarketSource(ctx context.Context, command string, args []string) error {
	if len(args) < 2 {
		return usageError("usage: %s <db> <code-or-date> [--python path] [--offline]", command)
	}
	fs := flag.NewFlagSet(command, flag.ContinueOnError)
	python := fs.String("python", "python3", "parser Python")
	offline := fs.Bool("offline", false, "verified archive replay")
	if e := fs.Parse(args[2:]); e != nil {
		return parseError(e)
	}
	if fs.NArg() != 0 {
		return usageError("unexpected arguments")
	}
	db, e := duckstore.OpenInitialized(ctx, args[0])
	if e != nil {
		return e
	}
	defer db.Close()
	sync := ingest.SyncShareClasses
	if command == "sync-hkex-close" {
		sync = ingest.SyncHKEXQuote
	}
	if command == "sync-equity-proceeds" {
		sync = ingest.SyncEquityProceeds
	}
	out, e := sync(ctx, db, filepath.Dir(args[0]), args[1], ingest.ReferenceOptions{Python: *python, Offline: *offline})
	return errors.Join(e, json.NewEncoder(os.Stdout).Encode(out))
}

func runMarketCapitalExport(ctx context.Context, args []string) error {
	if len(args) < 2 {
		return usageError("usage: export-market-capital <db> <code> --date YYYY-MM-DD --as-of RFC3339 --share-release N [--hk-release N --fx-release N]")
	}
	fs := flag.NewFlagSet("export-market-capital", flag.ContinueOnError)
	dayText := fs.String("date", "", "market date")
	atText := fs.String("as-of", "", "information cutoff")
	shares := fs.Int64("share-release", 0, "share release")
	hk := fs.Int64("hk-release", 0, "H price release")
	fx := fs.Int64("fx-release", 0, "FX release")
	ipo := fs.Int64("ipo-release", 0, "initial H offering proceeds release")
	greenshoe := fs.Int64("greenshoe-release", 0, "over-allotment proceeds release")
	if e := fs.Parse(args[2:]); e != nil {
		return parseError(e)
	}
	if fs.NArg() != 0 {
		return usageError("unexpected arguments")
	}
	day, e := time.Parse("2006-01-02", *dayText)
	if e != nil {
		return parseError(e)
	}
	at, e := time.Parse(time.RFC3339Nano, *atText)
	if e != nil {
		return parseError(e)
	}
	if _, e = os.Stat(args[0]); e != nil {
		return e
	}
	db, e := duckstore.OpenReadOnly(ctx, args[0])
	if e != nil {
		return e
	}
	defer db.Close()
	var funding []int64
	if *ipo != 0 || *greenshoe != 0 {
		funding = []int64{*ipo, *greenshoe}
	}
	out, e := duckstore.ExportMarketCapital(ctx, db, args[1], day, at, *shares, *hk, *fx, funding...)
	if e != nil {
		return e
	}
	return json.NewEncoder(os.Stdout).Encode(out)
}

func runSyncQuoteWindow(ctx context.Context, args []string) error {
	if len(args) < 1 {
		return usageError("usage: sync-valuation-quotes <db> [--symbols sh600004,...] --date YYYY-MM-DD")
	}
	fs := flag.NewFlagSet("sync-valuation-quotes", flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	var symbols []string
	fs.Func("symbols", "explicit resolved SH/SZ symbols", func(s string) error {
		if s == "" {
			return usageError("empty --symbols")
		}
		symbols = append(symbols, strings.Split(s, ",")...)
		return nil
	})
	period := fs.String("date", "", "completed market date; inclusive 14-day lookback")
	report := fs.String("report", "", "new structured source receipt path")
	if e := fs.Parse(args[1:]); e != nil {
		return parseError(e)
	}
	end, e := time.Parse("2006-01-02", *period)
	if e != nil || fs.NArg() != 0 {
		return usageError("valid --date required")
	}
	db, e := duckstore.OpenInitialized(ctx, args[0])
	if e != nil {
		return e
	}
	defer db.Close()
	if symbols == nil {
		members, err := duckstore.CoverageInstruments(ctx, db)
		if err != nil {
			return err
		}
		for _, m := range members {
			symbols = append(symbols, m.Identifier.Value)
		}
	}
	source, e := tdx.DialDefault()
	if e != nil {
		return e
	}
	defer source.Close()
	result, e := ingest.SyncValuationQuoteWindow(ctx, db, source, symbols, end)
	if *report != "" {
		var status string
		if writeErr := db.QueryRowContext(ctx, `SELECT status FROM meta.ingest_run WHERE ingest_run_id=?`, result.RunID).Scan(&status); writeErr != nil {
			return errors.Join(e, writeErr)
		}
		file, writeErr := os.OpenFile(*report, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
		if writeErr != nil {
			return errors.Join(e, writeErr)
		}
		writeErr = json.NewEncoder(file).Encode(map[string]any{
			"contract": "alphalake-quote-sync-v1", "date": end.Format("2006-01-02"), "symbols": symbols, "run_status": status, "result": result,
		})
		if writeErr = errors.Join(writeErr, file.Sync(), file.Close()); writeErr != nil {
			return errors.Join(e, writeErr)
		}
	}
	if writeErr := json.NewEncoder(os.Stdout).Encode(result); writeErr != nil {
		return errors.Join(e, writeErr)
	}
	return e
}
