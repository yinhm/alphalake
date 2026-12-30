package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"io"
	"os"
	"time"

	"github.com/yinhm/alphalake/internal/ingest"
	"github.com/yinhm/alphalake/internal/source/bse"
	"github.com/yinhm/alphalake/internal/source/chinabond"
	"github.com/yinhm/alphalake/internal/source/damodaran"
	"github.com/yinhm/alphalake/internal/source/safe"
	duckstore "github.com/yinhm/alphalake/internal/store/duckdb"
)

func runCountryRiskSync(ctx context.Context, args []string) error {
	return runReferenceSync(ctx, "sync-country-risk", args)
}
func runReferenceSync(ctx context.Context, command string, args []string) error {
	if len(args) < 1 {
		return usageError("usage: %s <db-path> [--offline] [--python executable] [--parser path]", command)
	}
	fs := flag.NewFlagSet(command, flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	python := fs.String("python", "python3", "Python with the selected parser dependencies")
	defaultScript := damodaran.DefaultScript
	switch command {
	case "sync-bse-code-transitions":
		defaultScript = bse.Script
	case "sync-company-industries":
		defaultScript = damodaran.CompanyIndustryScript
	case "sync-industry-capital":
		defaultScript = damodaran.CapitalScript
	case "sync-industry-beta":
		defaultScript = damodaran.BetaScript
	case "sync-credit-spreads":
		defaultScript = damodaran.CreditScript
	case "sync-cny-yield":
		defaultScript = chinabond.Script
	}
	script := fs.String("parser", defaultScript, "reviewed parser script")
	offline := fs.Bool("offline", false, "replay latest verified local archive without HTTP")
	local := fs.String("local", "", "import existing source file; acquisition time is import time")
	if err := fs.Parse(args[1:]); err != nil {
		return parseError(err)
	}
	if fs.NArg() != 0 {
		return usageError("unexpected reference arguments")
	}
	db, err := duckstore.OpenInitialized(ctx, args[0])
	if err != nil {
		return err
	}
	defer db.Close()
	sync := ingest.SyncCountryRisk
	switch command {
	case "sync-bse-code-transitions":
		sync = ingest.SyncBSECodeTransitions
	case "sync-company-industries":
		sync = ingest.SyncCompanyIndustries
	case "sync-industry-capital":
		sync = ingest.SyncIndustryCapital
	case "sync-industry-beta":
		sync = ingest.SyncIndustryBeta
	case "sync-credit-spreads":
		sync = ingest.SyncCreditSpreads
	case "sync-cny-yield":
		sync = ingest.SyncCNYGovernmentYield
	}
	root, err := duckstore.FinancialArchiveRoot(ctx, db)
	if err != nil {
		return err
	}
	out, err := sync(ctx, db, root, ingest.ReferenceOptions{Python: *python, Script: *script, Offline: *offline, LocalPath: *local})
	if encodeErr := json.NewEncoder(os.Stdout).Encode(out); encodeErr != nil {
		return errors.Join(err, encodeErr)
	}
	return err
}

func runWACCReferenceExport(ctx context.Context, args []string) error {
	if len(args) < 1 {
		return usageError("usage: export-wacc-references <db-path> --as-of RFC3339 [--latest | --country-release N --beta-release N --yield-release N [--credit-release N]] [--recorded-cutoff RFC3339]")
	}
	fs := flag.NewFlagSet("export-wacc-references", flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	at := fs.String("as-of", "", "public information cutoff")
	recorded := fs.String("recorded-cutoff", "", "optional system knowledge cutoff")
	country := fs.Int64("country-release", 0, "explicit country release")
	beta := fs.Int64("beta-release", 0, "explicit beta release")
	credit := fs.Int64("credit-release", 0, "optional explicit synthetic credit release")
	yield := fs.Int64("yield-release", 0, "explicit yield release")
	latest := fs.Bool("latest", false, "select four available releases by observation date and revision time")
	if err := fs.Parse(args[1:]); err != nil {
		return parseError(err)
	}
	if fs.NArg() != 0 {
		return usageError("unexpected reference export arguments")
	}
	if *latest && (*country != 0 || *beta != 0 || *yield != 0 || *credit != 0) {
		return usageError("latest and explicit WACC release IDs are mutually exclusive")
	}
	asof, err := time.Parse(time.RFC3339Nano, *at)
	if err != nil {
		return parseError(err)
	}
	var cutoff *time.Time
	if *recorded != "" {
		r, err := time.Parse(time.RFC3339Nano, *recorded)
		if err != nil {
			return parseError(err)
		}
		cutoff = &r
	}
	if _, err := os.Stat(args[0]); err != nil {
		return err
	}
	db, err := duckstore.OpenReadOnly(ctx, args[0])
	if err != nil {
		return err
	}
	defer db.Close()
	var credits []int64
	if *credit != 0 {
		credits = []int64{*credit}
	}
	var result map[string]any
	if *latest {
		result, err = duckstore.ExportLatestWACCReferences(ctx, db, asof, cutoff)
	} else {
		result, err = duckstore.ExportWACCReferences(ctx, db, asof, cutoff, *country, *beta, *yield, credits...)
	}
	if err != nil {
		return err
	}
	return json.NewEncoder(os.Stdout).Encode(result)
}

func runIndustryCapitalExport(ctx context.Context, args []string) error {
	if len(args) < 1 {
		return usageError("usage: export-industry-capital <db-path> --as-of RFC3339 [--release N] [--recorded-cutoff RFC3339]; omitted release selects latest")
	}
	fs := flag.NewFlagSet("export-industry-capital", flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	at := fs.String("as-of", "", "information cutoff")
	known := fs.String("recorded-cutoff", "", "system knowledge cutoff")
	id := fs.Int64("release", 0, "fixed release; zero selects latest")
	if err := fs.Parse(args[1:]); err != nil {
		return parseError(err)
	}
	if fs.NArg() != 0 {
		return usageError("unexpected capital export arguments")
	}
	asof, err := time.Parse(time.RFC3339Nano, *at)
	if err != nil {
		return parseError(err)
	}
	var recorded *time.Time
	if *known != "" {
		v, e := time.Parse(time.RFC3339Nano, *known)
		if e != nil {
			return parseError(e)
		}
		recorded = &v
	}
	if _, err = os.Stat(args[0]); err != nil {
		return err
	}
	db, err := duckstore.OpenReadOnly(ctx, args[0])
	if err != nil {
		return err
	}
	defer db.Close()
	out, err := duckstore.ExportIndustryCapital(ctx, db, asof, recorded, *id)
	if err != nil {
		return err
	}
	return json.NewEncoder(os.Stdout).Encode(out)
}

func runFX(ctx context.Context, command string, args []string) error {
	if len(args) == 0 {
		return usageError("usage: %s <db-path> --from YYYY-MM-DD --to YYYY-MM-DD", command)
	}
	fs := flag.NewFlagSet(command, flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	from := fs.String("from", "", "first date, inclusive")
	to := fs.String("to", "", "last date, inclusive")
	var cutoff string
	var options ingest.ReferenceOptions
	if command == "sync-fx" {
		fs.StringVar(&options.Python, "python", "python3", "Python executable")
		fs.StringVar(&options.Script, "parser", safe.Script, "reviewed parser")
		fs.BoolVar(&options.Offline, "offline", false, "replay each exact archived window")
		fs.StringVar(&options.LocalPath, "local", "", "one dated SAFE response")
	} else {
		fs.StringVar(&cutoff, "as-of", "", "system knowledge cutoff RFC3339")
	}
	if err := fs.Parse(args[1:]); err != nil {
		return parseError(err)
	}
	start, err := parseCLIDate(*from)
	if err != nil {
		return parseError(err)
	}
	end, err := parseCLIDate(*to)
	if err != nil {
		return parseError(err)
	}
	if start.After(end) || fs.NArg() != 0 {
		return usageError("invalid FX range or extra arguments")
	}
	if command == "fx-rates" {
		var asOf *time.Time
		if cutoff != "" {
			t, e := time.Parse(time.RFC3339Nano, cutoff)
			if e != nil {
				return parseError(e)
			}
			asOf = &t
		}
		db, e := duckstore.OpenReadOnly(ctx, args[0])
		if e != nil {
			return e
		}
		defer db.Close()
		out, e := duckstore.FXRates(ctx, db, start, end, asOf)
		if e != nil {
			return e
		}
		return json.NewEncoder(os.Stdout).Encode(out)
	}
	db, err := duckstore.OpenInitialized(ctx, args[0])
	if err != nil {
		return err
	}
	defer db.Close()
	root, err := duckstore.FinancialArchiveRoot(ctx, db)
	if err != nil {
		return err
	}
	out, err := ingest.SyncFX(ctx, db, root, start, end, options)
	return errors.Join(err, json.NewEncoder(os.Stdout).Encode(out))
}

func runPortfolioMarket(ctx context.Context, command string, args []string) error {
	if len(args) == 0 {
		return usageError("%s requires a database path", command)
	}
	fs := flag.NewFlagSet(command, flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	var offline, reusePairs, holdings bool
	var returns string
	var date string
	if command == "portfolio-prices" {
		fs.StringVar(&date, "date", "", "pricing day")
		fs.BoolVar(&holdings, "holdings-stdin", false, "read symbols and action start day from stdin")
	} else {
		fs.StringVar(&date, "through", "", "last completed day")
		fs.BoolVar(&offline, "offline", false, "replay approved artifacts")
		fs.StringVar(&returns, "returns-from", "", "only refresh official total return levels")
		fs.BoolVar(&reusePairs, "reuse-pairs", false, "keep the last published A/H list for this refresh")
	}
	if err := fs.Parse(args[1:]); err != nil {
		return parseError(err)
	}
	if fs.NArg() != 0 {
		return usageError("unexpected arguments")
	}
	day, err := parseCLIDate(date)
	if err != nil {
		return parseError(err)
	}
	if command == "portfolio-prices" {
		db, err := duckstore.OpenReadOnly(ctx, args[0])
		if err != nil {
			return err
		}
		defer db.Close()
		var input struct {
			Symbols      []string
			Since        string
			History      string
			Fundamentals bool
		}
		var since time.Time
		if holdings {
			dec := json.NewDecoder(io.LimitReader(os.Stdin, 65536))
			dec.DisallowUnknownFields()
			if dec.Decode(&input) != nil || input.Symbols == nil || dec.Decode(&struct{}{}) != io.EOF {
				return usageError("invalid holdings request")
			}
			since, err = parseCLIDate(input.Since)
			if err != nil {
				return parseError(err)
			}
		}
		var first time.Time
		if input.History != "" {
			first, err = parseCLIDate(input.History)
			if err != nil {
				return parseError(err)
			}
		}
		result, err := duckstore.PortfolioPrices(ctx, db, day, input.Symbols, since, first, input.Fundamentals)
		if err != nil {
			return err
		}
		return json.NewEncoder(os.Stdout).Encode(result)
	}
	db, err := duckstore.OpenInitialized(ctx, args[0])
	if err != nil {
		return err
	}
	defer db.Close()
	root, err := duckstore.FinancialArchiveRoot(ctx, db)
	if err != nil {
		return err
	}
	if returns != "" {
		first, e := parseCLIDate(returns)
		if e != nil || reusePairs || offline {
			return usageError("use --returns-from YYYY-MM-DD alone with --through")
		}
		result, e := ingest.SyncReturnLevels(ctx, db, root, first, day)
		if e != nil {
			return e
		}
		return json.NewEncoder(os.Stdout).Encode(result)
	}
	result, err := ingest.SyncPortfolioMarket(ctx, db, root, day, offline, reusePairs)
	if err != nil {
		return err
	}
	return json.NewEncoder(os.Stdout).Encode(result)
}
