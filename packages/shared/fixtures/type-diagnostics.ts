import ts from "typescript";

export function typeDiagnostics(source: string): { code: number; message: string }[] {
  const path = Bun.fileURLToPath(new URL("./contract.ts", import.meta.url));
  const options: ts.CompilerOptions = {
    noEmit: true,
    strict: true,
    skipLibCheck: true,
    target: ts.ScriptTarget.ESNext,
    module: ts.ModuleKind.ESNext,
    moduleResolution: ts.ModuleResolutionKind.Bundler,
  };
  const host = ts.createCompilerHost(options);
  const getSourceFile = host.getSourceFile.bind(host);
  host.getSourceFile = (filename, languageVersion, onError, shouldCreateNewSourceFile) =>
    filename === path
      ? ts.createSourceFile(path, source, languageVersion)
      : getSourceFile(filename, languageVersion, onError, shouldCreateNewSourceFile);
  const program = ts.createProgram([path], options, host);
  return ts
    .getPreEmitDiagnostics(program)
    .filter((error) => error.file?.fileName === path)
    .map(({ code, messageText }) => ({
      code,
      message: ts.flattenDiagnosticMessageText(messageText, "\n"),
    }));
}
