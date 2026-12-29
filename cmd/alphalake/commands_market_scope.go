package main

import (
	"flag"
	"fmt"
	"os"
	"strings"

	"github.com/yinhm/alphalake/internal/ingest"
	"github.com/yinhm/alphalake/internal/source/tdx"
)

func parseMarketScope(cmd string, args []string) (scope ingest.MarketScope, force bool, err error) {
	fs := flag.NewFlagSet(cmd, flag.ContinueOnError)
	fs.BoolVar(&scope.AllMarket, "all-market", false, "explicit all-market operation")
	if cmd == "sync-actions" {
		fs.BoolVar(&force, "force", false, "allow replacement of suspiciously short histories")
	}
	fs.Func("symbols", "comma-separated registered TDX symbols", func(raw string) error {
		for _, s := range strings.Split(raw, ",") {
			k, e := tdx.NormalizeSymbol(s)
			if e != nil || k.ProviderSymbol != s {
				return usageError("invalid TDX symbol %q", s)
			}
			scope.Symbols = append(scope.Symbols, s)
		}
		return nil
	})
	if err = fs.Parse(args); err != nil {
		return scope, false, parseError(err)
	}
	if fs.NArg() != 0 || scope.AllMarket && len(scope.Symbols) > 0 {
		return scope, false, usageError("%s <db> [--symbols sh600519,... | --all-market]", cmd)
	}
	return scope, force, nil
}

func reportMarketFailures(failures []ingest.MarketFailure) {
	for _, f := range failures {
		fmt.Fprintf(os.Stderr, "failed symbol=%s %v\n", f.Symbol, f.Err)
	}
}
