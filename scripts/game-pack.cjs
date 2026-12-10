const path = require("path");

function gamePackDir() {
  return path.resolve(__dirname, "..", process.env.GAME_PACK_DIR || "games/divineruin");
}

function defaultTestPack() {
  return path.resolve(__dirname, "..", "games/fixture");
}

function packFile(filename) {
  return path.join(gamePackDir(), "content", filename);
}

module.exports = { gamePackDir, defaultTestPack, packFile };
