package futu

import (
	"crypto/ed25519"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"io"
	"net/http"
	"os"
	"strconv"
	"strings"
	"testing"
	"time"
)

type roundTripFunc func(*http.Request) (*http.Response, error)

func (f roundTripFunc) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func credentials(t *testing.T) ed25519.PublicKey {
	t.Helper()
	t.Chdir(t.TempDir())
	if err := os.Mkdir("config", 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(configPath, []byte(`{"app_key":"test-id"}`), 0600); err != nil {
		t.Fatal(err)
	}
	pub, key, err := ed25519.GenerateKey(nil)
	if err != nil {
		t.Fatal(err)
	}
	der, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(keyPath, pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: der}), 0600); err != nil {
		t.Fatal(err)
	}
	return pub
}

func TestSignedPermissions(t *testing.T) {
	pub := credentials(t)
	before := time.Now().UnixMilli()
	p, err := permissions(t.Context(), roundTripFunc(func(r *http.Request) (*http.Response, error) {
		h := r.Header
		if r.Method != "GET" || r.URL.String() != "https://webapi.futunn.com/api/v1.0/quote/permissions" ||
			r.Body != nil || h.Get("X-Api-Key") != "test-id" || h.Get("X-Nonce") == "" {
			t.Fatal("unexpected permissions request")
		}
		ts := h.Get("X-Timestamp")
		if n, err := strconv.ParseInt(ts, 10, 64); err != nil || n < before || n > time.Now().UnixMilli() {
			t.Fatal("expected millisecond timestamp")
		}
		sig, err := base64.StdEncoding.DecodeString(h.Get("Authorization"))
		if err != nil || !ed25519.Verify(pub, []byte(ts+"\nGET\n/api/v1.0/quote/permissions\n\n"), sig) {
			t.Fatal("invalid signature")
		}
		const body = `{"ret_code":0,"data":{"uid":123456,"open_api_granted":false,"quotas":{"sub_limit":0},
			"markets":[{"market":"HK","items":[{"key":"hk_option","level":"LV2"},{"key":"hk_stock","level":"NONE"}]}]}}`
		return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(body))}, nil
	}))
	raw, _ := json.Marshal(p)
	if err != nil || string(raw) != `{"open_api_granted":false,"quotas":{"sub_limit":0,"history_kline_limit":null},"hk_stock_level":"NONE"}` {
		t.Fatalf("unexpected result %s, err=%v", raw, err)
	}
}

func TestRejectBadPermissions(t *testing.T) {
	credentials(t)
	for _, tc := range []struct {
		status int
		body   string
	}{
		{307, "test-id"}, {401, `{"ret_code":-12006,"ret_msg":"test-id"}`},
		{200, `{"ret_code":-12009,"ret_msg":"test-id"}`}, {200, `{"data":{}}`},
		{200, `{"ret_code":0,"data":{"open_api_granted":true,"markets":[]}}`},
	} {
		_, err := permissions(t.Context(), roundTripFunc(func(r *http.Request) (*http.Response, error) {
			if r.URL.Host != "webapi.futunn.com" {
				t.Fatal("redirect followed")
			}
			return &http.Response{StatusCode: tc.status, Header: http.Header{"Location": {"https://example.org/test-id"}}, Body: io.NopCloser(strings.NewReader(tc.body))}, nil
		}))
		if err == nil || strings.Contains(err.Error(), "test-id") {
			t.Fatal("expected sanitized error")
		}
	}
}

func TestRejectBadCredentials(t *testing.T) {
	credentials(t)
	for _, tc := range []struct {
		path string
		mode os.FileMode
		body string
	}{
		{keyPath, 0644, ""}, {keyPath, 0600, "test-id"}, {configPath, 0644, ""}, {configPath, 0600, `{"app_key":""}`},
	} {
		if err := os.Chmod(tc.path, tc.mode); err != nil {
			t.Fatal(err)
		}
		if tc.body != "" {
			if err := os.WriteFile(tc.path, []byte(tc.body), tc.mode); err != nil {
				t.Fatal(err)
			}
		}
		_, err := permissions(t.Context(), roundTripFunc(func(*http.Request) (*http.Response, error) {
			t.Fatal("unexpected request")
			return nil, nil
		}))
		if err == nil || !strings.Contains(err.Error(), tc.path) || strings.Contains(err.Error(), "test-id") {
			t.Fatalf("unexpected error %v", err)
		}
	}
}

func TestSignedSnapshot(t *testing.T) {
	pub := credentials(t)
	const body = `{"code_list":["HK.00700"]}`
	_, err := quoteRequest(t.Context(), roundTripFunc(func(r *http.Request) (*http.Response, error) {
		raw, e := io.ReadAll(r.Body)
		sig, err := base64.StdEncoding.DecodeString(r.Header.Get("Authorization"))
		if err != nil || e != nil || string(raw) != body || r.Method != "POST" || !ed25519.Verify(pub, []byte(r.Header.Get("X-Timestamp")+"\nPOST\n/api/v1.0/quote/snapshot\n\n"+digest(raw)), sig) {
			t.Fatal("invalid snapshot signature")
		}
		return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(`{"ret_code":0}`))}, nil
	}), "snapshot", body)
	if err != nil {
		t.Fatal(err)
	}
}
