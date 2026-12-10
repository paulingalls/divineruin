import { dirname, resolve } from "node:path";
import ts from "typescript";
import { defaultTestPack } from "./game-pack.cjs";

const markerModule = resolve(import.meta.dir, "../packages/shared/fixtures/pack-file");
const fixture = resolve(import.meta.dir, "../games/fixture");
const shipped = resolve(import.meta.dir, "../games/divineruin");

export type PackSelection = "fixture" | "acceptance" | "pending";

export function selectedPack(selection: PackSelection): string {
  return selection === "fixture" ? defaultTestPack() : shipped;
}

export function templateVariable(pack: string): string {
  if (pack === fixture) return "PROOF_ACCEPTANCE_FIXTURE_TEMPLATE";
  if (pack === shipped) return "PROOF_ACCEPTANCE_TEMPLATE";
  throw new Error(`Unknown Bun test pack: ${pack}`);
}

export function readPackSelection(file: string, contents: string): PackSelection {
  const tree = ts.createSourceFile(file, contents, ts.ScriptTarget.Latest, true);
  const bindings = new Map<string, "acceptance" | "pending">();
  const unsupported = () =>
    new Error(`${file}: use one top-level, zero-argument shipped-pack declaration`);
  for (const statement of tree.statements) {
    if (!ts.isImportDeclaration(statement) || !ts.isStringLiteral(statement.moduleSpecifier))
      continue;
    const specifier = statement.moduleSpecifier.text;
    if (
      !specifier.startsWith(".") ||
      resolve(dirname(file), specifier).replace(/\.ts$/, "") !== markerModule
    )
      continue;
    const clause = statement.importClause;
    const named = clause?.namedBindings;
    if (!named) continue;
    if (ts.isNamespaceImport(named)) throw unsupported();
    for (const entry of named.elements) {
      const name = (entry.propertyName ?? entry.name).text;
      if (name !== "packAcceptanceFile" && name !== "shippedPackPendingFile") continue;
      if (clause.isTypeOnly || entry.isTypeOnly) throw unsupported();
      bindings.set(entry.name.text, name === "packAcceptanceFile" ? "acceptance" : "pending");
    }
  }

  let selection: PackSelection = "fixture";
  function visit(node: ts.Node) {
    if (ts.isImportDeclaration(node)) return;
    if (ts.isIdentifier(node)) {
      const marker = bindings.get(node.text);
      if (marker) {
        const call = node.parent;
        if (
          !ts.isCallExpression(call) ||
          call.expression !== node ||
          call.arguments.length ||
          call.typeArguments ||
          call.questionDotToken ||
          !ts.isExpressionStatement(call.parent) ||
          call.parent.parent !== tree ||
          selection !== "fixture"
        )
          throw unsupported();
        selection = marker;
      }
    }
    ts.forEachChild(node, visit);
  }
  if (bindings.size) visit(tree);
  return selection;
}

export async function filePackSelection(file: string): Promise<PackSelection> {
  const source = Bun.file(file);
  if (!((await source.stat()).mode & 0o444)) throw new Error(`Unreadable Bun test: ${file}`);
  return readPackSelection(file, await source.text());
}
