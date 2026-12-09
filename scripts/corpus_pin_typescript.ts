import ts from "typescript";

const input: unknown = await Bun.stdin.json();
if (!Array.isArray(input) || !input.every((path): path is string => typeof path === "string")) {
  throw new Error("Expected TypeScript source paths");
}
const files = input;
const testFile = /(?:\.(?:test|spec|e2e)|(?:^|\/)test_[^/]+)\.tsx?$/;
const roots = files.filter((file) => testFile.test(file));
const program = ts.createProgram(roots, {
  module: ts.ModuleKind.Preserve,
  moduleResolution: ts.ModuleResolutionKind.Bundler,
  jsx: ts.JsxEmit.Preserve,
  allowImportingTsExtensions: true,
  resolveJsonModule: true,
  noLib: true,
  types: [],
});
const checker = program.getTypeChecker();
const owned = new Set(files);
function walk(node: ts.Node, visit: (node: ts.Node) => void): void {
  visit(node);
  node.forEachChild((child) => walk(child, visit));
}

function unwrap(node: ts.Expression): ts.Expression {
  while (
    ts.isParenthesizedExpression(node) ||
    ts.isAwaitExpression(node) ||
    ts.isNonNullExpression(node) ||
    ts.isAsExpression(node) ||
    ts.isSatisfiesExpression(node)
  ) {
    node = node.expression;
  }
  return node;
}

function declaration(node: ts.Expression): ts.Declaration | undefined {
  let symbol = checker.getSymbolAtLocation(node);
  if (symbol && symbol.flags & ts.SymbolFlags.Alias) symbol = checker.getAliasedSymbol(symbol);
  return symbol?.valueDeclaration ?? symbol?.declarations?.[0];
}

const projections = new Set([
  "json",
  "text",
  "file",
  "parse",
  "all",
  "from",
  "map",
  "flatMap",
  "filter",
  "keys",
  "values",
  "entries",
  "fromEntries",
  "sort",
  "toSorted",
  "slice",
]);
const catalogReaders = new Set([
  "listItems",
  "listSpells",
  "listLocations",
  "getSpellsBySource",
  "getArchetypeAbilities",
  "getArchetypeMilestones",
  "getInventoryPools",
]);

function origin(expression: ts.Expression, depth = 0): string | undefined {
  if (depth >= 18) return undefined;
  const node = unwrap(expression);
  const from = (child: ts.Expression) => origin(child, depth + 1);
  if (ts.isIdentifier(node)) {
    const binding = declaration(node);
    if (binding && ts.isVariableDeclaration(binding) && binding.initializer) {
      return from(binding.initializer);
    }
  }
  if (ts.isPropertyAccessExpression(node) && ["length", "size"].includes(node.name.text)) {
    return from(node.expression);
  }
  if (ts.isNewExpression(node) && ["Set", "Map"].includes(node.expression.getText())) {
    return node.arguments?.map(from).find(Boolean);
  }
  if (!ts.isCallExpression(node)) return undefined;
  const call = node.expression;
  const method = ts.isPropertyAccessExpression(call) ? call.name.text : call.getText();
  if (method === "packFile" || catalogReaders.has(method)) return node.getText();
  if (projections.has(method)) {
    const receiver = ts.isPropertyAccessExpression(call) ? from(call.expression) : undefined;
    return receiver ?? node.arguments.map(from).find(Boolean);
  }
  const binding = declaration(call);
  if (!binding || !owned.has(relative(binding.getSourceFile().fileName))) return undefined;
  const callable = ts.isVariableDeclaration(binding) ? binding.initializer : binding;
  if (
    !callable ||
    !(
      ts.isFunctionDeclaration(callable) ||
      ts.isArrowFunction(callable) ||
      ts.isFunctionExpression(callable)
    )
  ) {
    return undefined;
  }
  if (!callable.body) return undefined;
  if (!ts.isBlock(callable.body)) return from(callable.body);
  let result: string | undefined;
  walk(callable.body, (child) => {
    if (!result && ts.isReturnStatement(child) && child.expression) result = from(child.expression);
  });
  return result;
}

type Fixed = number | string | string[] | undefined;

function fixed(expression: ts.Expression, depth = 0): Fixed {
  if (depth >= 18) return undefined;
  const node = unwrap(expression);
  const from = (child: ts.Expression) => fixed(child, depth + 1);
  if (ts.isStringLiteral(node)) return node.text;
  if (ts.isNumericLiteral(node)) return Number(node.text);
  if (ts.isArrayLiteralExpression(node)) {
    const values = node.elements.map(from);
    return values.length && values.every((value) => typeof value === "string") ? values : undefined;
  }
  if (ts.isObjectLiteralExpression(node)) {
    const keys = node.properties.map((property) => property.name?.getText());
    return keys.length && keys.every((key) => typeof key === "string") ? keys : undefined;
  }
  if (ts.isIdentifier(node)) {
    const binding = declaration(node);
    if (binding && ts.isVariableDeclaration(binding) && binding.initializer)
      return from(binding.initializer);
    if (binding && ts.isSourceFile(binding) && binding.fileName.endsWith(".json")) {
      const statement = binding.statements[0];
      if (statement && ts.isExpressionStatement(statement)) return from(statement.expression);
    }
  }
  if (ts.isPropertyAccessExpression(node) || ts.isElementAccessExpression(node)) {
    const binding = declaration(
      ts.isPropertyAccessExpression(node) ? node.name : node.argumentExpression,
    );
    if (binding && ts.isPropertyAssignment(binding)) return from(binding.initializer);
  }
  if (ts.isNewExpression(node) || ts.isCallExpression(node)) {
    return node.arguments?.[0] && from(node.arguments[0]);
  }
  return undefined;
}

function relative(path: string): string {
  return path.replace(`${process.cwd()}/`, "");
}

function iterationOrigin(loop: ts.ForOfStatement): string | undefined {
  if (!Array.isArray(fixed(loop.expression))) return undefined;
  if (!ts.isVariableDeclarationList(loop.initializer)) return undefined;
  const binding = loop.initializer.declarations[0]?.name;
  if (!binding || !ts.isIdentifier(binding)) return undefined;
  let source: string | undefined;
  walk(loop.statement, (node) => {
    if (
      !source &&
      ts.isElementAccessExpression(node) &&
      ts.isIdentifier(node.argumentExpression) &&
      declaration(node.argumentExpression) === declaration(binding)
    ) {
      source = origin(node.expression);
    }
  });
  return source;
}

const pins: string[] = [];
for (const file of program.getSourceFiles()) {
  const path = relative(file.fileName);
  if (!owned.has(path) && !path.endsWith(".json")) continue;
  const diagnostics = program.getSyntacticDiagnostics(file);
  const diagnostic = diagnostics[0];
  if (diagnostic) {
    throw new Error(`${path}: ${ts.flattenDiagnosticMessageText(diagnostic.messageText, " ")}`);
  }
  if (!owned.has(path)) continue;
  walk(file, (node) => {
    if (ts.isForOfStatement(node)) {
      const source = iterationOrigin(node);
      if (source) {
        const line = file.getLineAndCharacterOfPosition(node.getStart()).line + 1;
        pins.push(`${path}:${line}: literal iteration: ${node.expression.getText()} [${source}]`);
      }
    }
    if (!ts.isCallExpression(node) || !ts.isPropertyAccessExpression(node.expression)) return;
    const matcher = node.expression.name.text;
    if (
      !/^(toBe|toEqual|toStrictEqual|toHaveLength|toBeGreaterThan(?:OrEqual)?|toBeLessThan(?:OrEqual)?)$/.test(
        matcher,
      )
    )
      return;
    const expect = node.expression.expression;
    if (!ts.isCallExpression(expect) || expect.expression.getText() !== "expect") return;
    const actual = expect.arguments[0];
    const expected = node.arguments[0];
    if (!actual || !expected) return;
    const source = origin(actual);
    if (!source) return;
    const value = fixed(expected);
    const form =
      typeof value === "number" && value > 0
        ? "count/floor"
        : Array.isArray(value)
          ? "roster"
          : undefined;
    if (!form) return;
    const line = file.getLineAndCharacterOfPosition(node.getStart()).line + 1;
    pins.push(`${path}:${line}: ${form}: ${node.getText().replace(/\s+/g, " ")} [${source}]`);
  });
}
console.log(JSON.stringify(pins));
