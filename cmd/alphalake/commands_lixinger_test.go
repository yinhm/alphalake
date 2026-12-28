package main

import (
	"bytes"
	"errors"
	"os"
	"strings"
	"testing"
)

func TestLixingerCommandDoesNotLeakOrReadRealConfig(t *testing.T) {
	t.Chdir(t.TempDir())
	for _, tc := range []struct {
		args []string
		want error
	}{
		{nil, errUsage}, {[]string{"hk/company", "--help"}, errHelp},
		{[]string{"hk/company", "--token=sentinel"}, errUsage},
		{[]string{"hk/company", "--params", `{"token":"sentinel"}`}, errUsage},
		{[]string{"hk/company", "--params", "{}", "sentinel"}, errUsage},
		{[]string{"hk/company", "--params", `{"stockCodes":["00700"]}`}, os.ErrNotExist},
	} {
		var out bytes.Buffer
		err := runLixinger(t.Context(), tc.args, &out)
		if !errors.Is(err, tc.want) || strings.Contains(err.Error(), "sentinel") || out.Len() != 0 {
			t.Fatal("unexpected CLI output or error")
		}
	}
	if handled, err := runExtendedCommand(t.Context(), []string{"lixinger", "hk/company"}); !handled || !errors.Is(err, errUsage) {
		t.Fatal("lixinger command was not routed")
	}
}
