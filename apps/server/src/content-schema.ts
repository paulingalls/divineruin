import Ajv2020 from "ajv/dist/2020.js";
import type { AnySchema, ErrorObject, ValidateFunction } from "ajv";

const ajv = new Ajv2020({ allErrors: true, strictTypes: false });
const schemaDirectory = new URL("../../../schema/", import.meta.url);
const schemaBase = "https://schemas.divineruin.invalid/";
let registeredSchemas: Promise<void> | undefined;

async function registerSchemas(): Promise<void> {
  const files = new Bun.Glob("**/*.schema.json").scanSync(import.meta.dir + "/../../../schema");
  await Promise.all(
    Array.from(files, async (filename) => {
      const definition = (await Bun.file(new URL(filename, schemaDirectory)).json()) as AnySchema;
      ajv.addSchema(definition, schemaBase + filename);
    }),
  );
}

async function schema(kind: string): Promise<ValidateFunction> {
  registeredSchemas ??= registerSchemas();
  await registeredSchemas;
  const validate = ajv.getSchema(schemaBase + kind + ".schema.json");
  if (!validate) throw new Error(`Missing engine schema: ${kind}.schema.json`);
  return validate;
}

export class ContentRowError extends Error {}

function diagnostic(error: ErrorObject): string {
  const { missingProperty, additionalProperty } = error.params as {
    missingProperty?: string;
    additionalProperty?: string;
  };
  const property = missingProperty ?? additionalProperty;
  const suffix =
    typeof property === "string" ? `/${property.replaceAll("~", "~0").replaceAll("/", "~1")}` : "";
  return `${error.instancePath + suffix || "/"}: ${error.message}`;
}

export async function validateContentRow<T>(
  kind: string,
  filename: string,
  id: string,
  row: unknown,
): Promise<T> {
  const validate = await schema(kind);
  if (!validate(row)) {
    throw new ContentRowError(
      validate.errors!.map((error) => `${filename}: ${id}: ${diagnostic(error)}`).join("; "),
    );
  }
  return row as T;
}
