//go:build full

package tdx

import (
	"testing"
	"time"

	"github.com/injoyai/tdx/v2/protocol"
)

func TestFinancialFrameCanExceedQuoteTimeout(t *testing.T) {
	manifest := []byte("gpcw20161231.zip,f1a3e5acd7c6a3102b137000fa5cf110,3510102\n")
	for _, financial := range []bool{false, true} {
		host := reportTestServer(t, protocol.TypeBlockInfo, manifest, 5100*time.Millisecond)
		c, err := DialHosts([]string{host})
		if err != nil {
			t.Fatal(err)
		}
		if financial {
			entries, _, err := c.ProfessionalFinancialFileList(t.Context())
			if err != nil || len(entries) != 1 {
				t.Error("valid slow financial frame rejected", entries, err)
			}
		} else if _, err = c.requests(t.Context()).GetReportFile(ProfessionalFinancialListLocator); err == nil {
			t.Error("quote timeout negative control unexpectedly succeeded")
		}
		c.Close()
	}
}

func TestFinancialFrameCanExceedThirtySeconds(t *testing.T) {
	manifest := []byte("gpcw20170630.zip,b9d8508f947b963a8b9f3ff0d1b8d4cb,3070002\n")
	host := reportTestServer(t, protocol.TypeBlockInfo, manifest, 31*time.Second)
	c, err := DialHosts([]string{host})
	if err != nil {
		t.Fatal(err)
	}
	defer c.Close()
	entries, _, err := c.ProfessionalFinancialFileList(t.Context())
	if err != nil || len(entries) != 1 || entries[0].Filename != "gpcw20170630.zip" {
		t.Fatal("valid financial frame exceeded the old thirty-second budget", entries, err)
	}
}
