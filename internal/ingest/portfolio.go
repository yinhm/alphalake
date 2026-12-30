package ingest

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"time"

	"github.com/yinhm/alphalake/internal/artifact"
	"github.com/yinhm/alphalake/internal/source/portfolio"
	duckstore "github.com/yinhm/alphalake/internal/store/duckdb"
)

func SyncPortfolioMarket(ctx context.Context, db *sql.DB, root string, through time.Time, offline, reusePairs bool) (out duckstore.PortfolioReceipt, err error) {
	out.Through = through.Format(time.DateOnly)
	// At 17:00 Shanghai time both markets have completed their closing auctions.
	if through.Year() < 2016 || time.Now().UTC().Before(through.Add(9*time.Hour)) {
		return out, errors.New("use a completed market date since 2016 (after 17:00 UTC+8)")
	}
	prior, err := duckstore.CurrentPortfolio(ctx, db)
	if err != nil {
		return out, err
	}
	if reusePairs && (offline || prior.Through == "") {
		return out, errors.New("--reuse-pairs requires a published list and online calendar/benchmark refresh")
	}
	if out.Through < prior.Through || offline && out.Through != prior.Through {
		return out, fmt.Errorf("cutoff conflicts with published market window %q", prior.Through)
	}
	run, err := duckstore.StartIngestRun(ctx, db, "tencent", "daily_ohlcv", nil)
	if err != nil {
		return out, err
	}
	defer func() {
		if err != nil {
			err = errors.Join(err, duckstore.FinishIngestRun(context.WithoutCancel(ctx), db, run, duckstore.IngestRunFailed, nil, err))
		}
	}()
	out.Artifacts = map[string]int64{}
	data, err := portfolio.Load(through, func(source, dataset, url, media string, historical bool) ([]byte, error) {
		id := prior.Artifacts[url]
		if !offline && !(source == "eastmoney" && reusePairs) && (!historical || id == 0) {
			stored, e := fetchReferenceArtifact(ctx, db, root, ReferenceOptions{}, referenceFeed{source, dataset, url, media, "portfolio-market-v1"}, run)
			if e != nil {
				return nil, fmt.Errorf("%s: %w", url, e)
			}
			id = stored.ArtifactID
		}
		var fetched time.Time
		e := db.QueryRowContext(ctx, `SELECT fetched_at FROM meta.artifact WHERE artifact_id=? AND source=? AND dataset=? AND source_locator=?`, id, source, dataset, url).Scan(&fetched)
		if e != nil {
			return nil, fmt.Errorf("verify artifact for %s: %w", url, e)
		}
		if source == "eastmoney" && (out.PairsFetchedAt.IsZero() || fetched.Before(out.PairsFetchedAt)) {
			out.PairsFetchedAt = fetched.UTC()
		}
		_, b, e := artifact.LoadByID(ctx, db, root, id)
		out.Artifacts[url] = id
		return b, e
	})
	if err != nil {
		return out, err
	}
	err = duckstore.PublishPortfolio(ctx, db, run, data, &out)
	return out, err
}

func SyncReturnLevels(ctx context.Context, db *sql.DB, root string, start, end time.Time) (out map[string]int, err error) {
	if start.After(end) || end.Sub(start) > 90*24*time.Hour || start.Year() < 2016 || time.Now().UTC().Before(end.Add(9*time.Hour)) {
		return nil, errors.New("use a completed window of at most 91 days")
	}
	runs := map[string]int64{}
	defer func() {
		if err != nil {
			for _, id := range runs {
				err = errors.Join(err, duckstore.FinishIngestRun(context.WithoutCancel(ctx), db, id, duckstore.IngestRunFailed, nil, err))
			}
		}
	}()
	for _, s := range []string{"csindex", "hsi"} {
		id, e := duckstore.StartIngestRun(ctx, db, s, "daily_ohlcv", nil)
		if e != nil {
			return nil, e
		}
		runs[s] = id
	}
	levels, err := portfolio.ReturnLevels(start, end, func(source, dataset, url, media string, stable bool) ([]byte, error) {
		if stable {
			versions, _, e := artifact.LoadHealthyVersions(ctx, db, root, source, dataset, url, 1)
			if e != nil {
				return nil, e
			}
			if len(versions) > 0 {
				return versions[0].Content, nil
			}
		}
		a, e := fetchReferenceArtifact(ctx, db, root, ReferenceOptions{}, referenceFeed{source, dataset, url, media, "portfolio-return-v1"}, runs[source])
		if e != nil {
			return nil, fmt.Errorf("%s: %w", url, e)
		}
		_, b, e := artifact.LoadByID(ctx, db, root, a.ArtifactID)
		return b, e
	})
	if err != nil {
		return nil, err
	}
	return duckstore.PublishReturnLevels(ctx, db, runs, levels, start, end)
}
