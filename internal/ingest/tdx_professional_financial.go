package ingest

import (
	"context"
	"crypto/md5"
	"database/sql"
	"encoding/hex"
	"errors"
	"fmt"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"time"

	"github.com/yinhm/alphalake/internal/artifact"
	"github.com/yinhm/alphalake/internal/domain"
	tdxfinancial "github.com/yinhm/alphalake/internal/source/tdx/financial"
	duckstore "github.com/yinhm/alphalake/internal/store/duckdb"
)

const (
	tdxProfessionalFinancialDataset = "professional_financial"
	gpcwParserVersion               = "gpcw-v1"
)

type TDXProfessionalFinancialSource interface {
	instrumentSnapshotSource
	ProfessionalFinancialFileList(context.Context) ([]tdxfinancial.FileEntry, []byte, error)
	ProfessionalFinancialPackage(context.Context, tdxfinancial.FileEntry) ([]byte, error)
	NormalizeProfessionalFinancialPackage(tdxfinancial.FileEntry, []byte, int64) ([]domain.ProviderFinancialRecord, error)
}

type TDXProfessionalFinancialOptions struct {
	Offline     bool      // only existing local packages and identities; no network calls
	MaxPackages int       // zero means every listed package; positive processes newest N
	Through     time.Time // optional maximum report period, independent of observation time
	From        time.Time // optional inclusive lower bound, applied before newest-N selection
	Now         func() time.Time
	OnProgress  func(TDXProfessionalFinancialProgress)
}

type TDXProfessionalFinancialProgress struct {
	RunID             int64
	Processed         int
	Total             int
	Package           string
	Packages          int
	Skipped           int
	RecordsAttempted  int
	RecordsInserted   int
	RecordsReassigned int
	RecordsUnresolved int
	Unresolved        int
	Acknowledged      int
	Failures          int
	Error             string // 当前包失败原因，采集期间立即记录，避免仅在最终摘要保留首个错误。
}

type TDXProfessionalFinancialFailure struct {
	Package string
	Err     error
}

type TDXProfessionalFinancialSummary struct {
	CacheFallbacks    int
	RunID             int64
	Listed            int
	Selected          int
	Packages          int
	Skipped           int
	RecordsAttempted  int
	RecordsInserted   int
	RecordsReassigned int
	RecordsUnresolved int
	Unresolved        int // pending unresolved records only; acknowledged records are separate
	Acknowledged      int
	Failures          []TDXProfessionalFinancialFailure
	MasterFailures    []InstrumentMasterFailure
}

type TDXProfessionalFinancialBatchError struct {
	Failures []TDXProfessionalFinancialFailure
}

func (e *TDXProfessionalFinancialBatchError) Error() string {
	if e == nil || len(e.Failures) == 0 {
		return ""
	}
	return fmt.Sprintf("%d TDX professional-financial packages failed; first %s: %v", len(e.Failures), e.Failures[0].Package, e.Failures[0].Err)
}

func SyncTDXProfessionalFinancial(ctx context.Context, db *sql.DB, source TDXProfessionalFinancialSource, artifactRoot string) (TDXProfessionalFinancialSummary, error) {
	return SyncTDXProfessionalFinancialWithOptions(ctx, db, source, artifactRoot, TDXProfessionalFinancialOptions{})
}

func SyncTDXProfessionalFinancialWithOptions(
	ctx context.Context,
	db *sql.DB,
	source TDXProfessionalFinancialSource,
	artifactRoot string,
	options TDXProfessionalFinancialOptions,
) (summary TDXProfessionalFinancialSummary, retErr error) {
	if db == nil {
		return summary, errors.New("duckdb is nil")
	}
	if source == nil {
		return summary, errors.New("TDX professional-financial source is nil")
	}
	artifactRoot = strings.TrimSpace(artifactRoot)
	if artifactRoot == "" {
		return summary, errors.New("artifact root is required")
	}
	if options.MaxPackages < 0 {
		return summary, errors.New("max packages must be non-negative")
	}
	if !options.From.IsZero() && !options.Through.IsZero() && options.From.After(options.Through) {
		return summary, errors.New("financial range starts after its upper bound")
	}
	now := time.Now()
	if options.Now != nil {
		now = options.Now()
	}
	if now.IsZero() {
		return summary, errors.New("financial observation time is zero")
	}

	runID, err := duckstore.StartIngestRun(ctx, db, "tdx", tdxProfessionalFinancialDataset, nil)
	if err != nil {
		return summary, fmt.Errorf("start TDX professional-financial ingest run: %w", err)
	}
	summary.RunID = runID
	defer func() {
		finalizeTrackedRun(ctx, db, runID, professionalFinancialRunStatus(summary, retErr), &retErr)
	}()

	var entries []tdxfinancial.FileEntry
	var manifestRaw []byte
	var fallback bool
	if options.Offline {
		entries, manifestRaw, err = localFinancialManifest(artifactRoot)
		fallback = err == nil
	} else {
		entries, manifestRaw, fallback, err = financialManifest(ctx, source, artifactRoot)
	}
	if err != nil && !fallback {
		return summary, err
	}
	if fallback {
		if options.Offline {
			err = errors.New("explicit offline snapshot; upstream version not checked")
		}
		summary.CacheFallbacks++
		if e := financialCacheDiagnostic(ctx, db, runID, "gpcw.txt", err); e != nil {
			return summary, e
		}
	}
	var master InstrumentMasterRefreshResult
	var masterErr error
	if options.Offline {
		masterErr = errors.New("explicit offline sync uses retained identities")
	} else {
		master, masterErr = refreshInstrumentMaster(ctx, db, runID, source)
	}
	if masterErr != nil {
		var known int
		if e := db.QueryRowContext(ctx, `SELECT count(*) FROM core.instrument_identifier WHERE provider='tdx'`).Scan(&known); e != nil {
			return summary, e
		}
		if known == 0 || ctx.Err() != nil {
			return summary, fmt.Errorf("refresh TDX instrument master: %w", masterErr)
		}
		summary.CacheFallbacks++
		if e := financialCacheDiagnostic(ctx, db, runID, "retained_instrument_master", masterErr); e != nil {
			return summary, e
		}
	}
	summary.MasterFailures = master.Failures

	summary.Listed = len(entries)
	if _, err := artifact.Persist(ctx, db, artifactRoot, artifact.Input{
		Source: "tdx", Dataset: tdxProfessionalFinancialDataset,
		SourceLocator: "tdxfin/gpcw.txt", FetchedAt: now,
		MediaType: "text/plain", ParserVersion: "gpcw-list-v1",
		IngestRunID: &runID, Content: manifestRaw,
	}); err != nil {
		return summary, fmt.Errorf("persist gpcw file-list artifact: %w", err)
	}

	if !fallback {
		if err := atomicCacheWrite(filepath.Join(artifactRoot, "tdx-cache", "gpcw.txt"), manifestRaw); err != nil {
			return summary, err
		}
	}

	sort.Slice(entries, func(i, j int) bool { return entries[i].Filename > entries[j].Filename })
	// The live manifest includes empty placeholders. A reporting period must
	// have ended in China, including the whole final calendar day.
	cutoff := "gpcw" + now.In(domain.ChinaDisclosureLocation).AddDate(0, 0, -1).Format("20060102") + ".zip"
	if through := "gpcw" + options.Through.Format("20060102") + ".zip"; !options.Through.IsZero() && through < cutoff {
		cutoff = through
	}
	for len(entries) > 0 && entries[0].Filename > cutoff {
		entries = entries[1:]
	}
	if !options.From.IsZero() {
		floor := "gpcw" + options.From.Format("20060102") + ".zip"
		for len(entries) > 0 && entries[len(entries)-1].Filename < floor {
			entries = entries[:len(entries)-1]
		}
	}
	if options.MaxPackages > 0 && len(entries) > options.MaxPackages {
		entries = entries[:options.MaxPackages]
	}
	summary.Selected = len(entries)

	for i, entry := range entries {
		if err := ctx.Err(); err != nil {
			return summary, err
		}
		checkpointKey := fmt.Sprintf("package:include-bse=%t:%s", domain.IncludesBSE(ctx), entry.Filename)
		checkpoint, done, err := duckstore.GetCheckpoint(ctx, db, "tdx", tdxProfessionalFinancialDataset, checkpointKey)
		if err != nil {
			summary.Failures = append(summary.Failures, TDXProfessionalFinancialFailure{Package: entry.Filename, Err: err})
			reportProfessionalFinancialProgress(options, summary, i+1, entry.Filename)
			continue
		}

		var stored artifact.Stored
		var raw []byte
		var found bool
		if !options.Offline {
			stored, raw, found, err = loadRetainedFinancialPackage(ctx, db, artifactRoot, entry)
		}
		if err != nil {
			summary.Failures = append(summary.Failures, TDXProfessionalFinancialFailure{Package: entry.Filename, Err: err})
			reportProfessionalFinancialProgress(options, summary, i+1, entry.Filename)
			continue
		}
		if !found {
			cachedEntry, cachedRaw, cacheErr := ReadFinancialCache(ctx, db, artifactRoot, entry)
			if cacheErr == nil && (sameFinancialEntry(cachedEntry, entry) || fallback) {
				raw = cachedRaw
				entry = cachedEntry
				err = nil
			} else {
				if options.Offline {
					err = fmt.Errorf("offline package unavailable: %s: %v", entry.Filename, cacheErr)
				} else {
					raw, err = source.ProfessionalFinancialPackage(ctx, entry)
				}
				if err == nil && (int64(len(raw)) != entry.Size || !md5Matches(raw, entry.MD5)) {
					err = fmt.Errorf("download checksum/size mismatch: %s", entry.Filename)
				}
				if err != nil && ctx.Err() == nil && cacheErr == nil {
					if e := financialCacheDiagnostic(ctx, db, runID, entry.Filename, err); e != nil {
						return summary, e
					}
					summary.CacheFallbacks++
					entry = cachedEntry
					raw = cachedRaw
					err = nil
				}
			}
			if err != nil {
				summary.Failures = append(summary.Failures, TDXProfessionalFinancialFailure{Package: entry.Filename, Err: err})
				reportProfessionalFinancialProgress(options, summary, i+1, entry.Filename)
				continue
			}
			stored, err = artifact.Persist(ctx, db, artifactRoot, artifact.Input{
				Source: "tdx", Dataset: tdxProfessionalFinancialDataset,
				SourceLocator: "tdxfin/" + entry.Filename, FetchedAt: now,
				MediaType: "application/zip", ParserVersion: gpcwParserVersion,
				IngestRunID: &runID, Content: raw,
			})
			if err != nil {
				summary.Failures = append(summary.Failures, TDXProfessionalFinancialFailure{Package: entry.Filename, Err: err})
				reportProfessionalFinancialProgress(options, summary, i+1, entry.Filename)
				continue
			}
		}

		if err := publishFinancialCache(artifactRoot, entry, stored); err != nil {
			return summary, err
		}
		if done && strings.EqualFold(checkpoint, entry.MD5) {
			summary.Skipped++
			reportProfessionalFinancialProgress(options, summary, i+1, entry.Filename)
			continue
		}

		records, err := source.NormalizeProfessionalFinancialPackage(entry, raw, stored.ArtifactID)
		if err != nil {
			summary.Failures = append(summary.Failures, TDXProfessionalFinancialFailure{Package: entry.Filename, Err: err})
			reportProfessionalFinancialProgress(options, summary, i+1, entry.Filename)
			continue
		}
		resolved, resolutionInputs, err := resolveProviderFinancialRecords(ctx, db, records)
		if err != nil {
			summary.Failures = append(summary.Failures, TDXProfessionalFinancialFailure{Package: entry.Filename, Err: err})
			reportProfessionalFinancialProgress(options, summary, i+1, entry.Filename)
			continue
		}
		if !domain.IncludesBSE(ctx) {
			excluded := map[int64]bool{}
			kept := resolutionInputs[:0]
			for _, input := range resolutionInputs {
				if strings.HasPrefix(input.IdentifierValue, "bj") {
					excluded[input.InstrumentID] = true
					continue
				}
				kept = append(kept, input)
			}
			resolutionInputs = kept
			keptRecords := resolved[:0]
			for _, record := range resolved {
				if !excluded[record.InstrumentID] {
					keptRecords = append(keptRecords, record)
				}
			}
			resolved = keptRecords
		}
		resolutionState, factWrite, err := duckstore.PublishFinancialPackage(ctx, db, runID, stored.SHA256, resolved, resolutionInputs, checkpointKey, entry.MD5)
		if err != nil {
			summary.Failures = append(summary.Failures, TDXProfessionalFinancialFailure{Package: entry.Filename, Err: err})
			reportProfessionalFinancialProgress(options, summary, i+1, entry.Filename)
			continue
		}
		summary.Packages++
		summary.RecordsAttempted += factWrite.Attempted
		summary.RecordsInserted += factWrite.Inserted
		summary.RecordsReassigned += factWrite.Reassigned
		summary.RecordsUnresolved += factWrite.Removed
		summary.Unresolved += resolutionState.Pending
		summary.Acknowledged += resolutionState.Acknowledged
		reportProfessionalFinancialProgress(options, summary, i+1, entry.Filename)
	}

	if len(summary.Failures) != 0 {
		return summary, &TDXProfessionalFinancialBatchError{Failures: summary.Failures}
	}
	return summary, nil
}

func loadRetainedFinancialPackage(ctx context.Context, db *sql.DB, artifactRoot string, entry tdxfinancial.FileEntry) (artifact.Stored, []byte, bool, error) {
	versions, _, err := artifact.LoadHealthyVersions(ctx, db, artifactRoot, "tdx", tdxProfessionalFinancialDataset, "tdxfin/"+entry.Filename, 0)
	if err != nil {
		return artifact.Stored{}, nil, false, err
	}
	for _, version := range versions {
		if md5Matches(version.Content, entry.MD5) {
			return version.Stored, version.Content, true, nil
		}
	}
	// Missing/corrupt local revisions are cache misses. The provider download path
	// independently verifies manifest size+MD5 before Persist repairs/reuses the
	// content-addressed object.
	return artifact.Stored{}, nil, false, nil
}

func resolveProviderFinancialRecords(ctx context.Context, db *sql.DB, records []domain.ProviderFinancialRecord) ([]domain.ProviderFinancialRecord, []duckstore.ProviderFinancialResolutionInput, error) {
	if len(records) == 0 {
		return nil, nil, nil
	}
	excluded, err := duckstore.UnmappedDuplicatePositions(ctx, db)
	if err != nil {
		return nil, nil, err
	}
	period := records[0].ReportPeriod
	provider := strings.TrimSpace(records[0].Provider)
	if provider == "" {
		return nil, nil, errors.New("gpcw record provider is empty")
	}
	codes := make([]string, 0, len(records))
	seenCodes := make(map[string]domain.ProviderFinancialRecord, len(records))
	conflicts := make(map[string]string)
	unique := make([]domain.ProviderFinancialRecord, 0, len(records))
	for _, record := range records {
		if record.ArtifactID != records[0].ArtifactID || record.SourceFile != records[0].SourceFile {
			return nil, nil, errors.New("gpcw package mixes archive identities")
		}
		if !record.ReportPeriod.Equal(period) {
			return nil, nil, fmt.Errorf("gpcw package mixes report periods %s and %s", period.Format("2006-01-02"), record.ReportPeriod.Format("2006-01-02"))
		}
		if strings.TrimSpace(record.Provider) != provider {
			return nil, nil, fmt.Errorf("gpcw package mixes providers %q and %q", provider, record.Provider)
		}
		code := strings.TrimSpace(record.ProviderCode)
		if previous, exists := seenCodes[code]; exists {
			comparison := record
			comparison.SourceRow = previous.SourceRow
			if len(comparison.ProviderFields) == len(previous.ProviderFields) {
				comparison.ProviderFields = append([]domain.ProviderFloat32(nil), comparison.ProviderFields...)
				for i := range comparison.ProviderFields {
					if excluded[i+1] {
						comparison.ProviderFields[i] = previous.ProviderFields[i]
					}
				}
			}
			if reflect.DeepEqual(previous, comparison) {
				continue
			}
			differences := []string{}
			for i, field := range record.ProviderFields {
				if i >= len(previous.ProviderFields) || field.Bits != previous.ProviderFields[i].Bits {
					differences = append(differences, fmt.Sprintf("FN%d", i+1))
				}
			}
			conflicts[code] = fmt.Sprintf("conflicting duplicate provider records: code=%s markers=%d/%d fields=%s; entire security withheld; raw archive retains all alternatives", code, previous.MarketMarker, record.MarketMarker, strings.Join(differences, ","))
			continue
		}
		seenCodes[code] = record
		codes = append(codes, code)
		unique = append(unique, record)
	}
	records = unique
	resolutions, err := duckstore.ResolveProviderCodesAt(ctx, db, provider, codes, period)
	if err != nil {
		return nil, nil, err
	}
	resolved := make([]domain.ProviderFinancialRecord, 0, len(records))
	resolutionInputs := make([]duckstore.ProviderFinancialResolutionInput, 0, len(records))
	for i, record := range records {
		resolution := resolutions[i]
		reason := ""
		if conflict, found := conflicts[record.ProviderCode]; found {
			reason = conflict
			resolution.InstrumentID = 0
			resolution.IdentifierValue = ""
		} else if resolution.Resolved() {
			record.InstrumentID = resolution.InstrumentID
			resolved = append(resolved, record)
		} else if len(resolution.Candidates) == 0 {
			reason = fmt.Sprintf("no temporal %s symbol for raw code %s at %s", provider, record.ProviderCode, period.Format("2006-01-02"))
		} else {
			reason = fmt.Sprintf("raw code %s is ambiguous across temporal provider symbols: %s", record.ProviderCode, strings.Join(resolution.Candidates, ","))
		}
		resolutionInputs = append(resolutionInputs, duckstore.ProviderFinancialResolutionInput{
			ArtifactID:      record.ArtifactID,
			Source:          record.Provider,
			SourceFile:      record.SourceFile,
			ReportPeriod:    record.ReportPeriod,
			ProviderCode:    record.ProviderCode,
			MarketMarker:    record.MarketMarker,
			InstrumentID:    resolution.InstrumentID,
			IdentifierValue: resolution.IdentifierValue,
			Reason:          reason,
		})
	}
	return resolved, resolutionInputs, nil
}

func md5Matches(content []byte, want string) bool {
	sum := md5.Sum(content)
	return strings.EqualFold(hex.EncodeToString(sum[:]), strings.TrimSpace(want))
}

func reportProfessionalFinancialProgress(options TDXProfessionalFinancialOptions, summary TDXProfessionalFinancialSummary, processed int, name string) {
	if options.OnProgress == nil {
		return
	}
	var failure string
	if n := len(summary.Failures); n > 0 && summary.Failures[n-1].Package == name {
		failure = summary.Failures[n-1].Err.Error()
	}
	options.OnProgress(TDXProfessionalFinancialProgress{
		RunID: summary.RunID, Processed: processed, Total: summary.Selected,
		Package: name, Packages: summary.Packages, Skipped: summary.Skipped,
		RecordsAttempted: summary.RecordsAttempted, RecordsInserted: summary.RecordsInserted,
		RecordsReassigned: summary.RecordsReassigned, RecordsUnresolved: summary.RecordsUnresolved,
		Unresolved: summary.Unresolved, Acknowledged: summary.Acknowledged,
		Failures: len(summary.Failures) + len(summary.MasterFailures),
		Error:    failure,
	})
}

func professionalFinancialRunStatus(summary TDXProfessionalFinancialSummary, runErr error) string {
	if errors.Is(runErr, context.Canceled) || errors.Is(runErr, context.DeadlineExceeded) {
		return duckstore.IngestRunCanceled
	}
	if runErr == nil && summary.CacheFallbacks == 0 && summary.Unresolved == 0 && len(summary.MasterFailures) == 0 {
		return duckstore.IngestRunCompleted
	}
	if summary.Packages > 0 || summary.Unresolved > 0 || summary.CacheFallbacks > 0 || len(summary.MasterFailures) > 0 {
		return duckstore.IngestRunPartial
	}
	return duckstore.IngestRunFailed
}
