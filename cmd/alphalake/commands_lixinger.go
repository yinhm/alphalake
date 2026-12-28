package main

import (
	"context"
	"errors"
	"flag"
	"io"

	"github.com/yinhm/alphalake/internal/source/lixinger"
)

func runLixinger(ctx context.Context, args []string, out io.Writer) error {
	if len(args) == 0 {
		return usageError("lixinger <endpoint> --params '<json>'")
	}
	fs := flag.NewFlagSet("lixinger", flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	params := fs.String("params", "", "理杏仁请求参数，不含 token")
	if err := fs.Parse(args[1:]); errors.Is(err, flag.ErrHelp) {
		return errHelp
	} else if err != nil || fs.NArg() != 0 || *params == "" {
		return usageError("lixinger <endpoint> --params '<json>'")
	}
	raw, err := lixinger.Query(ctx, args[0], []byte(*params))
	if errors.Is(err, lixinger.ErrQuery) {
		return usageError("%s", err)
	}
	if err != nil {
		return err
	}
	_, err = out.Write(append(raw, '\n'))
	return err
}
