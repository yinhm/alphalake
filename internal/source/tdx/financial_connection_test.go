package tdx

import (
	"bytes"
	"context"
	"crypto/md5"
	"encoding/binary"
	"encoding/hex"
	"fmt"
	"io"
	"net"
	"slices"
	"strings"
	"testing"
	"time"

	tdxlib "github.com/injoyai/tdx"
	"github.com/injoyai/tdx/protocol"
	"github.com/yinhm/alphalake/internal/source/tdx/financial"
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
	if c.timeout != 45*time.Second || c.financial.timeout != 15*time.Minute || financialFrameTimeout != 60*time.Second {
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
	for range 100 {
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
	}
	if c.session == nil || c.financial.session == nil || c.session == c.financial.session {
		t.Fatal("quote and financial sessions were not independent")
	}
}

func TestSDKFailedFrameClearsWaiter(t *testing.T) {
	for _, closed := range []bool{false, true} {
		host := reportTestServer(t, protocol.TypeCount, []byte{7, 0}, 50*time.Millisecond)
		c, err := DialHosts([]string{host})
		if err != nil {
			t.Fatal(err)
		}
		_, err = withNode(t.Context(), c, "failed-frame", func(sdk *tdxlib.Client) (*protocol.CountResp, error) {
			sdk.SetTimeout(10 * time.Millisecond)
			if closed {
				sdk.Close()
			}
			value, err := sdk.GetCount(protocol.ExchangeSH)
			if err == nil || sdk.Wait.IsWait("1") {
				t.Error("failed frame retained its waiter", closed, err)
			}
			return value, err
		})
		c.Close()
		if err == nil {
			t.Fatal("failed frame unexpectedly succeeded")
		}
	}
}

func TestSDKRegistersWaiterBeforeWriting(t *testing.T) {
	host := reportTestServer(t, protocol.TypeCount, []byte{7, 0}, 0)
	c, err := DialHosts([]string{host})
	if err != nil {
		t.Fatal(err)
	}
	defer c.Close()
	_, err = withNode(t.Context(), c, "early-response", func(sdk *tdxlib.Client) (*protocol.CountResp, error) {
		sdk.Event.OnWriteWith = func(frame []byte) ([]byte, error) {
			id := binary.LittleEndian.Uint32(frame[1:5])
			if !sdk.Wait.IsWait(fmt.Sprint(id)) {
				return nil, fmt.Errorf("request %d was written before its waiter existed", id)
			}
			return frame, nil
		}
		return sdk.GetCount(protocol.ExchangeSH)
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestFinancialSDKDownloadsAndVerifiesWholeFile(t *testing.T) {
	body := bytes.Repeat([]byte("verified transport bytes"), 3000)
	sum := md5.Sum(body)
	entry := financial.FileEntry{Filename: "gpcw20161231.zip", Size: int64(len(body)), MD5: hex.EncodeToString(sum[:])}
	host := reportTestServer(t, protocol.TypeBlockInfo, body, 0)
	c, err := DialHosts([]string{host})
	if err != nil {
		t.Fatal(err)
	}
	defer c.Close()
	got, err := c.ProfessionalFinancialPackage(t.Context(), entry)
	if err != nil || !bytes.Equal(got, body) {
		t.Fatal("SDK whole-file transfer differs", len(got), err)
	}
	entry.MD5 = strings.Repeat("0", 32)
	if _, err = c.ProfessionalFinancialPackage(t.Context(), entry); err == nil || !strings.Contains(err.Error(), "md5=") {
		t.Fatal("tampered manifest digest accepted", err)
	}
	entry.MD5 = hex.EncodeToString(sum[:])
	entry.Size++
	if _, err = c.ProfessionalFinancialPackage(t.Context(), entry); err == nil || !strings.Contains(err.Error(), "size=") {
		t.Fatal("truncated file accepted", err)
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
			payload := make([]byte, length)
			if _, err = io.ReadFull(conn, payload); err != nil {
				return
			}
			kind := binary.LittleEndian.Uint16(header[10:12])
			if kind == protocol.TypeConnect || kind == protocol.TypeHeart {
				continue
			}
			if kind != responseType {
				t.Error("request reached wrong server", kind, responseType)
				return
			}
			body := append([]byte(nil), content...)
			if kind == protocol.TypeBlockInfo {
				start, size := int(binary.LittleEndian.Uint32(payload[:4])), int(binary.LittleEndian.Uint32(payload[4:8]))
				if start >= len(content) {
					body = nil
				} else {
					body = content[start:min(start+size, len(content))]
				}
				body = append(binary.LittleEndian.AppendUint32(nil, uint32(len(body))), body...)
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
