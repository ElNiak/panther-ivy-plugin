"""Print every ivy-tools MCP tool's declared parameter names, from the engine source."""

import ast
import glob
import json
import os
import sys

tools_dir = sys.argv[1]
out = {}
for path in sorted(glob.glob(os.path.join(tools_dir, "*.py"))):
    tree = ast.parse(open(path).read())
    for node in ast.walk(tree):
        if not isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)):
            continue
        if not node.name.startswith("ivy_"):
            continue
        decos = [ast.unparse(d) for d in node.decorator_list]
        if not any("mcp.tool" in d for d in decos):
            continue
        a = node.args
        names = [x.arg for x in a.posonlyargs + a.args + a.kwonlyargs]
        out[node.name] = {"file": os.path.basename(path), "params": names}
print(json.dumps(out, indent=1, sort_keys=True))
print(len(out), "tools", file=sys.stderr)
