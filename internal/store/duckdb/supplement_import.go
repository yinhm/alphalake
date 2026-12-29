package duckdb

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"time"
)

// ReviewedSupplement 是已有原文人工核验后的源补充，不是模型假设。
type ReviewedSupplement struct {
	Code             string              `json:"code"`
	Period           string              `json:"period"`
	Item             string              `json:"item"`
	Value            string              `json:"value"`
	Unit             string              `json:"unit"`
	PeriodBasis      string              `json:"period_basis"`
	Scope            string              `json:"scope"`
	AnnouncementID   string              `json:"announcement_id"`
	PDFSHA256        string              `json:"pdf_sha256"`
	PDFPage          int                 `json:"pdf_page"`
	Reviewer         string              `json:"reviewer"`
	ReviewNote       string              `json:"review_note"`
	Action           string              `json:"action,omitempty"`
	SupersedesSHA256 string              `json:"supersedes_sha256,omitempty"`
	ReviewedAt       string              `json:"reviewed_at,omitempty"`
	SourceZero       *ReviewedSourceZero `json:"source_zero,omitempty"`
}

var decimalAmount = regexp.MustCompile(`^-?[0-9]{1,28}(\.[0-9]{1,10})?$`)
var supplementItem = regexp.MustCompile(`^[a-z][a-z0-9_]*$`)

// ImportReviewedSupplements 原子发布审核动作；显式修订或撤销保留旧记录，旧动作重放不覆盖当前头部。
func ImportReviewedSupplements(ctx context.Context, db *sql.DB, records []ReviewedSupplement) (int, error) {
	root, err := FinancialArchiveRoot(ctx, db)
	if err != nil {
		return 0, err
	}
	tx, err := db.BeginTx(ctx, nil)
	if err != nil {
		return 0, err
	}
	defer tx.Rollback()
	inserted := 0
	for _, r := range records {
		action := r.Action
		if action == "" {
			action = "publish"
		}
		if action != "publish" && action != "replace" && action != "revoke" {
			return 0, errors.New("unsupported supplement review action")
		}
		var reviewedAt any
		if r.ReviewedAt != "" {
			at, e := time.Parse(time.RFC3339Nano, r.ReviewedAt)
			if e != nil || at.After(time.Now()) {
				return 0, errors.New("invalid supplement review time")
			}
			reviewedAt = at
		}
		if action == "publish" && r.SupersedesSHA256 != "" {
			return 0, errors.New("initial supplement cannot supersede a review")
		}
		if action != "publish" {
			h, e := hex.DecodeString(r.SupersedesSHA256)
			if e != nil || len(h) != 32 || reviewedAt == nil {
				return 0, errors.New("replacement/revocation requires previous hash and review time")
			}
		}
		if !sixDigitCode.MatchString(r.Code) || !supplementItem.MatchString(r.Item) || !decimalAmount.MatchString(r.Value) || strings.TrimSpace(r.Reviewer) == "" || strings.TrimSpace(r.ReviewNote) == "" || r.PDFPage <= 0 {
			return 0, errors.New("invalid reviewed supplement")
		}
		if _, err := time.Parse("2006-01-02", r.Period); err != nil {
			return 0, err
		}
		hash, err := hex.DecodeString(r.PDFSHA256)
		if err != nil || len(hash) != 32 {
			return 0, errors.New("invalid PDF SHA256")
		}
		if r.Unit != "CNY" && r.Unit != "CNY/share" {
			return 0, errors.New("unsupported supplement unit")
		}
		if r.PeriodBasis != "instant" && r.PeriodBasis != "ytd" {
			return 0, errors.New("unsupported supplement period basis")
		}
		switch r.Scope {
		case "consolidated_note_component", "consolidated_statement", "finance_subsidiary", "convertible_security":
		default:
			return 0, errors.New("unsupported supplement scope")
		}
		var filingID int64
		err = tx.QueryRowContext(ctx, `SELECT f.filing_id FROM fundamental.filing f JOIN meta.artifact a ON a.artifact_id=f.artifact_id
   WHERE f.source='cninfo' AND f.source_filing_id=? AND f.provider_code=? AND f.sha256=? AND a.sha256=f.sha256
    AND f.announcement_time IS NOT NULL AND f.resolution_status='resolved' AND f.instrument_id IS NOT NULL
    AND (f.report_period=CAST(? AS DATE) OR (f.report_period IS NULL AND ?='finance_subsidiary'))`, r.AnnouncementID, r.Code, r.PDFSHA256, r.Period, r.Scope).Scan(&filingID)
		if err != nil {
			return 0, fmt.Errorf("supplement %s/%s/%s has no matching archived filing: %w", r.Code, r.Period, r.Item, err)
		}
		raw, err := json.Marshal(r)
		if err != nil {
			return 0, err
		}
		sum := sha256.Sum256(raw)
		sha := hex.EncodeToString(sum[:])
		// 已发布的旧动作重放也不重新激活被替代或撤销的记录。
		var exists bool
		if err = tx.QueryRowContext(ctx, `SELECT EXISTS(SELECT 1 FROM fundamental.supplement_review_history WHERE import_sha256=?)`, sha).Scan(&exists); err != nil {
			return 0, err
		}
		if exists {
			continue
		}
		if strings.HasPrefix(r.Item, "reviewed_source_zero_") && r.SourceZero == nil {
			return 0, errors.New("source zero binding required")
		}
		if r.SourceZero != nil && action != "revoke" {
			if _, err = sourceZeroEvidence(ctx, tx, r, filingID, time.Now()); err != nil {
				return 0, fmt.Errorf("source zero review: %w", err)
			}
			if err = verifySourceZeroPDF(ctx, tx, root, filingID); err != nil {
				return 0, fmt.Errorf("source zero PDF: %w", err)
			}
		}
		var previous, previousRecord string
		err = tx.QueryRowContext(ctx, `SELECT import_sha256,reviewed_record FROM fundamental.reviewed_supplement WHERE provider_code=? AND report_period=CAST(? AS DATE) AND item=? AND source_filing_id=?`, r.Code, r.Period, r.Item, filingID).Scan(&previous, &previousRecord)
		if err != nil && !errors.Is(err, sql.ErrNoRows) {
			return 0, err
		}
		if action == "publish" && err == nil {
			return 0, fmt.Errorf("conflicting reviewed supplement %s/%s/%s", r.Code, r.Period, r.Item)
		}
		if action != "publish" {
			if err != nil || previous != r.SupersedesSHA256 {
				return 0, errors.New("supplement predecessor is not the current review")
			}
			var prior ReviewedSupplement
			if err = json.Unmarshal([]byte(previousRecord), &prior); err != nil {
				return 0, err
			}
			if prior.ReviewedAt != "" {
				priorTime, e := time.Parse(time.RFC3339Nano, prior.ReviewedAt)
				if e != nil || reviewedAt.(time.Time).Before(priorTime) {
					return 0, errors.New("supplement review precedes predecessor")
				}
			}
			if action == "revoke" && (r.Value != prior.Value || r.Unit != prior.Unit || r.PeriodBasis != prior.PeriodBasis || r.Scope != prior.Scope || r.PDFSHA256 != prior.PDFSHA256 || r.PDFPage != prior.PDFPage) {
				return 0, errors.New("revocation must retain previous evidence and value")
			}
			if action == "revoke" && !sameSourceZero(r.SourceZero, prior.SourceZero) {
				return 0, errors.New("revocation must retain source zero binding")
			}
		}
		var predecessor any
		if r.SupersedesSHA256 != "" {
			predecessor = r.SupersedesSHA256
		}
		_, err = tx.ExecContext(ctx, `INSERT INTO fundamental.supplement_review_history VALUES (?, ?,CAST(? AS DATE),?,?,?,?,?,current_timestamp,?)`, sha, r.Code, r.Period, r.Item, filingID, action, predecessor, reviewedAt, string(raw))
		if err != nil {
			return 0, err
		}
		state := "active"
		if action == "revoke" {
			state = "revoked"
		}
		_, err = tx.ExecContext(ctx, `INSERT INTO fundamental.reviewed_supplement
 (provider_code,report_period,item,value,unit,period_basis,statement_scope,source_filing_id,pdf_sha256,pdf_page,reviewer,review_note,import_sha256,reviewed_record,review_state)
 VALUES (?,CAST(? AS DATE),?,CAST(? AS DECIMAL(38,10)),?,?,?,?,?,?,?,?,?,?,?)
 ON CONFLICT(provider_code,report_period,item,source_filing_id) DO UPDATE SET
 value=excluded.value,unit=excluded.unit,period_basis=excluded.period_basis,statement_scope=excluded.statement_scope,
 pdf_sha256=excluded.pdf_sha256,pdf_page=excluded.pdf_page,reviewer=excluded.reviewer,review_note=excluded.review_note,
 import_sha256=excluded.import_sha256,reviewed_record=excluded.reviewed_record,review_state=excluded.review_state`, r.Code, r.Period, r.Item, r.Value, r.Unit, r.PeriodBasis, r.Scope, filingID, r.PDFSHA256, r.PDFPage, r.Reviewer, r.ReviewNote, sha, string(raw), state)
		if err != nil {
			return 0, err
		}
		inserted++
	}
	if err = tx.Commit(); err != nil {
		return 0, err
	}
	return inserted, nil
}

// 仅在导入新的审核动作时核对原文。
func verifySourceZeroPDF(ctx context.Context, tx *sql.Tx, root string, filingID int64) error {
	var pdfPath, pdfHash string
	var pdfSize int64
	if err := tx.QueryRowContext(ctx, `SELECT p.local_path,p.sha256,p.content_length FROM fundamental.filing f
 JOIN meta.artifact p ON p.artifact_id=f.artifact_id WHERE f.filing_id=?`, filingID).Scan(&pdfPath, &pdfHash, &pdfSize); err != nil {
		return err
	}
	if filepath.IsAbs(pdfPath) || strings.HasPrefix(filepath.Clean(pdfPath), "..") {
		return fmt.Errorf("invalid PDF locator")
	}
	raw, err := os.ReadFile(filepath.Join(root, filepath.FromSlash(pdfPath)))
	if err != nil {
		return err
	}
	if int64(len(raw)) != pdfSize || fmt.Sprintf("%x", sha256.Sum256(raw)) != pdfHash || !strings.HasPrefix(string(raw), "%PDF-") {
		return fmt.Errorf("review PDF integrity failure")
	}
	return nil
}
