package tdx

import (
	"context"
	"fmt"

	tdxlib "github.com/injoyai/tdx/v2"
	"github.com/injoyai/tdx/v2/protocol"
)

// Implement the existing narrow source interfaces, routing every network call
// through the same connection policy. No SDK client escapes this package.
type nodeRequests struct {
	owner         *Client
	ctx           context.Context
	klinePageSize uint16
}

func (c *Client) requests(ctx context.Context) nodeRequests {
	return nodeRequests{owner: c, ctx: ctx, klinePageSize: 800}
}
func (r nodeRequests) GetCodeAll(exchange protocol.Exchange) (*tdxlib.CodeResp, error) {
	return withNode(r.ctx, r.owner, "codes/"+exchange.String(), func(c *tdxlib.StConn) (*tdxlib.CodeResp, error) {
		v, e := c.GetCodeAll(exchange)
		if e == nil && (v == nil || len(v.List) == 0) {
			e = fmt.Errorf("empty code partition")
		}
		return v, e
	})
}
func (r nodeRequests) GetKlineDayAll(code string) (*protocol.KlineResp, error) {
	return withNode(r.ctx, r.owner, "daily/"+code, func(c *tdxlib.StConn) (*protocol.KlineResp, error) {
		return dailyResponse(standardDaily(c.GetKlineDayAll(code)))
	})
}
func (r nodeRequests) GetKlineDayUntil(code string, f func(*protocol.Kline) bool) (*protocol.KlineResp, error) {
	return withNode(r.ctx, r.owner, "daily-since/"+code, func(c *tdxlib.StConn) (*protocol.KlineResp, error) {
		v, err := klineDayUntil(r.ctx, c, code, r.klinePageSize, f)
		return dailyWindowResponse(v, err, f)
	})
}

func standardDaily(v *tdxlib.KlineResp, err error) (*protocol.KlineResp, error) {
	if err != nil {
		return nil, err
	}
	if v == nil || v.Count != len(v.List) || v.Category != protocol.TypeKlineDay {
		return nil, fmt.Errorf("invalid standard daily response")
	}
	return v.StandardResponse()
}

// An empty response is not proof of delisting or absent history. Route it
// through the existing three-node retry policy before reporting failure.
func dailyResponse(v *protocol.KlineResp, err error) (*protocol.KlineResp, error) {
	if err == nil && (v == nil || len(v.List) == 0) {
		err = fmt.Errorf("empty daily response")
	}
	return v, err
}

func dailyWindowResponse(v *protocol.KlineResp, err error, stop func(*protocol.Kline) bool) (*protocol.KlineResp, error) {
	if err == nil {
		if v != nil {
			for _, row := range v.List {
				if row != nil && !stop(row) {
					return v, nil
				}
			}
		}
		err = fmt.Errorf("empty daily interval")
	}
	return v, err
}
func (r nodeRequests) GetGbbq(code string) (*protocol.GbbqResp, error) {
	return withNode(r.ctx, r.owner, "gbbq/"+code, func(c *tdxlib.StConn) (*protocol.GbbqResp, error) { return c.GetGbbq(code) })
}
func (r nodeRequests) GetBlockData(file string) ([]*protocol.Block, error) {
	return withNode(r.ctx, r.owner, "block/"+file, func(c *tdxlib.StConn) ([]*protocol.Block, error) { return c.GetBlockData(file) })
}
func (r nodeRequests) GetBlockDataWithIndex(file string) ([]*protocol.Block, error) {
	return withNode(r.ctx, r.owner, "block-index/"+file, func(c *tdxlib.StConn) ([]*protocol.Block, error) { return c.GetBlockDataWithIndex(file) })
}
func (r nodeRequests) GetTdxHy() ([]*protocol.TdxHy, error) {
	return withNode(r.ctx, r.owner, "industry-assignments", func(c *tdxlib.StConn) ([]*protocol.TdxHy, error) { return c.GetTdxHy() })
}
func (r nodeRequests) GetZHBFiles() (map[string][]byte, error) {
	return withNode(r.ctx, r.owner, "zhb.zip", func(c *tdxlib.StConn) (map[string][]byte, error) { return c.GetZHBFiles() })
}
func (r nodeRequests) GetReportFile(file string) ([]byte, error) {
	return withNode(r.ctx, r.owner, "report/"+file, func(c *tdxlib.StConn) ([]byte, error) {
		v, e := c.GetReportFile(file)
		if e == nil && len(v) == 0 {
			e = fmt.Errorf("empty report file")
		}
		return v, e
	})
}
