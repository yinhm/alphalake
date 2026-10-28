package tdx

import (
	"context"
	"encoding/binary"
	"fmt"
	"io"
	"net"
	"slices"
	"strings"
	"testing"
	"time"

	tdxlib "github.com/injoyai/tdx"
	"github.com/injoyai/tdx/protocol"
)

func TestFinancialPoolIsIndependentAndBounded(t *testing.T) {
	c, err := DialDefault()
	if err != nil {
		t.Fatal(err)
	}
	defer c.Close()
	if !slices.Equal(c.financial.hosts, []string{"calc.tdx.com.cn:7709", "calc2.tdx.com.cn:7709"}) {
		t.Fatal(c.financial.hosts)
	}
	if c.timeout != 45*time.Second || c.financial.timeout != 15*time.Minute || financialFrameTimeout != 30*time.Second {
		t.Fatal("quote and full financial transfer budgets differ")
	}
	c.dial = func(context.Context, string) (*nodeSession, error) {
		t.Fatal("financial request used quote pool")
		return nil, nil
	}
	var dials []string
	c.financial.dial = func(ctx context.Context, host string) (*nodeSession, error) {
		deadline, ok := ctx.Deadline()
		if !ok || time.Until(deadline) <= nodeAttemptTimeout || time.Until(deadline) > financialNodeAttemptTimeout {
			t.Fatal("financial attempt inherited quote deadline", deadline)
		}
		dials = append(dials, host)
		return nil, fmt.Errorf("unavailable")
	}
	_, _, err = c.ProfessionalFinancialFileList(t.Context())
	if err == nil || !slices.Equal(dials, c.financial.hosts) || !strings.Contains(err.Error(), "2 distinct servers") {
		t.Fatal(err, dials)
	}
	c.Close()
	_, _, err = c.ProfessionalFinancialFileList(t.Context())
	if err == nil || !strings.Contains(err.Error(), "closed") || len(dials) != 2 {
		t.Fatal("closed parent allowed new financial request", err, dials)
	}
}

func TestQuoteAndFinancialRequestsUseSeparateConnections(t *testing.T) {
	quoteHost := reportTestServer(t, protocol.TypeCount, []byte{7, 0}, 0)
	manifest := []byte("gpcw20161231.zip,f1a3e5acd7c6a3102b137000fa5cf110,3510102\n")
	financialHost := reportTestServer(t, protocol.TypeBlockInfo, manifest, 0)
	c, err := DialHosts([]string{quoteHost})
	if err != nil {
		t.Fatal(err)
	}
	defer c.Close()
	c.financial.hosts = []string{financialHost}
	count, err := withNode(t.Context(), c, "count", func(sdk *tdxlib.Client) (*protocol.CountResp, error) {
		return sdk.GetCount(protocol.ExchangeSH)
	})
	if err != nil || count.Count != 7 {
		t.Fatal(count, err)
	}
	entries, _, err := c.ProfessionalFinancialFileList(t.Context())
	if err != nil || len(entries) != 1 || entries[0].Filename != "gpcw20161231.zip" {
		t.Fatal(entries, err)
	}
	if c.session == nil || c.financial.session == nil || c.session == c.financial.session {
		t.Fatal("quote and financial sessions were not independent")
	}
}

func reportTestServer(t *testing.T, responseType uint16, content []byte, delay time.Duration) string {
	t.Helper()
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { listener.Close() })
	go func() {
		conn, err := listener.Accept()
		if err != nil {
			return
		}
		defer conn.Close()
		for {
			header := make([]byte, 12)
			if _, err = io.ReadFull(conn, header); err != nil {
				return
			}
			length := int(binary.LittleEndian.Uint16(header[6:8])) - 2
			if length < 0 || length > 108 {
				t.Error("unexpected request length", length)
				return
			}
			if _, err = io.CopyN(io.Discard, conn, int64(length)); err != nil {
				return
			}
			kind := binary.LittleEndian.Uint16(header[10:12])
			if kind == protocol.TypeConnect {
				continue
			}
			if kind != responseType {
				t.Error("request reached wrong server", kind, responseType)
				return
			}
			body := append([]byte(nil), content...)
			if kind == protocol.TypeBlockInfo {
				body = append(binary.LittleEndian.AppendUint32(nil, uint32(len(content))), content...)
			}
			reply := make([]byte, 16)
			copy(reply, []byte{0xb1, 0xcb, 0x74, 0, 0x0c})
			copy(reply[5:9], header[1:5])
			binary.LittleEndian.PutUint16(reply[10:12], kind)
			binary.LittleEndian.PutUint16(reply[12:14], uint16(len(body)))
			binary.LittleEndian.PutUint16(reply[14:16], uint16(len(body)))
			time.Sleep(delay)
			if _, err = conn.Write(append(reply, body...)); err != nil {
				return
			}
		}
	}()
	return listener.Addr().String()
}
