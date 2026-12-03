// Shared repository aliases and privacy-preserving download request metrics.
// Existing object URLs keep their original semantics via the R2 custom-domain origin.
const bootstrap = {
  apt: "younglion-music-player/releases/v0.2.0/native/46790337189-1/apt",
  rpm: "younglion-music-player/releases/v0.2.0/native/46790337189-1/rpm",
  pacman: "younglion-music-player/releases/v0.2.0/extended/47043892917-1/arch",
  apk: "younglion-music-player/releases/v0.2.0/extended/47043892917-1/alpine",
  flatpak: "younglion-music-player/releases/v0.2.0/extended/47043892917-1/flatpak",
};
const formats = Object.keys(bootstrap);
function describe(path) {
  const name = path.split("/").pop();
  if (!name || /(?:SHA256SUMS|signing-key|\.sig$|\.asc$|\.pub$|\.gpg$|\.assert$|\.db(?:\.|$)|\.files(?:\.|$)|APKINDEX|repomd|source\.zip)/i.test(name)) return null;
  const format = name.match(/\.(pkg\.tar\.(?:zst|xz)|deb|rpm|apk|zip|dmg|snap|flatpak|AppImage)$/i)?.[1];
  if (!format) return null;
  const released = path.match(/^\/([^/]+)\/releases\/(v[^/]+)\//);
  const pkg = name.match(/^(.+?)-(v?\d+\.\d+\.\d+)(?:[-_.]|$)/);
  const arch = name.match(/(?:^|[-_.])(arm64-v8a|armeabi-v7a|aarch64|arm64|amd64|x86_64|x64|x86)(?:[-_.]|$)/)?.[1] || path.match(/\/(aarch64|x86_64|amd64|arm64)\//)?.[1] || "unknown";
  return { app: released?.[1] || pkg?.[1] || "unknown", version: released?.[2] || pkg?.[2] || "unknown", format, arch, name };
}
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.hostname !== "packages.younglion.xyz") return new Response("Not found", {status:404});
    if (!["GET","HEAD"].includes(request.method)) return fetch(request);
    const match = url.pathname.match(/^\/(apt|rpm|pacman|apk|flatpak)\/stable\/(.*)$/);
    const upstream = new URL(url);
    if (match) {
      let aliases = bootstrap;
      try {
        const pointer = await env.PACKAGES.get("_repositories/current.json");
        if (pointer) aliases = await pointer.json();
      } catch { return new Response("Repository pointer unavailable", {status:503}); }
      const prefix = aliases[match[1]];
      if (typeof prefix !== "string" || !/^[a-zA-Z0-9_./-]+$/.test(prefix) || prefix.split("/").includes("..")) return new Response("Repository unavailable", {status:503});
      upstream.pathname = "/" + prefix + "/" + match[2];
    }
    // A subrequest to the same route reaches the existing origin, without re-entering this Worker.
    const response = await fetch(new Request(upstream, request), {redirect:"manual"});
    const item = describe(url.pathname);
    if (request.method === "GET" && item) {
      const kind = request.headers.get("X-YoungLion-Verification") === "1" || /github-actions|younglion-ci/i.test(request.headers.get("User-Agent") || "") ? "verification" : request.headers.has("Range") || response.status === 206 ? "range" : response.status === 200 ? "full_response" : "other";
      try {
        env.DOWNLOADS?.writeDataPoint({
          indexes: [item.app],
          blobs: [item.app, item.version, item.format, item.arch, item.name, kind, request.cf?.country || "XX", url.pathname],
          doubles: [response.status, Number(response.headers.get("Content-Length")) || 0]
        });
      } catch (error) { console.warn("Download analytics write failed", String(error)); }
    }
    return response;
  }
};
