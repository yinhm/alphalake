package tdx

import (
	"context"
	"fmt"
	"strings"
	"time"

	tdxlib "github.com/injoyai/tdx/v2"
	"github.com/injoyai/tdx/v2/protocol"
	"github.com/yinhm/alphalake/internal/domain"
)

var aShareExchanges = []protocol.Exchange{
	protocol.ExchangeSH,
	protocol.ExchangeSZ,
}

var tdxMarketZone = time.FixedZone("Asia/Shanghai", 8*60*60)

type codeListClient interface {
	GetCodeAll(exchange protocol.Exchange) (*tdxlib.CodeResp, error)
}

// InstrumentSnapshot returns the current TDX security master with independent
// exchange-partition completeness. One failed exchange no longer prevents valid
// partitions from being refreshed; only a complete partition may authorize
// temporal closes downstream.
func (c *Client) InstrumentSnapshot(ctx context.Context) (domain.InstrumentMasterSnapshot, error) {
	if c == nil {
		return domain.InstrumentMasterSnapshot{}, fmt.Errorf("TDX client is not initialized")
	}
	exchanges := aShareExchanges
	if domain.IncludesBSE(ctx) {
		exchanges = append(append([]protocol.Exchange{}, exchanges...), protocol.ExchangeBJ)
	}
	return loadInstrumentSnapshot(ctx, c.requests(ctx), exchanges, time.Now())
}

func loadInstrumentSnapshot(ctx context.Context, c codeListClient, exchanges []protocol.Exchange, observedAt time.Time) (domain.InstrumentMasterSnapshot, error) {
	if observedAt.IsZero() {
		return domain.InstrumentMasterSnapshot{}, fmt.Errorf("TDX security-master observation time is zero")
	}
	local := observedAt.In(tdxMarketZone)
	asOf := time.Date(local.Year(), local.Month(), local.Day(), 0, 0, 0, 0, time.UTC)
	snapshot := domain.InstrumentMasterSnapshot{Source: Provider, AsOfDate: asOf}
	usablePartitions := 0

	for _, exchange := range exchanges {
		if err := ctx.Err(); err != nil {
			return domain.InstrumentMasterSnapshot{}, err
		}
		partition := domain.InstrumentMasterPartition{
			Key: exchange.String(), ExchangeMIC: exchangeMIC(exchange), Complete: true,
		}
		resp, err := c.GetCodeAll(exchange)
		if err != nil {
			partition.Complete = false
			partition.Error = fmt.Sprintf("fetch TDX code list: %v", err)
			snapshot.Partitions = append(snapshot.Partitions, partition)
			continue
		}
		if resp == nil || len(resp.List) == 0 {
			partition.Complete = false
			partition.Error = "TDX code list is empty"
			snapshot.Partitions = append(snapshot.Partitions, partition)
			continue
		}

		var partitionErrors []string
		for _, item := range resp.List {
			if err := ctx.Err(); err != nil {
				return domain.InstrumentMasterSnapshot{}, err
			}
			if item.Instrument.Exchange != exchange {
				partition.Complete = false
				partitionErrors = append(partitionErrors, fmt.Sprintf("unexpected exchange for %s", item.Instrument))
				continue
			}
			symbol := exchange.String() + item.Instrument.Code
			key, err := NormalizeSymbol(symbol)
			if err != nil {
				partition.Complete = false
				partitionErrors = append(partitionErrors, fmt.Sprintf("normalize %q: %v", symbol, err))
				continue
			}
			observation := domain.InstrumentObservation{
				Instrument: domain.InstrumentRef{
					Type: classifyInstrument(symbol), ExchangeMIC: key.ExchangeMIC,
					Currency: "CNY", Name: item.Name,
				},
				Identifier: domain.Identifier{Provider: Provider, Type: "symbol", Value: key.ProviderSymbol},
			}
			partition.Observations = append(partition.Observations, observation)
			snapshot.Observations = append(snapshot.Observations, observation)
		}
		if len(partition.Observations) == 0 {
			partition.Complete = false
			partitionErrors = append(partitionErrors, "partition contains no usable instruments")
		}
		if len(partitionErrors) != 0 {
			partition.Error = strings.Join(partitionErrors, "; ")
		}
		if len(partition.Observations) != 0 {
			usablePartitions++
		}
		snapshot.Partitions = append(snapshot.Partitions, partition)
	}
	if usablePartitions == 0 || len(snapshot.Observations) == 0 {
		var failures []string
		for _, p := range snapshot.Partitions {
			if p.Error != "" {
				failures = append(failures, p.Key+": "+p.Error)
			}
		}
		return domain.InstrumentMasterSnapshot{}, fmt.Errorf("TDX security-master snapshot contains no usable partitions: %s", strings.Join(failures, "; "))
	}
	return snapshot, nil
}

func exchangeMIC(exchange protocol.Exchange) string {
	switch exchange {
	case protocol.ExchangeSH:
		return "XSHG"
	case protocol.ExchangeSZ:
		return "XSHE"
	case protocol.ExchangeBJ:
		return "XBSE"
	default:
		return ""
	}
}

func classifyInstrument(symbol string) domain.InstrumentType {
	// SZSE证券代码区间表(2024年12月修订)：03为权证/期权，07/08为
	// 申购及优先权；上游IsStock把全部sz0开头的证券都视为股票。
	// https://www.szse.cn/marketServices/technicalservice/doc/P020241212550140892927.pdf
	if len(symbol) == 8 && strings.EqualFold(symbol[:2], "sz") {
		switch symbol[2:4] {
		case "03", "07", "08":
			return domain.InstrumentUnknown
		}
	}
	switch {
	case protocol.IsETF(symbol):
		// SDK v2 groups REITs with ETFs. Use the exchange allocations in ADR 001.
		code := strings.ToLower(symbol)
		if (code >= "sh508000" && code <= "sh508099") || (code >= "sh508600" && code <= "sh508799") ||
			(code >= "sz180101" && code <= "sz180999") || (code >= "sz181001" && code <= "sz181999") {
			return domain.InstrumentFund
		}
		return domain.InstrumentETF
	case protocol.IsConvertibleBond(symbol):
		return domain.InstrumentBond
	case protocol.IsStock(symbol):
		return domain.InstrumentEquity
	case protocol.IsIndex(symbol):
		return domain.InstrumentIndex
	default:
		return domain.InstrumentUnknown
	}
}
