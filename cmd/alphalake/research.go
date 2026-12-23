package main

import (
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strings"
)

// Only expose named operations. Argument parsing and business rules belong to
// the existing commands, including their exit codes and machine-readable output.
var operations = map[string]string{
	"research evidence": "operating_bridge", "research facts": "review_operating_evidence",
	"research charts": "research_charts", "research report": "research_reports",
	"research quarterly": "quarterly_review", "research contrast": "story_contrast",
	"research feedback": "research_feedback", "research constraints": "review_operating_constraints",
	"research screen": "valuation_results", "research maintenance": "story_maintenance",
	"valuation run": "evaluate_native_policy", "valuation story": "narrative_valuation",
	"valuation policy": "company_valuation", "valuation history": "list_valuation_runs",
	"valuation compare": "compare_valuations", "valuation review": "review_native_policy",
	"valuation capital": "compare_native_capital", "valuation inputs": "derive_tdx_capital",
	"coverage status": "coverage_progress", "coverage plan": "coverage_research",
	"coverage notes": "coverage_research_notes", "coverage assemble": "coverage_research_delivery",
	"delivery health": "data_health", "delivery native": "publish_native_valuation",
	"delivery stock": "publish_stock", "delivery macro": "macro_pages",
}

func researchCommand(args []string) int {
	group := args[0]
	if len(args) < 2 || isHelpFlag(args[1]) {
		var names []string
		for name := range operations {
			if strings.HasPrefix(name, group+" ") {
				names = append(names, name)
			}
		}
		if group == "research" {
			names = append(names, "research doctor")
		}
		sort.Strings(names)
		fmt.Println(strings.Join(names, "\n"))
		return 0
	}
	key := group + " " + args[1]
	module, ok := operations[key]
	if !ok && key != "research doctor" {
		fmt.Fprintln(os.Stderr, "未知命令", key)
		return 2
	}
	// data_health has no argument parser. Even --help must not open databases.
	if module == "data_health" && len(args) > 2 {
		fmt.Fprintln(os.Stderr, "delivery health 只读检查当前工作区，不接受参数")
		if len(args) == 3 && isHelpFlag(args[2]) {
			return 0
		}
		return 2
	}
	root := os.Getenv("ALPHALAKE_ROOT")
	if root == "" {
		root = "."
	}
	root, err := filepath.Abs(root)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	backend := filepath.Join(root, "valuation", "backend")
	python := os.Getenv("ALPHALAKE_PYTHON")
	if python == "" {
		python = filepath.Join(root, ".venv", "bin", "python")
	}
	workspace := os.Getenv("ALPHALAKE_WORKSPACE")
	if workspace == "" {
		workspace = filepath.Join(root, "workspace")
	}
	if !filepath.IsAbs(workspace) {
		fmt.Fprintln(os.Stderr, "请将 ALPHALAKE_WORKSPACE 设为绝对路径")
		return 2
	}
	if key == "research doctor" {
		if len(args) == 3 && isHelpFlag(args[2]) {
			fmt.Println("只读检查 Python、可用命令和工作区文件，不验收数据内容")
			return 0
		}
		if len(args) != 2 {
			fmt.Fprintln(os.Stderr, "research doctor 不接受参数")
			return 2
		}
		return doctor(backend, python, workspace)
	}
	if _, err := os.Stat(filepath.Join(backend, "tools", module+".py")); err != nil {
		fmt.Fprintln(os.Stderr, "请检查 ALPHALAKE_ROOT 或运行 research doctor", err)
		return 1
	}
	cmd := exec.Command(python, append([]string{"-P", "-m", "tools." + module}, args[2:]...)...)
	cmd.Dir = root
	cmd.Env = append(cmd.Environ(), "PYTHONPATH="+backend, "ALPHALAKE_WORKSPACE="+workspace)
	cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stdout, os.Stderr
	if err := cmd.Run(); err != nil {
		if e, ok := err.(*exec.ExitError); ok {
			return e.ExitCode()
		}
		fmt.Fprintln(os.Stderr, "请检查 ALPHALAKE_PYTHON", err)
		return 1
	}
	return 0
}

func doctor(backend, python, workspace string) int {
	// Check presence only. Never import the engine, contact a provider, or
	// create an empty database when a user is just checking prerequisites.
	missing := []string{}
	for key, module := range operations {
		if info, err := os.Stat(filepath.Join(backend, "tools", module+".py")); err != nil || !info.Mode().IsRegular() {
			missing = append(missing, key)
		}
	}
	sort.Strings(missing)
	files := map[string]bool{}
	for _, name := range []string{"alphalake.duckdb", "valuation.sqlite", "stock/stock.sqlite"} {
		info, err := os.Stat(filepath.Join(workspace, name))
		files[name] = err == nil && info.Mode().IsRegular() && info.Size() > 0
	}
	packages := map[string]bool{}
	out, err := exec.Command(python, "-I", "-c", `import importlib.util,json,sys
print(json.dumps({p:importlib.util.find_spec(p) is not None for p in sys.argv[1:]}))
sys.exit(sys.version_info < (3,11))`, "pydantic", "fastapi", "httpx", "numpy", "scipy", "matplotlib", "openpyxl", "pypdf").Output()
	pythonOK := err == nil && json.Unmarshal(out, &packages) == nil
	ok := pythonOK && packages["pydantic"] && len(missing) == 0
	json.NewEncoder(os.Stdout).Encode(map[string]any{"missing_commands": missing, "python_3_11_or_newer": pythonOK, "packages": packages, "files": files, "workspace": workspace, "base_ready": ok})
	if !ok {
		return 1
	}
	return 0
}
