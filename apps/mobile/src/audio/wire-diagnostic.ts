type WireValidation = {
  errors?: readonly { instancePath: string; message?: string }[] | null;
};

export function wireIssue(source: string, validate: WireValidation): string {
  const issue = validate.errors?.[0];
  return `${source}: ${issue?.instancePath || "/"}: ${issue?.message ?? "Invalid payload"}`;
}
