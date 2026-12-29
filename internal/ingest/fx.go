package ingest

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"time"

	"github.com/yinhm/alphalake/internal/artifact"
	"github.com/yinhm/alphalake/internal/source/safe"
	duckstore "github.com/yinhm/alphalake/internal/store/duckdb"
)

type FXWindow struct {
	ReferenceSummary
	From     string   `json:"from"`
	To       string   `json:"to"`
	First    string   `json:"first,omitempty"`
	Last     string   `json:"last,omitempty"`
	NoFixing []string `json:"no_fixing_dates,omitempty"`
	Error    string   `json:"error,omitempty"`
}

func SyncFX(ctx context.Context, db *sql.DB, root string, from, to time.Time, options ReferenceOptions) ([]FXWindow, error) {
	if from.IsZero() || to.IsZero() || from.After(to) || to.Format(time.DateOnly) > time.Now().In(chinaMarketZone).Format(time.DateOnly) {
		return nil, errors.New("invalid or future SAFE range")
	}
	if options.LocalPath != "" && (options.Offline || from.Year() != to.Year()) {
		return nil, errors.New("local SAFE import requires one window without --offline")
	}
	if options.Script == "" {
		options.Script = safe.Script
	}
	var results []FXWindow
	var failures []error
	for !from.After(to) {
		end := time.Date(from.Year(), 12, 31, 0, 0, 0, 0, from.Location())
		if to.Before(end) {
			end = to
		}
		w := FXWindow{From: from.Format(time.DateOnly), To: end.Format(time.DateOnly)}
		feed := referenceFeed{safe.Source, safe.Dataset, safe.WindowURL(w.From, w.To), "text/html; charset=utf-8", safe.ParserVersion}
		var err error
		w.ReferenceSummary, err = syncReference(ctx, db, root, options, feed, func(runID int64, stored artifact.Stored) (int64, bool, int, error) {
			s, hash, e := safe.Parse(ctx, defaultPython(options.Python), options.Script, artifact.Resolve(root, stored))
			if e != nil {
				return 0, false, 0, e
			}
			if s.Start != w.From || s.End != w.To {
				return 0, false, 0, errors.New("SAFE response does not match requested dates")
			}
			w.First = s.Observations[len(s.Observations)-1].Date
			w.Last = s.ObservationDate
			for day, i := end, 0; !day.Before(from); day = day.AddDate(0, 0, -1) {
				key := day.Format(time.DateOnly)
				if i < len(s.Observations) && key == s.Observations[i].Date {
					i += 2
				} else {
					w.NoFixing = append(w.NoFixing, key)
				}
			}
			id, inserted, e := duckstore.PublishFX(ctx, db, runID, stored.ArtifactID, hash, s)
			return id, inserted, len(s.Observations), e
		})
		if err != nil {
			w.Error = err.Error()
			failures = append(failures, fmt.Errorf("SAFE %s..%s: %w", w.From, w.To, err))
		}
		results = append(results, w)
		if ctx.Err() != nil {
			failures = append(failures, ctx.Err())
			break
		}
		from = end.AddDate(0, 0, 1)
	}
	return results, errors.Join(failures...)
}
