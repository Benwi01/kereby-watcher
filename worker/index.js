// Boligvagt / "Jeg elsker min kæreste" – Cloudflare Worker
//
// - scheduled(): tjekker kereby.dk/bolig hvert 5. minut og sender push via ntfy
// - /api/listings: boligerne til appen
// - /api/user/:id: hver telefons filter + ntfy-emne (gemt i KV)
// - alt andet: appens filer fra public/

const SOURCE = "https://kereby.dk/bolig/";
const UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36";
const NTFY = "https://ntfy.sh";
const STATUS_DA = { available: "Ledig", reserved: "Reserveret", completed: "Udlejet" };
const ID_RE = /^[a-z0-9]{16,64}$/;
const TOPIC_RE = /^[A-Za-z0-9_-]{6,64}$/;

// ---------- parsing ----------

const ENT = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " " };
function unescape(s) {
  return s.replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (m, e) => {
    if (e[0] === "#") return String.fromCodePoint(e[1].toLowerCase() === "x" ? parseInt(e.slice(2), 16) : +e.slice(1));
    return ENT[e.toLowerCase()] ?? m;
  });
}
const text = (re, seg) => { const m = seg.match(re); return m ? unescape(m[1].replace(/<[^>]+>/g, "")).replace(/\s+/g, " ").trim() : ""; };
const num = v => (v === undefined || v === "" || isNaN(+v) ? null : +v);

export function parse(page) {
  const starts = [...page.matchAll(/<[^<>]*data-card-id="/g)].map(m => m.index);
  const out = [];
  starts.forEach((s, i) => {
    const seg = page.slice(s, starts[i + 1] ?? s + 30000);
    const tag = seg.slice(0, seg.indexOf(">") + 1);
    const a = Object.fromEntries([...tag.matchAll(/data-([a-z-]+)="([^"]*)"/g)].map(m => [m[1], m[2]]));
    if (!a["card-id"]) return;
    const href = seg.match(/href="(https:\/\/kereby\.dk\/bolig\/[^"]+)"/);
    const img = seg.match(/slide-img"[^>]*?src="([^"]+)"/);
    out.push({
      id: a["card-id"], state: a.state || "", zip: a.zip || "",
      rooms: num(a.rooms), rent: num(a.rent), size: num(a.size),
      address: text(/case-card__location-text"[^>]*>([\s\S]*?)<\/span>/, seg),
      headline: text(/case-card__headline"[^>]*>([\s\S]*?)<\/p>/, seg),
      url: href ? href[1] : SOURCE,
      image: img ? unescape(img[1]) : "",
    });
  });
  return out;
}

// ---------- filtre (samme regler som i appen) ----------

const AREAS = { 2000: "Frederiksberg", 2100: "Østerbro", 2150: "Nordhavn", 2200: "Nørrebro", 2300: "Amager",
  2400: "NV", 2450: "SV", 2500: "Valby", 2900: "Hellerup" };
export function area(zip) {
  const z = +zip;
  if (z >= 1500 && z < 1800) return "Vesterbro";
  if (z >= 1800 && z < 2000) return "Frederiksberg C";
  if (z < 1500) return "Indre By";
  return AREAS[z] || String(zip);
}
export function matches(l, f = {}) {
  if (l.state !== "available") return false;
  if (f.max_husleje && l.rent && l.rent > f.max_husleje) return false;
  if (f.min_vaerelser && (l.rooms || 0) < f.min_vaerelser) return false;
  if (f.min_m2 && (l.size || 0) < f.min_m2) return false;
  if (f.omraader?.length && !f.omraader.includes(area(l.zip))) return false;
  return true;
}
function cleanFilter(f = {}) {
  const n = v => (typeof v === "number" && v > 0 && v < 1e6 ? Math.round(v) : null);
  return {
    max_husleje: n(f.max_husleje), min_vaerelser: n(f.min_vaerelser), min_m2: n(f.min_m2),
    omraader: Array.isArray(f.omraader) ? f.omraader.filter(a => typeof a === "string").slice(0, 30).map(a => a.slice(0, 40)) : [],
  };
}

// ---------- push ----------

const kr = n => n.toLocaleString("da-DK") + " kr./md.";
function fmt(l) {
  return `${l.address || l.headline}\n${l.rooms ?? "?"} vær. · ${l.size ?? "?"} m² · ${l.rent ? kr(l.rent) : "? kr."}`;
}
async function push(topic, title, message, click) {
  const r = await fetch(NTFY, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ topic, title, message, click, tags: ["heart", "house"], priority: 4 }),
  });
  if (!r.ok) console.log("ntfy", topic, r.status, await r.text());
}

// ---------- tjek ----------

async function users(env) {
  const out = [];
  let cursor;
  do {
    const page = await env.KV.list({ prefix: "user:", cursor });
    for (const k of page.keys) {
      const u = await env.KV.get(k.name, "json");
      if (u) out.push(u);
    }
    cursor = page.list_complete ? null : page.cursor;
  } while (cursor);
  return out;
}

export async function check(env) {
  const state = (await env.KV.get("state", "json")) || { seen: {}, listings: [] };
  const now = new Date().toISOString();
  let listings;
  try {
    const r = await fetch(SOURCE, { headers: { "User-Agent": UA, "Accept-Language": "da" } });
    if (!r.ok) throw new Error("kereby.dk svarede " + r.status);
    listings = parse(await r.text());
    if (!listings.length) throw new Error("fandt ingen boliger – har siden ændret sig?");
  } catch (e) {
    console.log("Fejl:", e.message);
    state.error = { at: now, message: e.message };
    await env.KV.put("state", JSON.stringify(state));
    return { error: e.message };
  }

  const firstRun = !Object.keys(state.seen).length;
  const fresh = [];
  for (const l of listings) {
    const prev = state.seen[l.id];
    if (!firstRun && (!prev || prev.state !== l.state) && l.state === "available") fresh.push({ l, prev });
    state.seen[l.id] = { state: l.state, first_seen: prev?.first_seen || now };
  }

  let sent = 0;
  if (fresh.length) {
    for (const u of await users(env)) {
      if (!u.enabled || !u.topic) continue;
      for (const { l, prev } of fresh) {
        if (!matches(l, u.filter)) continue;
        await push(u.topic, prev ? "Bolig ledig igen ❤️" : "Ny bolig hos Kereby ❤️", fmt(l), l.url);
        sent++;
      }
    }
  }

  state.listings = listings.map(l => ({ ...l, first_seen: state.seen[l.id].first_seen }));
  state.checked_at = now;
  delete state.error;
  await env.KV.put("state", JSON.stringify(state));
  console.log(`Tjekket ${listings.length} boliger, ${fresh.length} nye/ledige, ${sent} beskeder`);
  return { listings: listings.length, fresh: fresh.length, sent };
}

// ---------- HTTP ----------

const json = (data, status = 200) => new Response(JSON.stringify(data), {
  status, headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" },
});

async function api(req, env, url) {
  if (url.pathname === "/api/listings") {
    const s = (await env.KV.get("state", "json")) || {};
    return json({ checked_at: s.checked_at || null, error: s.error || null, listings: s.listings || [] });
  }

  const m = url.pathname.match(/^\/api\/user\/([^/]+)(\/test)?$/);
  if (m) {
    const id = m[1];
    if (!ID_RE.test(id)) return json({ error: "ugyldigt id" }, 400);
    const key = "user:" + id;
    if (m[2] && req.method === "POST") {
      const u = await env.KV.get(key, "json");
      if (!u?.topic) return json({ error: "ukendt bruger" }, 404);
      await push(u.topic, "Det virker ❤️", "Du får besked her, når der kommer en bolig, der passer til dine filtre.", url.origin);
      return json({ ok: true });
    }
    if (req.method === "GET") {
      const u = await env.KV.get(key, "json");
      return u ? json(u) : json({ error: "ukendt bruger" }, 404);
    }
    if (req.method === "PUT") {
      let body;
      try { body = await req.json(); } catch { return json({ error: "ugyldig JSON" }, 400); }
      if (!TOPIC_RE.test(body.topic || "")) return json({ error: "ntfy-emnet må kun indeholde bogstaver, tal, - og _ (6–64 tegn)" }, 400);
      const old = (await env.KV.get(key, "json")) || { created: new Date().toISOString() };
      const u = { ...old, id, topic: body.topic, enabled: body.enabled !== false, filter: cleanFilter(body.filter), updated: new Date().toISOString() };
      await env.KV.put(key, JSON.stringify(u));
      return json(u);
    }
    return json({ error: "metode ikke tilladt" }, 405);
  }
  return json({ error: "findes ikke" }, 404);
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (url.pathname.startsWith("/api/")) return api(req, env, url);
    return env.ASSETS.fetch(req);
  },
  async scheduled(event, env, ctx) {
    ctx.waitUntil(check(env));
  },
};
