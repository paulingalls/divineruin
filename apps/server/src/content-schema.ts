import Ajv2020 from "ajv/dist/2020.js";
import type { AnySchema, ErrorObject, ValidateFunction } from "ajv";

const ajv = new Ajv2020({ allErrors: true, strictTypes: false });
const schemas = new Map<string, Promise<ValidateFunction>>();

function schema(kind: string): Promise<ValidateFunction> {
  let compiled = schemas.get(kind);
  if (!compiled) {
    const file = Bun.file(new URL(`../../../content/schema/${kind}.schema.json`, import.meta.url));
    compiled = file.json().then((definition: AnySchema) => ajv.compile(definition));
    schemas.set(kind, compiled);
  }
  return compiled;
}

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
    throw new Error(
      validate.errors!.map((error) => `${filename}: ${id}: ${diagnostic(error)}`).join("; "),
    );
  }
  return row as T;
}
