package futu

import (
	"bytes"
	"compress/gzip"
	"context"
	"crypto/sha256"
	_ "embed"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"time"
)

//go:embed hk100.txt
var selection string

const MembershipDate = "2026-12-29"
const MembershipSHA = "4a95d9588d648ba20d11e2c54e0923c29d8165e92cb72b83d11da579988304d6"
const MembershipFile = "sse/southbound-4a95d9588d648ba2.json"
const Since = "2016-01-01"

type Stock struct{ Code, Name, Sector string }

// Universe freezes eligibility at selection, not at every subsequent trade date.
func Universe(root string) ([]Stock, error) {
	eligible, err := eligibleStocks(root)
	if err != nil {
		return nil, err
	}
	return selectStocks(selection, eligible)
}

// Portfolio-only additions are verified against the same signed-off membership file.
const PortfolioSector = "组合增补"

func PriceUniverse(root string) ([]Stock, error) {
	eligible, err := eligibleStocks(root)
	if err != nil {
		return nil, err
	}
	stocks, err := selectStocks(selection, eligible)
	if err != nil {
		return nil, err
	}
	for _, code := range []string{"00668", "02400", "09658"} {
		if eligible[code] == "" {
			return nil, fmt.Errorf("港股组合增补不合格或重复 %s", code)
		}
		stocks = append(stocks, Stock{code, eligible[code], PortfolioSector})
		delete(eligible, code)
	}
	return stocks, nil
}

func eligibleStocks(root string) (map[string]string, error) {
	raw, err := os.ReadFile(filepath.Join(root, MembershipFile))
	if err != nil {
		return nil, err
	}
	if digest(raw) != MembershipSHA {
		return nil, errors.New("港股通样本基准名单摘要不符")
	}
	var list struct {
		Result []struct {
			Code    string `json:"SECURITY_CODE"`
			Kind    string `json:"SECURITY_TYPE"`
			Trade   string `json:"TRADE_FLAG"`
			Day     string `json:"UPDATE_DATE"`
			Name    string `json:"ABBR_CN"`
			English string `json:"ABBR_EN"`
		}
	}
	if err = json.Unmarshal(raw, &list); err != nil {
		return nil, err
	}
	eligible := map[string]string{}
	for _, r := range list.Result {
		if r.Day == MembershipDate && r.Kind == "股票" && r.Trade == "1" {
			name := strings.TrimSpace(r.Name)
			if name == "" {
				name = strings.TrimSpace(r.English)
			}
			eligible[r.Code] = name
		}
	}
	return eligible, nil
}

func selectStocks(groups string, eligible map[string]string) ([]Stock, error) {
	var stocks []Stock
	codeRE := regexp.MustCompile(`^[0-9]{5}$`)
	for line := range strings.Lines(groups) {
		cols := strings.Fields(line)
		if len(cols) != 11 {
			return nil, errors.New("每个研究组须固定十只港股")
		}
		for _, code := range cols[1:] {
			if !codeRE.MatchString(code) || eligible[code] == "" {
				return nil, fmt.Errorf("港股通不合格或重复代码 %q", code)
			}
			stocks = append(stocks, Stock{code, eligible[code], cols[0]})
			delete(eligible, code)
		}
	}
	if len(stocks) != 100 {
		return nil, errors.New("港股追踪范围须恰为100只")
	}
	return stocks, nil
}

type Quota struct {
	Total, Used, Reserved, Available *int
	Pool                             string
}

func HistoryQuota(ctx context.Context) (Quota, error) {
	raw, err := quote(ctx, http.DefaultTransport, "quotas/history-kline?pool=standard&limit=1")
	if err != nil {
		return Quota{}, err
	}
	var r struct{ Data Quota }
	if json.Unmarshal(raw, &r) != nil {
		return Quota{}, errors.New("富途额度响应无效")
	}
	q := r.Data
	if q.Pool != "standard" || q.Available == nil || q.Total == nil || q.Used == nil || q.Reserved == nil || *q.Used < 0 || *q.Reserved < 0 || *q.Total < 0 || *q.Available != max(0, *q.Total-*q.Used-*q.Reserved) {
		return Quota{}, errors.New("富途未返回有效历史日线额度")
	}
	return q, nil
}

type Page struct {
	Code, Kind, SHA256, RequestSHA256 string
	Retrieved                         time.Time
	Size                              int
}

func digest(data []byte) string { return fmt.Sprintf("%x", sha256.Sum256(data)) }
func (p Page) File() string {
	symbol, length := "HK."+p.Code, 16
	if p.Kind == "dividends" {
		symbol, length = p.Code, 12
	}
	return filepath.Join("futu", symbol+"-"+p.Kind+"-"+p.SHA256[:length]+".json.gz")
}

// Read checks an archived page before replay, migration or source export.
func (p Page) Read(root string) ([]byte, error) {
	if len(p.SHA256) != 64 || strings.ContainsAny(p.Code+p.Kind+p.SHA256, "/\\") {
		return nil, errors.New("invalid archive locator")
	}
	f, err := os.Open(filepath.Join(root, p.File()))
	if err != nil {
		return nil, err
	}
	defer f.Close()
	z, err := gzip.NewReader(f)
	if err != nil {
		return nil, err
	}
	defer z.Close()
	raw, err := io.ReadAll(io.LimitReader(z, 8<<20+1))
	if err != nil || len(raw) != p.Size || digest(raw) != p.SHA256 {
		return nil, errors.New("富途归档校验失败")
	}
	return raw, nil
}

func writeFile(path string, data []byte) error {
	f, err := os.CreateTemp(filepath.Dir(path), ".download-")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	_, err = f.Write(data)
	if e := f.Close(); err == nil {
		err = e
	}
	if err != nil {
		return err
	}
	return os.Rename(f.Name(), path)
}

type response struct {
	Code *int `json:"ret_code"`
	Data struct {
		Bars    json.RawMessage `json:"kline_list"`
		Actions json.RawMessage `json:"rehabs"`
		Reports []struct {
			Year int `json:"fiscal_year"`
		} `json:"report_list"`
	}
	Pagination struct {
		More  *bool  `json:"has_more"`
		Token string `json:"next_page_token"`
		Key   string `json:"next_key"`
	}
}

// Walk the same requests online and offline, including the exact page cursors.
func walk(s Stock, start, end string, pricesOnly bool, read func(kind, path string) ([]byte, error)) error {
	for _, kind := range []string{"daily", "rehab", "income", "balance", "cashflow"} {
		if start == "" && (kind == "daily" || kind == "rehab") {
			continue
		}
		if pricesOnly && kind == "income" {
			break
		}
		route := "HK." + s.Code + "/"
		params := url.Values{}
		switch kind {
		case "daily":
			route += "history-kline"
			params = url.Values{"start": {start}, "end": {end}, "ktype": {"2"}, "autype": {"0"}}
		case "rehab":
			route += "corporate-actions/rehab"
		default:
			route += "financials/statements"
			params = url.Values{"financial_type": {"11"}, "limit": {"50"}, "statement_type": {map[string]string{"income": "1", "balance": "2", "cashflow": "3"}[kind]}}
		}
		for n := 0; ; n++ {
			if n >= 12 {
				return errors.New("富途分页超过上限")
			}
			path := route
			if len(params) > 0 {
				path += "?" + params.Encode()
			}
			raw, err := read(kind, path)
			if err != nil {
				return fmt.Errorf("%s: %w", kind, err)
			}
			var r response
			if err = json.Unmarshal(raw, &r); err != nil {
				return err
			}
			valid := len(r.Data.Reports) > 0
			switch kind {
			case "daily":
				valid = len(r.Data.Bars) > 0 && r.Data.Bars[0] == '['
			case "rehab":
				valid = len(r.Data.Actions) > 0 && r.Data.Actions[0] == '['
			}
			if r.Code == nil || *r.Code != 0 || !valid {
				return fmt.Errorf("%s 响应缺记录集", kind)
			}
			if kind == "rehab" {
				break
			}
			if r.Pagination.More == nil {
				return fmt.Errorf("%s 缺分页状态", kind)
			}
			if !*r.Pagination.More {
				break
			}
			param, next := "page_token", r.Pagination.Token
			if kind != "daily" {
				if r.Data.Reports[len(r.Data.Reports)-1].Year <= 2015 {
					break
				}
				param, next = "next_key", r.Pagination.Key
			}
			if next == "" || next == params.Get(param) {
				return errors.New("富途分页游标无效")
			}
			params.Set(param, next)
		}
	}
	return nil
}

func fetchPage(ctx context.Context, root, code, kind, path string) (Page, []byte, error) {
	raw, err := quote(ctx, http.DefaultTransport, path)
	if err != nil {
		return Page{}, nil, err
	}
	return archivePage(root, code, kind, path, raw)
}
func archivePage(root, code, kind, path string, raw []byte) (Page, []byte, error) {
	var err error
	p := Page{code, kind, digest(raw), digest([]byte(path)), time.Now().UTC(), len(raw)}
	var b bytes.Buffer
	z := gzip.NewWriter(&b)
	if _, err = z.Write(raw); err != nil {
		return Page{}, nil, err
	}
	if err = z.Close(); err != nil {
		return Page{}, nil, err
	}
	path = filepath.Join(root, p.File())
	if _, err = os.Stat(path); err == nil {
		_, err = p.Read(root)
		if err != nil {
			return Page{}, nil, err
		}
	} else if !os.IsNotExist(err) {
		return Page{}, nil, err
	} else if err = writeFile(path, b.Bytes()); err != nil {
		return Page{}, nil, err
	}
	return p, raw, nil
}

func fetch(ctx context.Context, root string, s Stock, start, end string, pricesOnly bool, tick <-chan time.Time) ([]Page, error) {
	var pages []Page
	err := walk(s, start, end, pricesOnly, func(kind, path string) ([]byte, error) {
		if strings.Contains(path, "/financials/") {
			select {
			case <-ctx.Done():
				return nil, ctx.Err()
			case <-tick:
			}
		}
		p, raw, err := fetchPage(ctx, root, s.Code, kind, path)
		if err != nil {
			return nil, err
		}
		pages = append(pages, p)

		return raw, nil
	})
	return pages, err
}

func (b Batch) StartFor(s Stock) string {
	if b.PricesOnly && (b.Backfill[s.Code] || s.Sector == PortfolioSector && b.Bootstrap) {
		return Since
	}
	return b.Start
}

func (b Batch) Replay(root string, s Stock, consume func(Page, []byte) error) error {
	pages := b.Pages[s.Code]
	err := walk(s, b.StartFor(s), b.End, b.PricesOnly, func(kind, path string) ([]byte, error) {
		if len(pages) == 0 {
			return nil, errors.New("缺少响应页")
		}
		p := pages[0]
		pages = pages[1:]
		if p.Code != s.Code || p.Kind != kind || p.RequestSHA256 != digest([]byte(path)) || p.Retrieved.IsZero() || len(p.SHA256) != 64 || strings.ContainsAny(p.SHA256, "/\\") {
			return nil, errors.New("响应与请求不匹配")
		}
		raw, err := p.Read(root)
		if err != nil {
			return nil, err
		}
		return raw, consume(p, raw)
	})
	if err != nil {
		return err
	}
	if len(pages) != 0 {
		return errors.New("响应页多于请求")
	}
	return nil
}

type Batch struct {
	Scope         string          `json:",omitempty"`
	Backfill      map[string]bool `json:",omitempty"`
	Bootstrap     bool            `json:",omitempty"`
	PricesOnly    bool            `json:",omitempty"`
	Start, End    string
	Before, After Quota
	Pages         map[string][]Page
}

func (q Quota) check(pending int) error {
	if q.Available == nil || *q.Available < pending {
		return fmt.Errorf("保守额度不足，待取 %d 只", pending)
	}
	return nil
}

func Acquire(ctx context.Context, root, start, end string, stocks []Stock, pricesOnly, bootstrap bool, additions map[string]bool, scope string, log io.Writer) (Batch, error) {
	var err error
	for _, d := range []string{start, end} {
		if _, err = time.Parse(time.DateOnly, d); err != nil {
			return Batch{}, err
		}
	}
	// 香港时间17点（UTC 09:00）之后才允许采当日日线。
	if start < Since || end < start || end > time.Now().UTC().Add(-9*time.Hour).Format(time.DateOnly) {
		return Batch{}, errors.New("需指定2016年以来已收盘的港股日期（香港时间17点后可取当日）")
	}
	dir := filepath.Join(root, "derived", "hk-tracking")
	if pricesOnly {
		dir = filepath.Join(dir, "prices", scope)
	}
	for _, d := range []string{dir, filepath.Join(root, "futu")} {
		if err = os.MkdirAll(d, 0700); err != nil {
			return Batch{}, err
		}
	}
	file := filepath.Join(dir, start+"_"+end+".json")
	batch := Batch{Scope: scope, Bootstrap: bootstrap, PricesOnly: pricesOnly, Start: start, End: end, Pages: make(map[string][]Page)}
	raw, err := os.ReadFile(file)
	if err == nil {
		if json.Unmarshal(raw, &batch) != nil || (bootstrap && !batch.Bootstrap) || batch.Scope != scope || batch.PricesOnly != pricesOnly || batch.Start != start || batch.End != end || batch.Pages == nil {
			return Batch{}, errors.New("港股采集收据不匹配")
		}
	} else if !os.IsNotExist(err) {
		return Batch{}, err
	}
	if len(additions) > 0 {
		if batch.Backfill == nil {
			batch.Backfill = map[string]bool{}
		}
		for code := range additions {
			batch.Backfill[code] = true
		}
	}
	jobs := make(chan Stock, len(stocks))
	for _, s := range stocks {
		if len(batch.Pages[s.Code]) == 0 {
			jobs <- s
		}
	}
	close(jobs)
	pending := len(jobs)
	if len(batch.Pages)+pending > len(stocks) {
		return Batch{}, errors.New("收据含无效或范围外股票")
	}
	if pending == 0 && batch.After.Available != nil {
		return batch, nil
	}
	q, err := HistoryQuota(ctx)
	if err != nil {
		return Batch{}, err
	}
	if err = q.check(pending); err != nil {
		return Batch{}, err
	}
	batch.After = Quota{}
	if batch.Before.Available == nil {
		batch.Before = q
	}
	type result struct {
		code string
		p    []Page
		err  error
	}
	results := make(chan result, pending)
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	// 财报三个端点共享限频；并发只用于等待日线及公司行动。
	tick := time.NewTicker(1100 * time.Millisecond)
	defer tick.Stop()
	for range min(4, pending) {
		go func() {
			for s := range jobs {
				p, e := fetch(ctx, root, s, batch.StartFor(s), end, pricesOnly, tick.C)
				results <- result{s.Code, p, e}
			}
		}()
	}
	save := func() error {
		b, e := json.MarshalIndent(batch, "", " ")
		if e != nil {
			return e
		}
		return writeFile(file, b)
	}
	for range pending {
		r := <-results
		if r.err != nil {
			fmt.Fprintf(log, "HK.%s %v\n", r.code, r.err)
			continue
		}
		batch.Pages[r.code] = r.p
		if err = save(); err != nil {
			return Batch{}, err
		}
		fmt.Fprintf(log, "HK.%s %d/%d\n", r.code, len(batch.Pages), len(stocks))
	}
	batch.After, err = HistoryQuota(ctx)
	if err != nil {
		return Batch{}, err
	}
	if err = save(); err != nil {
		return Batch{}, err
	}
	if len(batch.Pages) != len(stocks) {
		return Batch{}, fmt.Errorf("仅完成 %d/%d，按原日期重试", len(batch.Pages), len(stocks))
	}
	return batch, nil
}

// DecimalPayload keeps the provider's original decimal tokens. DuckDB's JSON
// number -> DECIMAL cast goes through DOUBLE even for exact two-place amounts.
func DecimalPayload(raw []byte, kind string) (string, error) {
	var envelope struct{ Data map[string]json.RawMessage }
	if err := json.Unmarshal(raw, &envelope); err != nil {
		return "", err
	}
	key := "report_list"
	if kind == "rehab" {
		key = "rehabs"
	}
	var records []map[string]any
	dec := json.NewDecoder(bytes.NewReader(envelope.Data[key]))
	dec.UseNumber()
	if err := dec.Decode(&records); err != nil {
		return "", err
	}
	stringify := func(row map[string]any, field string) error {
		v, ok := row[field]
		if ok && v == nil {
			return nil
		}
		n, ok := v.(json.Number)
		if !ok {
			return fmt.Errorf("无效富途金额 %s", field)
		}
		row[field] = n.String()
		return nil
	}
	for _, r := range records {
		if kind == "rehab" {
			// Strict decoding needs explicit nulls for terms absent from this event.
			for _, key := range []string{"special_dividend", "allotment_price", "bonus_base", "bonus_ert", "transfer_base", "transfer_ert", "allot_base", "allot_ert", "split_base", "split_ert", "join_base", "join_ert"} {
				if _, ok := r[key]; !ok {
					r[key] = nil
				}
			}
			for _, key := range []string{"per_cash_div", "special_dividend", "allotment_price"} {
				if err := stringify(r, key); err != nil {
					return "", err
				}
			}
			continue
		}
		items, ok := r["item_list"].([]any)
		if !ok || len(items) == 0 {
			return "", errors.New("财报未返回项目")
		}
		for _, item := range items {
			row, ok := item.(map[string]any)
			if !ok {
				return "", errors.New("财报项目格式错误")
			}
			if err := stringify(row, "data"); err != nil {
				return "", err
			}
		}
	}
	data, err := json.Marshal(records)
	return string(data), err
}

// Fundamentals reuses the fixed list's archived statements. Only portfolio additions
// need a separate statement fetch. A single snapshot covers both lists.
func Fundamentals(ctx context.Context, root string, stocks []Stock) ([]Page, map[string]int64, error) {
	codes := make([]string, 0, len(stocks))
	for _, s := range stocks {
		codes = append(codes, "HK."+s.Code)
	}
	body, _ := json.Marshal(map[string][]string{"code_list": codes})
	raw, err := quoteRequest(ctx, http.DefaultTransport, "snapshot", string(body))
	if err != nil {
		return nil, nil, err
	}
	var snapshot struct {
		Data struct {
			Rows []struct {
				Code   string
				Shares *int64 `json:"issued_shares"`
			} `json:"snapshot_list"`
		}
	}
	if err = json.Unmarshal(raw, &snapshot); err != nil {
		return nil, nil, err
	}
	shares := map[string]int64{}
	for _, r := range snapshot.Data.Rows {
		if _, ok := shares[r.Code]; ok {
			return nil, nil, errors.New("重复股本快照")
		}
		shares[r.Code] = 0
		if r.Shares != nil && *r.Shares > 0 {
			shares[r.Code] = *r.Shares
		}
	}
	if len(shares) != len(codes) {
		return nil, nil, errors.New("快照范围不一致")
	}
	for _, code := range codes {
		if _, ok := shares[code]; !ok {
			return nil, nil, errors.New("快照证券不匹配")
		}
	}
	p, _, err := archivePage(root, "tracking", "snapshot", string(body), raw)
	if err != nil {
		return nil, nil, err
	}
	pages := []Page{p}
	tick := time.NewTicker(1100 * time.Millisecond)
	defer tick.Stop()
	for _, s := range stocks {
		if s.Sector == PortfolioSector {
			more, e := fetch(ctx, root, s, "", "", false, tick.C)
			if e != nil {
				return nil, nil, fmt.Errorf("HK.%s: %w", s.Code, e)
			}
			pages = append(pages, more...)
		}
	}
	return pages, shares, nil
}
