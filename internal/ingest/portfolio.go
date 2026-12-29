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
