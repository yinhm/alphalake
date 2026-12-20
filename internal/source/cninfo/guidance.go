package cninfo

import (
	"fmt"
	"regexp"
	"strings"

	"github.com/yinhm/alphalake/internal/domain"
)

const GuidanceClassifierVersion = "cninfo-guidance-v4"

// 公告编号和发布日期可能在经营年度之前，例如“临2026-02：2025年年度业绩预告”。
var guidanceYear = regexp.MustCompile(`(?:^|[^0-9])((?:19|20)[0-9]{2})年`)

// GuidanceTitle classifies disclosure type separately from periodic PIT anchors.
func GuidanceTitle(title string) (kind, start, end, basis string) {
	title = cleanTitle(title)
	if containsAny(title, "说明会", "提示性公告", "摘要", "取消", "进展", "回复", "问询函", "监管工作函") {
		return "other", "", "", "unknown"
	}
	kind = "other"
	if containsAny(title, "业绩预告", "业绩预增", "业绩预减", "业绩预盈", "业绩预亏") {
		kind = "forecast"
	}
	if strings.Contains(title, "业绩快报") {
		kind = "preliminary"
	}
	if kind == "other" {
		return kind, "", "", "unknown"
	}
	years := guidanceYear.FindAllStringSubmatch(title, -1)
	var year int
	if len(years) == 0 || strings.Contains(title, "前三年度") {
		return kind, "", "", "unknown"
	}
	for _, match := range years[1:] {
		if match[1] != years[0][1] {
			return kind, "", "", "unknown"
		}
	}
	fmt.Sscan(years[0][1], &year)
	switch {
	case strings.Contains(title, "前三季度"):
		return kind, fmt.Sprintf("%d-01-01", year), fmt.Sprintf("%d-09-30", year), "ytd"
	case containsAny(title, "半年度", "上半年"):
		return kind, fmt.Sprintf("%d-01-01", year), fmt.Sprintf("%d-06-30", year), "ytd"
	case strings.Contains(title, "第一季度"):
		return kind, fmt.Sprintf("%d-01-01", year), fmt.Sprintf("%d-03-31", year), "ytd"
	case containsAny(title, "第二季度", "二季度"):
		end = fmt.Sprintf("%d-06-30", year)
	case containsAny(title, "第三季度", "三季度"):
		end = fmt.Sprintf("%d-09-30", year)
	case containsAny(title, "第四季度", "四季度"):
		end = fmt.Sprintf("%d-12-31", year)
	case strings.Contains(title, "年度") || strings.Contains(title, "全年"):
		return kind, fmt.Sprintf("%d-01-01", year), fmt.Sprintf("%d-12-31", year), "fiscal_year"
	}
	if end != "" {
		start, basis = domain.GuidanceOperatingPeriod(title, end)
		return kind, start, end, basis
	}
	// Explicit month ranges are accepted; an ambiguous “三季度” is not guessed.
	for _, date := range []string{fmt.Sprintf("%d-03-31", year), fmt.Sprintf("%d-06-30", year), fmt.Sprintf("%d-09-30", year), fmt.Sprintf("%d-12-31", year)} {
		start, basis = domain.GuidanceOperatingPeriod(title, date)
		if basis != "unknown" {
			return kind, start, date, basis
		}
	}
	return kind, "", "", "unknown"
}
