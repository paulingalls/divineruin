// Learn more https://docs.expo.io/guides/customizing-metro
const path = require('path');
const { realpathSync } = require('fs');
const { gamePackDir } = require('../../scripts/game-pack.cjs');
const { getDefaultConfig } = require('expo/metro-config');
const { FileStore } = require('@expo/metro-config/build/binary-file-store');

/** @type {import('expo/metro-config').MetroConfig} */
const config = getDefaultConfig(__dirname);
config.cacheStores = [new FileStore({ root: path.join(__dirname, '.expo', 'metro-cache') })];

// Override Expo's auto-discovered watchFolders to drop apps/server (mobile
// never imports from it; only packages/shared and packages/design-tokens).
// Keep root node_modules in watchFolders because Metro queries watchman to
// enumerate the haste/module map; removing it breaks resolution despite
// Node-style resolution walking parents. NOTE: this list is explicit, not
// auto-discovered — a new workspace (e.g. apps/audio) that mobile starts
// importing from must be added here.
const repoRoot = path.resolve(__dirname, '../..');
// Watchman also needs to see the pack. Keep its directory out of the root
// .watchmanconfig ignore_dirs or Metro's watchFolders entry cannot find it.
const pack = realpathSync(gamePackDir());
config.watchFolders = [
  __dirname,
  pack,
  path.join(repoRoot, 'packages/shared'),
  path.join(repoRoot, 'packages/design-tokens'),
  path.join(repoRoot, 'node_modules'),
  path.join(repoRoot, 'schema'),
];

const resolveRequest = config.resolver.resolveRequest;
config.resolver.resolveRequest = (context, name, platform) => {
  const catalog = /^@game-pack\/(action_sounds|combat_sounds)\.json$/.exec(name);
  const request = catalog ? path.join(pack, 'content', catalog[1] + '.json') : name;
  return (resolveRequest ?? context.resolveRequest)(context, request, platform);
};

// Exclude .expo/ from file watching — devices.json is rewritten every ~2s
// by Expo dev tools, causing Metro to trigger continuous reloads.
config.resolver.blockList = [
  ...(Array.isArray(config.resolver.blockList)
    ? config.resolver.blockList
    : config.resolver.blockList
      ? [config.resolver.blockList]
      : []),
  /\/\.expo\//,
];

module.exports = config;
