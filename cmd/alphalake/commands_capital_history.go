package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"io"
	"os"

	store "github.com/yinhm/alphalake/internal/store/duckdb"
)

// Offline upgrades work exclusively on a new, checkpointed copy.
func runDatabaseCopy(ctx context.Context, command string, args []string) error {
	if len(args) != 2 {
		return usageError("%s <source-db> <new-candidate-db>", command)
	}
	source, err := store.OpenReadOnly(ctx, args[0])
	if err != nil {
		return err
	}
	defer source.Close()
	version, err := store.CurrentSchemaVersion(ctx, source)
	if err != nil {
		return err
	}
	if command == "upgrade-market-model" {
		if version < 61 || version >= store.SchemaVersion {
			return fmt.Errorf("market upgrade requires schema61 through 68, got %d", version)
		}
	} else if command == "upgrade-daily-bars" {
		if version != 60 {
			return fmt.Errorf("daily upgrade requires schema60, got %d", version)
		}
	} else if version != store.SchemaVersion && !(version == 59 && command == "extend-financial-history") {
		return fmt.Errorf("%s requires current schema %d", command, store.SchemaVersion)
	}
	if _, err = os.Stat(args[0] + ".wal"); !os.IsNotExist(err) {
		return fmt.Errorf("source must be checkpointed and have no WAL before copying")
	}
	if _, err = os.Lstat(args[1] + ".wal"); !os.IsNotExist(err) {
		return fmt.Errorf("candidate must have no WAL")
	}
	if command == "compact-database" {
		if err = store.CompactFinancialCopy(ctx, args[0], args[1]); err != nil {
			return err
		}
		fmt.Printf("unpublished compacted candidate: %s; compare before publication\n", args[1])
		return nil
	}
	input, err := os.Open(args[0])
	if err != nil {
		return err
	}
	defer input.Close()
	output, err := os.OpenFile(args[1], os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		return err
	}
	hash := sha256.New()
	_, err = io.Copy(io.MultiWriter(output, hash), input)
	if err == nil {
		err = output.Sync()
	}
	closeErr := output.Close()
	if err != nil {
		return err
	}
	if closeErr != nil {
		return closeErr
	}
	if err = source.Close(); err != nil {
		return err
	}
	candidate, err := store.Open(ctx, args[1])
	if err != nil {
		return err
	}
	defer candidate.Close()
	if version == 59 {
		if err = store.UpgradeStatementRuns(ctx, candidate); err != nil {
			return err
		}
	}
	if version == 59 || command == "upgrade-daily-bars" {
		if err = store.UpgradeDailyBars(ctx, candidate); err != nil {
			return err
		}
	}
	if version != store.SchemaVersion {
		if err = store.UpgradeMarketModel(ctx, candidate); err != nil {
			return err
		}
	}
	if command == "extend-financial-history" {
		run, result, err := store.RebuildFinancialHistoryCopy(ctx, candidate)
		if err != nil {
			return fmt.Errorf("unpublished candidate %s failed: %w", args[1], err)
		}
		fmt.Printf("financial history run=%d inserted=%d updated=%d removed=%d rejected=%d; existing filing links retained\n", run, result.Inserted, result.Updated, result.Removed, result.Rejected)
	}
	if err = candidate.Close(); err != nil {
		return err
	}
	// A market-only migration leaves freed blocks reusable without rewriting the financial matrix.
	if command == "extend-financial-history" {
		compact := args[1] + ".compact"
		if err = store.CompactFinancialCopy(ctx, args[1], compact); err != nil {
			return err
		}
		if err = keepSmallerHistoryCopy(args[1], compact); err != nil {
			return err
		}
	}
	fmt.Printf("unpublished %s candidate: %s source_sha256=%s; compare before publication\n", command, args[1], hex.EncodeToString(hash.Sum(nil)))
	return nil
}

func keepSmallerHistoryCopy(original, compact string) error {
	before, err := os.Stat(original)
	if err != nil {
		return err
	}
	after, err := os.Stat(compact)
	if err != nil {
		return err
	}
	fmt.Fprintf(os.Stderr, "database bytes before=%d compact=%d\n", before.Size(), after.Size())
	if after.Size() >= before.Size() {
		return os.Remove(compact)
	}
	return os.Rename(compact, original)
}
