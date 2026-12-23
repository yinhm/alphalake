package main

import (
	"os"
	"path/filepath"
	"testing"
)

func TestResearchCommands(t *testing.T) {
	for name, module := range operations {
		if _, err := os.Stat(filepath.Join("../../valuation/backend/tools", module+".py")); err != nil {
			t.Errorf("%s: %v", name, err)
		}
	}
	root := t.TempDir()
	t.Setenv("ALPHALAKE_ROOT", root)
	t.Setenv("ALPHALAKE_WORKSPACE", filepath.Join(root, "missing workspace"))
	t.Setenv("ALPHALAKE_PYTHON", "python3")
	if researchCommand([]string{"research", "doctor"}) != 1 || researchCommand([]string{"research", "unknown"}) != 2 {
		t.Fatal("missing backend or unsupported command accepted")
	}
	if _, err := os.Stat(os.Getenv("ALPHALAKE_WORKSPACE")); !os.IsNotExist(err) {
		t.Fatal("probe created workspace")
	}
	t.Setenv("ALPHALAKE_WORKSPACE", "relative")
	if researchCommand([]string{"research", "doctor"}) != 2 {
		t.Fatal("ambiguous workspace accepted")
	}
	t.Setenv("ALPHALAKE_WORKSPACE", filepath.Join(root, "missing workspace"))
	dir := filepath.Join(root, "valuation", "backend", "tools")
	if err := os.MkdirAll(dir, 0755); err != nil {
		t.Fatal(err)
	}
	for name, body := range map[string]string{"__init__.py": "", "coverage_progress.py": `import os,sys
assert os.getcwd()==os.environ["ALPHALAKE_ROOT"]
assert os.environ["ALPHALAKE_WORKSPACE"].endswith("missing workspace")
assert sys.argv[1:]==["one argument", "--help"]
sys.exit(7)`} {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(body), 0600); err != nil {
			t.Fatal(err)
		}
	}
	if got := researchCommand([]string{"coverage", "status", "one argument", "--help"}); got != 7 {
		t.Fatalf("exit %d", got)
	}
}
