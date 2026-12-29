package main

import (
	"errors"
	"os"
	"strings"
	"testing"
)

func TestFutuCommand(t *testing.T) {
	t.Chdir(t.TempDir())
	for _, tc := range []struct {
		args []string
		want error
	}{
		{[]string{"futu"}, errUsage},
		{[]string{"futu", "--help"}, errHelp},
		{[]string{"futu", "trade"}, errUsage},
		{[]string{"futu", "quota"}, os.ErrNotExist},
		{[]string{"futu", "sync-hk", "test.db", "2026-12-28"}, os.ErrNotExist},
		{[]string{"futu", "sync-hk", "test.db", "2026-12-28", "HK.00001"}, errUsage},
		{[]string{"futu", "permissions", "--key=sentinel"}, errUsage},
		{[]string{"futu", "permissions"}, os.ErrNotExist},
	} {
		handled, err := runExtendedCommand(t.Context(), tc.args)
		if !handled || !errors.Is(err, tc.want) || strings.Contains(err.Error(), "sentinel") {
			t.Fatal("unexpected futu command handling")
		}
	}
}
