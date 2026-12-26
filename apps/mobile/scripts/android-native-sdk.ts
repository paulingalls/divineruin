import { join } from "node:path";
import type { AndroidEnv } from "../../../scripts/android-emulator";

export async function androidBuildTools(env: AndroidEnv, mobileRoot: string) {
  const home = env.ANDROID_HOME;
  const java = env.JAVA_HOME;
  if (!home || !java) throw new Error("Android build requires ANDROID_HOME and JAVA_HOME");
  const reactNative = Bun.resolveSync("react-native/package.json", mobileRoot);
  const catalog = Bun.TOML.parse(
    await Bun.file(join(reactNative, "../gradle/libs.versions.toml")).text(),
  ) as { versions?: Record<string, string> };
  const buildTools = catalog.versions?.buildTools;
  const ndk = catalog.versions?.ndkVersion;
  if (!buildTools || !ndk)
    throw new Error("React Native Gradle catalog lacks build tools or NDK version");
  const tools = join(home, "build-tools", buildTools);
  const revisions = await Promise.all(
    [tools, join(home, "ndk", ndk)].map(async (directory) => {
      const properties = join(directory, "source.properties");
      const revision = (await Bun.file(properties).text()).match(
        /^Pkg\.Revision\s*=\s*(\S+)/m,
      )?.[1];
      if (!revision) throw new Error(`Missing Pkg.Revision in ${properties}`);
      return revision;
    }),
  );
  if (revisions[0] !== buildTools || revisions[1] !== ndk)
    throw new Error(
      `Installed SDK revisions differ from the Gradle catalog: ${revisions.join(", ")}`,
    );
  return {
    apkTools: { aapt: join(tools, "aapt"), apksigner: join(tools, "apksigner") },
    java: join(java, "bin/java"),
    revisions,
  };
}
