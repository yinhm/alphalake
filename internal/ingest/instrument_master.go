package ingest

import (
	"context"
	"database/sql"
	"fmt"

	"github.com/yinhm/alphalake/internal/domain"
	duckstore "github.com/yinhm/alphalake/internal/store/duckdb"
)

type instrumentSnapshotSource interface {
	InstrumentSnapshot(context.Context) (domain.InstrumentMasterSnapshot, error)
}

type InstrumentMasterFailure struct {
	Partition string
	Err       error
}

type InstrumentMasterRefreshResult struct {
	Observations []domain.InstrumentObservation
	unresolved   []MarketFailure
	Failures     []InstrumentMasterFailure
}

// refreshInstrumentMaster requires a partitioned provider snapshot; only
// observations from successfully-applied partitions are returned to the caller.
// Partition failures are durable, queryable run diagnostics and also returned
// to the workflow so a healthy partial refresh cannot masquerade as completed.
func refreshInstrumentMaster(ctx context.Context, db *sql.DB, ingestRunID int64, source instrumentSnapshotSource) (InstrumentMasterRefreshResult, error) {
	var refresh InstrumentMasterRefreshResult
	snapshot, err := source.InstrumentSnapshot(ctx)
	if err != nil {
		return refresh, fmt.Errorf("load instrument master snapshot: %w", err)
	}
	result, err := duckstore.ApplyInstrumentMasterSnapshot(ctx, db, snapshot)
	if err != nil {
		return refresh, fmt.Errorf("apply instrument master snapshot: %w", err)
	}
	refresh.Observations = make([]domain.InstrumentObservation, 0, len(snapshot.Observations))
	for i, id := range result.InstrumentIDs {
		if id <= 0 {
			continue
		}
		o := snapshot.Observations[i]
		o.Instrument.InstrumentID = id
		o.Identifier.InstrumentID = id
		refresh.Observations = append(refresh.Observations, o)
	}
	if len(refresh.Observations) == 0 {
		return refresh, fmt.Errorf("instrument master had no successfully applied partitions")
	}
	if len(result.PartitionFailures) != 0 {
		diagnostics := make([]duckstore.IngestDiagnostic, 0, len(result.PartitionFailures))
		refresh.Failures = make([]InstrumentMasterFailure, 0, len(result.PartitionFailures))
		for _, failure := range result.PartitionFailures {
			refresh.Failures = append(refresh.Failures, InstrumentMasterFailure{Partition: failure.Partition, Err: failure.Err})
			diagnostics = append(diagnostics, duckstore.IngestDiagnostic{
				RuleCode:    "instrument_master.partition_failure",
				Severity:    "warning",
				SubjectType: "exchange_partition",
				SubjectKey:  failure.Partition,
				Details:     failure.Err.Error(),
			})
		}
		if err := duckstore.RecordIngestDiagnostics(ctx, db, ingestRunID, snapshot.Source, "instrument_master", diagnostics); err != nil {
			return refresh, fmt.Errorf("record instrument master diagnostics: %w", err)
		}
	}
	return refresh, nil
}

// SyncTDXInstrumentMaster 复用分区刷新，不隐式下载日线。
func SyncTDXInstrumentMaster(ctx context.Context, db *sql.DB, source instrumentSnapshotSource) (result InstrumentMasterRefreshResult, retErr error) {
	run, err := duckstore.StartIngestRun(ctx, db, "tdx", "instrument_master", nil)
	if err != nil {
		return result, err
	}
	defer func() {
		status := duckstore.IngestRunCompleted
		if retErr != nil {
			status = duckstore.IngestRunFailed
		}
		if len(result.Failures) > 0 && len(result.Observations) > 0 {
			status = duckstore.IngestRunPartial
		}
		if ctx.Err() != nil {
			status = duckstore.IngestRunCanceled
		}
		finalizeTrackedRun(ctx, db, run, status, &retErr)
	}()
	result, retErr = refreshInstrumentMaster(ctx, db, run, source)
	if retErr == nil && len(result.Failures) > 0 {
		retErr = fmt.Errorf("instrument master incomplete: %d partition failures; first %s: %w", len(result.Failures), result.Failures[0].Partition, result.Failures[0].Err)
	}
	return result, retErr
}

// MarketScope selects the registered coverage by default. Only the explicit
// all-market operation is allowed to refresh the entire instrument directory.
type MarketScope struct {
	AllMarket bool
	Symbols   []string
}

func (scope MarketScope) instruments(ctx context.Context, db *sql.DB, run int64, src instrumentSnapshotSource) (InstrumentMasterRefreshResult, error) {
	var m InstrumentMasterRefreshResult
	if scope.Symbols == nil {
		if scope.AllMarket && src != nil {
			return refreshInstrumentMaster(ctx, db, run, src)
		}
		var err error
		if scope.AllMarket {
			m.Observations, err = duckstore.ListTDXInstruments(ctx, db)
		} else {
			m.Observations, err = duckstore.CoverageInstruments(ctx, db)
			if err == nil {
				funds, e := duckstore.PortfolioFunds(ctx, db, false)
				if e != nil {
					return m, e
				}
				m.Observations = append(m.Observations, funds...)
				stocks, e := duckstore.PortfolioEquities(ctx, db, false)
				if e != nil {
					return m, e
				}
				m.Observations = append(m.Observations, stocks...)
			}
		}
		return m, err
	}
	if scope.AllMarket || len(scope.Symbols) == 0 {
		return m, fmt.Errorf("invalid explicit TDX selection")
	}
	rows, err := duckstore.ListTDXInstruments(ctx, db, scope.Symbols...)
	if err != nil {
		return m, err
	}
	bySymbol := map[string]domain.InstrumentObservation{}
	for _, o := range rows {
		if !equityOrETF(o.Instrument.Type) {
			continue
		}
		if _, dup := bySymbol[o.Identifier.Value]; dup {
			return m, fmt.Errorf("ambiguous TDX identity %s", o.Identifier.Value)
		}
		bySymbol[o.Identifier.Value] = o
	}
	seen := map[string]bool{}
	for _, sym := range scope.Symbols {
		if seen[sym] {
			continue
		}
		seen[sym] = true
		o, ok := bySymbol[sym]
		if !ok {
			m.unresolved = append(m.unresolved, MarketFailure{sym, fmt.Errorf("TDX symbol not registered or not supported")})
			continue
		}
		m.Observations = append(m.Observations, o)
	}
	return m, nil
}

type MarketFailure struct {
	Symbol string
	Err    error
}

func countMarketEligible(instruments []domain.InstrumentObservation) int {
	count := 0
	for _, o := range instruments {
		if equityOrETF(o.Instrument.Type) {
			count++
		}
	}
	return count
}
