// Package lixinger 只读访问理杏仁开放平台。原始 JSON 不改变单位、日期或业务口径。
package lixinger

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"regexp"
	"strings"
	"time"
)

const (
	configPath  = "config/lixinger.json"
	baseURL     = "https://open.lixinger.com/api/"
	maxResponse = 32 << 20
)

var (
	hkEndpoint = regexp.MustCompile(`^hk/(company|industry|index)(/[a-z0-9_-]+)*$`)
	ErrQuery   = errors.New("请指定理杏仁港股或汇率接口，参数须为不含 token 的 JSON 对象")
)

func readToken() (string, error) {
	f, err := os.Open(configPath)
	if err != nil {
		return "", fmt.Errorf("无法打开 %s: %w", configPath, err)
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil || !info.Mode().IsRegular() || info.Mode().Perm()&0077 != 0 {
		return "", errors.New(configPath + " 必须是仅当前用户可读写的普通文件，请设置 chmod 600")
	}
	var cfg struct {
		Token string `json:"token"`
	}
	const limit = 4096
	raw, err := io.ReadAll(io.LimitReader(f, limit+1))
	if err != nil || len(raw) > limit || json.Unmarshal(raw, &cfg) != nil || strings.TrimSpace(cfg.Token) == "" {
		return "", errors.New("请检查 " + configPath + " 的 JSON 格式和非空 token 字段")
	}
	return strings.TrimSpace(cfg.Token), nil
}

// Query 只向固定的官方 HTTPS 主机发送一次 POST。参数保留原始数字精度。
func Query(ctx context.Context, endpoint string, params []byte) (json.RawMessage, error) {
	return query(ctx, endpoint, params, http.DefaultTransport)
}

func query(ctx context.Context, endpoint string, params []byte, transport http.RoundTripper) (json.RawMessage, error) {
	if !hkEndpoint.MatchString(endpoint) && endpoint != "macro/currency-exchange-rate" {
		return nil, ErrQuery
	}
	var fields map[string]json.RawMessage
	if json.Unmarshal(params, &fields) != nil || fields == nil {
		return nil, ErrQuery
	}
	for key := range fields {
		if strings.EqualFold(key, "token") {
			return nil, ErrQuery
		}
	}
	token, err := readToken()
	if err != nil {
		return nil, err
	}
	fields["token"], _ = json.Marshal(token)
	body, err := json.Marshal(fields)
	if err != nil {
		return nil, ErrQuery
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, baseURL+endpoint, bytes.NewReader(body))
	if err != nil {
		return nil, ErrQuery
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("User-Agent", "AlphaLake/0.0")
	// 默认 Transport 自动声明并解压上游要求的 gzip，限额作用于解压后的响应。
	client := http.Client{
		Transport: transport,
		Timeout:   30 * time.Second,
		// 307/308 会把带 token 的 POST 请求体带到新地址。
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	resp, err := client.Do(req)
	if err != nil {
		if ctx.Err() != nil {
			return nil, ctx.Err()
		}
		return nil, errors.New("理杏仁请求失败，请检查网络或超时")
	}
	defer resp.Body.Close()
	// 不输出上游错误正文、响应头或重定向地址，避免回显凭据。
	switch resp.StatusCode {
	case http.StatusOK:
	case http.StatusUnauthorized, http.StatusForbidden:
		return nil, fmt.Errorf("理杏仁 HTTP %d，请检查 %s 及接口权限", resp.StatusCode, configPath)
	case http.StatusTooManyRequests:
		return nil, errors.New("理杏仁 HTTP 429，请检查额度或稍后重试")
	default:
		return nil, fmt.Errorf("理杏仁 HTTP %d", resp.StatusCode)
	}
	raw, err := io.ReadAll(io.LimitReader(resp.Body, maxResponse+1))
	if err != nil || len(raw) > maxResponse {
		return nil, errors.New("理杏仁响应读取失败或超过 32 MiB，请缩小查询范围")
	}
	var result struct {
		Code int             `json:"code"`
		Data json.RawMessage `json:"data"`
	}
	if json.Unmarshal(raw, &result) != nil {
		return nil, errors.New("理杏仁返回无效 JSON")
	}
	if result.Code != 1 {
		return nil, fmt.Errorf("理杏仁业务请求失败 (code=%d)，请检查参数、权限及额度", result.Code)
	}
	// no data 是空数组。缺字段和 null 不等于上游返回了零条记录。
	if len(result.Data) == 0 || result.Data[0] != '[' {
		return nil, errors.New("理杏仁响应缺少 data 数组")
	}
	if containsToken(raw, token) {
		return nil, errors.New("理杏仁响应含凭据，已拒绝输出")
	}
	return raw, nil
}

// 即使响应将凭据编码为 JSON 转义序列，也不允许进入标准输出或归档。
func containsToken(raw []byte, token string) bool {
	if bytes.Contains(raw, []byte(token)) {
		return true
	}
	if !bytes.ContainsRune(raw, '\\') {
		return false
	}
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	for {
		v, err := d.Token()
		if err != nil {
			return err != io.EOF
		}
		if s, ok := v.(string); ok && strings.Contains(s, token) {
			return true
		}
	}
}
