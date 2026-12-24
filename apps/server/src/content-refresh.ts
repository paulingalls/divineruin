import { SQL } from "bun";
import { ContentRowError } from "./content-schema.ts";
import { requireEnv } from "./env.ts";
import { errorLine } from "./error-line.ts";
import { releaseContext, type ReleaseContext } from "./release-context.ts";
import { loadLocations } from "./locations.ts";
import { loadTrainingActivityTypes } from "./training_state_machine.ts";
import { loadTrainingPrograms, loadErrandTemplates } from "./activity_templates.ts";
import { loadRecipes } from "./recipes.ts";
import { loadMaterialsCatalog } from "./materials-catalog.ts";
import { loadItems } from "./items.ts";
import { loadArchetypes } from "./archetypes.ts";
import { loadAbilities } from "./abilities.ts";
import { loadSpells } from "./spells.ts";
import { loadMentorVariants } from "./mentor_variants.ts";
import { loadRoleArchetypes } from "./role_archetypes.ts";
import { loadMilestones } from "./milestones.ts";
import { loadPricing } from "./pricing.ts";

type ReceiptId = string | null;
const DISCOVERY_MS = 1_500;
const PREPARATION_MS = 30_000;

async function withDeadline<T>(work: Promise<T>, ms: number): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      work,
      new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new Error("Content release query timed out")), ms);
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}

function connect(searchPath: string, options: SQL.PostgresOrMySQLOptions): SQL {
  return new SQL({
    url: requireEnv("DATABASE_URL"),
    connection: { search_path: searchPath },
    idleTimeout: 0,
    ...options,
  });
}

class ReleaseDiscovery {
  private client: SQL | undefined;

  async latest(): Promise<ReceiptId> {
    const client = (this.client ??= connect("public", { max: 1, connectionTimeout: 1 }));
    try {
      const rows = await withDeadline(
        client<
          { id: string }[]
        >`SELECT id::text FROM public.content_releases ORDER BY content_releases.id DESC LIMIT 1`.execute(),
        DISCOVERY_MS,
      );
      return rows[0]?.id ?? null;
    } catch (error) {
      // A stalled query holds the only connection, so the next check needs a new client.
      this.client = undefined;
      await client.close({ timeout: 0 });
      throw error;
    }
  }
}

async function loadCatalogs(): Promise<void> {
  await loadLocations();
  // Spell-backed abilities resolve cost from the spell catalog.
  await loadSpells();
  await loadArchetypes();
  await loadTrainingActivityTypes();
  const results = await Promise.allSettled([
    loadTrainingPrograms(),
    loadErrandTemplates(),
    loadRecipes(),
    loadItems(),
    loadMaterialsCatalog(),
    loadAbilities(),
    loadMentorVariants(),
    loadRoleArchetypes(),
    loadMilestones(),
    loadPricing(),
  ]);
  for (const result of results) {
    if (result.status === "rejected") throw result.reason;
  }
}

class Edition {
  private requests = 0;
  private retired = false;
  readonly context: ReleaseContext;

  constructor(
    readonly id: ReceiptId,
    readonly usable: () => boolean,
    private readonly pool: SQL,
    private readonly control: SQL,
  ) {
    this.context = {
      id,
      catalogs: new Map(),
      query: () => {
        if (!this.usable()) throw new Error(`Lost the lease for content release ${this.id}`);
        return pool;
      },
    };
  }

  async run<T>(request: () => Promise<T>): Promise<T> {
    this.requests++;
    try {
      return await releaseContext.run(this.context, request);
    } finally {
      this.requests--;
      if (this.retired && this.requests === 0) await this.close();
    }
  }

  async retire(): Promise<void> {
    this.retired = true;
    if (this.requests === 0) await this.close();
  }

  private async close(): Promise<void> {
    try {
      await this.pool.close({ timeout: 0 });
    } finally {
      await this.control.close({ timeout: 0 });
    }
  }
}

async function prepare(): Promise<Edition> {
  let pool: SQL | undefined;
  let leaseLost = false;
  let preparedId: ReceiptId = null;
  const control = connect("public", {
    max: 1,
    connectionTimeout: 1,
    onclose: () => {
      leaseLost = true;
      void pool?.close({ timeout: 0 });
    },
  });
  try {
    const lease = await control.reserve({ signal: AbortSignal.timeout(DISCOVERY_MS) });
    const { id, schema } = await withDeadline(
      lease.begin(async (tx) => {
        await tx`SELECT public.content_release_gate(false)`;
        const [row] = await tx<
          { id: ReceiptId }[]
        >`SELECT public.admit_content_release()::text AS id`;
        const id = row!.id;
        if (id === null) return { id, schema: null };
        // Discovery can race a commit before we acquire the gate. Once leased, the
        // candidate uses only this receipt, including when a later apply commits.
        const [snapshot] = await tx<{ schema: string }[]>`
          SELECT public.hold_content_snapshot(${id}::bigint) AS schema
        `;
        return { id, schema: snapshot!.schema };
      }),
      PREPARATION_MS,
    );
    preparedId = id;
    pool = connect(schema === null ? "public" : `${schema},public`, { max: 5 });
    const candidate = new Edition(id, () => !leaseLost, pool, control);
    await withDeadline(releaseContext.run(candidate.context, loadCatalogs), PREPARATION_MS);
    candidate.context.query();
    return candidate;
  } catch (error) {
    await pool?.close({ timeout: 0 });
    await control.close({ timeout: 0 });
    if (error instanceof ContentRowError) {
      throw new ContentRowError(`Release ${preparedId ?? "unversioned"}: ${error.message}`, {
        cause: error,
      });
    }
    throw error;
  }
}

export class ContentRefresh {
  private pending: Promise<void> | undefined;
  private readonly discovery = new ReleaseDiscovery();

  private constructor(private active: Edition) {}

  static async start(): Promise<ContentRefresh> {
    return new ContentRefresh(await prepare());
  }

  async run<T>(request: () => Promise<T>): Promise<T> {
    this.pending ??= this.refresh().finally(() => {
      this.pending = undefined;
    });
    await this.pending;
    return this.active.run(request);
  }

  private async refresh(): Promise<void> {
    let id: ReceiptId = this.active.id;
    try {
      id = await this.discovery.latest();
      if (id === this.active.id && this.active.usable()) return;
      const candidate = await prepare();
      const previous = this.active;
      this.active = candidate;
      await previous.retire();
    } catch (error) {
      errorLine(
        "Server content refresh failed",
        error,
        error instanceof ContentRowError ? error.message : `Release ${id ?? "unversioned"}`,
      );
    }
  }
}
