// Package futu 只读接入富途 REST 行情与财报。
package futu

import (
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"strconv"
	"strings"
	"time"
)

const (
	configPath = "config/futu.json"
	keyPath    = "config/futu.key"
)

func privateFile(path string) ([]byte, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil || !info.Mode().IsRegular() || info.Mode().Perm()&0077 != 0 {
		return nil, fmt.Errorf("%s 须为普通文件，请设置 chmod 600", path)
	}
	raw, err := io.ReadAll(io.LimitReader(f, 4097))
	if err != nil || len(raw) > 4096 {
		return nil, fmt.Errorf("%s 无法读取或超过 4 KiB", path)
	}
	return raw, nil
}

func sign(req *http.Request, body string) error {
	raw, err := privateFile(configPath)
	if err != nil {
		return err
	}
	var cfg struct {
		AppKey string `json:"app_key"`
	}
	if json.Unmarshal(raw, &cfg) != nil || cfg.AppKey == "" || strings.ContainsAny(cfg.AppKey, " \t\r\n") {
		return errors.New("请在 " + configPath + " 填写配对的 app_key ID")
	}
	raw, err = privateFile(keyPath)
	if err != nil {
		return err
	}
	block, rest := pem.Decode(raw)
	if block == nil || block.Type != "PRIVATE KEY" || len(strings.TrimSpace(string(rest))) != 0 {
		return errors.New(keyPath + " 应只包含一把 PKCS#8 PEM 私钥")
	}
	key, err := x509.ParsePKCS8PrivateKey(block.Bytes)
	private, ok := key.(ed25519.PrivateKey)
	if err != nil || !ok {
		return errors.New(keyPath + " 需要有效的 Ed25519 私钥")
	}
	ts := strconv.FormatInt(time.Now().UnixMilli(), 10)
	if body != "" {
		body = digest([]byte(body))
	}
	message := strings.Join([]string{ts, req.Method, req.URL.EscapedPath(), req.URL.RawQuery, body}, "\n")
	req.Header.Set("X-Api-Key", cfg.AppKey)
	req.Header.Set("X-Timestamp", ts)
	req.Header.Set("X-Nonce", rand.Text())
	req.Header.Set("Authorization", base64.StdEncoding.EncodeToString(ed25519.Sign(private, []byte(message))))
	return nil
}

// Permissions 仅返回授权、静态额度及港股证券档位，不输出 UID 或原始响应。
type Permissions struct {
	OpenAPIGranted *bool `json:"open_api_granted"`
	Quotas         struct {
		SubLimit          *uint `json:"sub_limit"`
		HistoryKlineLimit *uint `json:"history_kline_limit"`
	} `json:"quotas"`
	HKStockLevel string `json:"hk_stock_level"`
}

// QuotePermissions 使用本地 AppKey 签名，仅读取行情权限。
func QuotePermissions(ctx context.Context) (Permissions, error) {
	return permissions(ctx, http.DefaultTransport)
}

func permissions(ctx context.Context, transport http.RoundTripper) (Permissions, error) {
	raw, err := quote(ctx, transport, "permissions")
	if err != nil {
		return Permissions{}, err
	}
	var result struct {
		Data struct {
			Permissions
			Markets []struct {
				Market string `json:"market"`
				Items  []struct {
					Key   string `json:"key"`
					Level string `json:"level"`
				} `json:"items"`
			} `json:"markets"`
		} `json:"data"`
	}
	if json.Unmarshal(raw, &result) != nil {
		return Permissions{}, errors.New("富途权限响应无效")
	}
	p := result.Data.Permissions
	if p.OpenAPIGranted == nil {
		return Permissions{}, errors.New("富途未返回 OpenAPI 授权状态")
	}
	for _, market := range result.Data.Markets {
		if market.Market != "HK" {
			continue
		}
		for _, item := range market.Items {
			if item.Key != "hk_stock" {
				continue
			}
			switch item.Level {
			case "NONE", "LV1", "LV2", "LV3", "SF":
				p.HKStockLevel = item.Level
				return p, nil
			}
		}
	}
	return Permissions{}, errors.New("富途未返回可识别的港股证券行情权限")
}

func quote(ctx context.Context, transport http.RoundTripper, route string) ([]byte, error) {
	return quoteRequest(ctx, transport, route, "")
}

func quoteRequest(ctx context.Context, transport http.RoundTripper, route, body string) ([]byte, error) {
	method := http.MethodGet
	if body != "" {
		method = http.MethodPost
	}
	for attempt := 0; ; attempt++ {
		req, err := http.NewRequestWithContext(ctx, method, "https://webapi.futunn.com/api/v1.0/quote/"+route, strings.NewReader(body))
		if err != nil {
			return nil, err
		}
		if body != "" {
			req.Header.Set("Content-Type", "application/json")
		} else {
			req.Body = nil
		}
		if err := sign(req, body); err != nil {
			return nil, err
		}
		client := http.Client{
			Transport: transport, Timeout: 15 * time.Second,
			CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
		}
		resp, err := client.Do(req)
		if err != nil {
			if ctx.Err() != nil {
				return nil, ctx.Err()
			}
			return nil, errors.New("富途请求失败，请检查网络或超时")
		}

		const limit = 8 << 20
		raw, err := io.ReadAll(io.LimitReader(resp.Body, limit+1))
		resp.Body.Close()
		var envelope struct {
			Code *int `json:"ret_code"`
		}
		if err != nil || len(raw) > limit || json.Unmarshal(raw, &envelope) != nil || envelope.Code == nil {
			return nil, fmt.Errorf("富途 HTTP %d，响应无效", resp.StatusCode)
		}
		code := *envelope.Code
		if resp.StatusCode == 200 && code == 0 {
			return raw, nil
		}
		if (code != -11 && resp.StatusCode != 429) || attempt >= 3 {
			return nil, fmt.Errorf("富途 HTTP %d，ret_code=%d", resp.StatusCode, code)
		}
		delay, _ := strconv.Atoi(resp.Header.Get("Retry-After"))
		if delay > 120 {
			return nil, fmt.Errorf("富途限频，%d 秒后重试", delay)
		}
		select {
		case <-ctx.Done():
			return nil, ctx.Err()
		case <-time.After(time.Duration(max(delay, 2<<attempt)) * time.Second):
		}
	}
}
