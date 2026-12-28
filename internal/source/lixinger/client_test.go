package lixinger

import (
	"bytes"
	"compress/gzip"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"strings"
	"testing"
)

const testToken = "fake-secret-for-tests"

func writeConfig(t *testing.T, content string, mode os.FileMode) {
	t.Helper()
	t.Chdir(t.TempDir())
	if err := os.Mkdir("config", 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(configPath, []byte(content), mode); err != nil {
		t.Fatal(err)
	}
	// 即使本机 umask 为 077，也能真实复现权限过宽。
	if err := os.Chmod(configPath, mode); err != nil {
		t.Fatal(err)
	}
}

type roundTripFunc func(*http.Request) (*http.Response, error)

func (f roundTripFunc) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func TestQueryGzipAndNativeValues(t *testing.T) {
	writeConfig(t, `{"token":"`+testToken+`"}`, 0600)
	const params = `{"stockCodes":["00700"],"date":"2025-12-31","metricsList":["q.ps.toi.t_o","q.ps.toi.t"]}`
	// 合成的不同量级和高精度小数，不能把 t 和 t_o 合并，也不能隐式转 float64。
	const raw = `{"code":1,"message":"success","data":[{"stockCode":"00700","q":{"ps":{"toi":{"t_o":9007199254740993,"t":5.000000000000001},"rade":{"t_o":0}}}}]}`
	s := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "POST" || r.Header.Get("Content-Type") != "application/json" || r.Header.Get("Accept-Encoding") != "gzip" {
			t.Error("expected JSON POST with gzip")
		}
		var input map[string]json.RawMessage
		if err := json.NewDecoder(r.Body).Decode(&input); err != nil || string(input["token"]) != `"`+testToken+`"` ||
			string(input["stockCodes"]) != `["00700"]` || len(input) != 4 {
			t.Error("unexpected request body")
		}
		w.Header().Set("Content-Encoding", "gzip")
		gz := gzip.NewWriter(w)
		_, _ = io.WriteString(gz, raw)
		_ = gz.Close()
	}))
	defer s.Close()
	local, err := url.Parse(s.URL)
	if err != nil {
		t.Fatal(err)
	}
	got, err := query(t.Context(), "hk/company/fs/non_financial", []byte(params), roundTripFunc(func(r *http.Request) (*http.Response, error) {
		if r.URL.String() != "https://open.lixinger.com/api/hk/company/fs/non_financial" || strings.Contains(r.Header.Get("User-Agent"), testToken) {
			t.Fatal("unexpected URL or headers")
		}
		r.URL.Host = local.Host
		return s.Client().Transport.RoundTrip(r)
	}))
	if err != nil || string(got) != raw {
		t.Fatalf("unexpected response, err=%v", err)
	}
}

func TestQueryRejectsUnsafeInputBeforeReadingConfig(t *testing.T) {
	t.Chdir(t.TempDir())
	for _, tc := range []struct{ path, params string }{
		{"https://example.org", "{}"}, {"hk/company/../token", "{}"}, {"hk/company?code=1", "{}"},
		{"hk/company%2f..", "{}"}, {"hk/index//other", "{}"}, {"cn/company", "{}"},
		{"hk/company", "null"}, {"hk/company", "[]"}, {"hk/company", "{}{}"},
		{"hk/company", `{"ToKen":"` + testToken + `"}`}, {"hk/company", `{"to\u006ben":"x"}`},
	} {
		if _, err := Query(t.Context(), tc.path, []byte(tc.params)); !errors.Is(err, ErrQuery) {
			t.Fatalf("expected parameter error, got %v", err)
		}
	}
	if _, err := Query(t.Context(), "hk/company", []byte("{}")); !errors.Is(err, os.ErrNotExist) {
		t.Fatal("missing config should fail without a request")
	}
}

func TestConfigErrorsStayPrivate(t *testing.T) {
	for _, tc := range []struct {
		content string
		mode    os.FileMode
	}{
		{`{"token":" "}`, 0600},
		{`{"token":"` + testToken + `"}`, 0644},
		{testToken, 0600},
		{`{"token":"` + testToken + `"}{}`, 0600},
	} {
		writeConfig(t, tc.content, tc.mode)
		if _, err := readToken(); err == nil || strings.Contains(err.Error(), testToken) {
			t.Fatal("bad credentials accepted or echoed")
		}
	}
}

func TestQueryResponseBoundary(t *testing.T) {
	writeConfig(t, `{"token":"`+testToken+`"}`, 0600)
	for _, tc := range []struct {
		name   string
		status int
		raw    string
		ok     bool
	}{
		{"no data", 200, `{"code":1,"message":"no data","data":[]}`, true},
		{"denied", 401, testToken, false},
		{"throttled", 429, testToken, false},
		{"temporary redirect", 307, testToken, false},
		{"permanent redirect", 308, testToken, false},
		{"provider error", 200, `{"code":0,"message":"` + testToken + `","data":[]}`, false},
		{"invalid JSON", 200, testToken, false},
		{"missing", 200, `{"code":1}`, false},
		{"null", 200, `{"code":1,"data":null}`, false},
		{"wrong shape", 200, `{"code":1,"data":{}}`, false},
		{"echo", 200, `{"code":1,"data":[{"token":"` + testToken + `"}]}`, false},
		{"escaped echo", 200, `{"code":1,"data":[],"note":"fake-\u0073ecret-for-tests"}`, false},
		{"transport", 0, "", false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			calls := 0
			tr := roundTripFunc(func(r *http.Request) (*http.Response, error) {
				calls++
				if tc.status == 0 {
					return nil, errors.New(testToken)
				}
				h := http.Header{"Location": []string{"https://example.org/" + testToken}}
				return &http.Response{StatusCode: tc.status, Body: io.NopCloser(strings.NewReader(tc.raw)), Header: h, Request: r}, nil
			})
			got, err := query(t.Context(), "macro/currency-exchange-rate", []byte("{}"), tr)
			if calls != 1 || (err == nil) != tc.ok {
				t.Fatal("unexpected retry, redirect or success status")
			}
			if tc.ok && !bytes.Equal(got, []byte(tc.raw)) {
				t.Fatal("empty array must be preserved")
			}
			if err != nil && (len(got) != 0 || strings.Contains(err.Error(), testToken)) {
				t.Fatal("failure returned response or leaked credentials")
			}
		})
	}
}
