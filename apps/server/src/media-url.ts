const contentTypes = new Map([
  ["mp3", "audio/mpeg"],
  ["png", "image/png"],
]);

export function mediaContentType(key: string): string {
  const type = contentTypes.get(key.slice(key.lastIndexOf(".") + 1));
  if (!type) throw new Error("unsupported media extension");
  return type;
}

export function parseMediaBaseUrl(value: string): URL {
  const url = new URL(value);
  if (
    !["http:", "https:"].includes(url.protocol) ||
    url.username ||
    url.password ||
    url.search ||
    url.hash
  ) {
    throw new Error(
      "MEDIA_BASE_URL must be an HTTP(S) base URL without credentials, query or fragment",
    );
  }
  url.pathname = url.pathname.replace(/\/*$/, "/");
  return url;
}
