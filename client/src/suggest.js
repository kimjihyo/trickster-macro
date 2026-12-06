// Autocomplete for the filter fields (monster and item names from trickster-db).
// The filters match game names exactly, so completing to a listed name avoids
// typos. Matching ignores spaces and case, like the inventory name lookup.

const normalize = (text) => String(text).replace(/\s+/g, "").toLowerCase();

// [{ name, key }] once per name list; the list order breaks ties (common items first).
export function prepare(names) {
  const seen = new Set();
  const out = [];
  for (const name of names) {
    if (!name || seen.has(name)) continue;
    seen.add(name);
    out.push({ name, key: normalize(name) });
  }
  return out;
}

// Up to `limit` names: exact match, then prefix, then contains; shorter names first in each group.
export function suggest(prepared, query, { limit = 5, exclude = [] } = {}) {
  const q = normalize(query ?? "");
  if (!prepared || !q) return [];
  const skip = new Set(exclude);
  const hits = [];
  prepared.forEach((entry, order) => {
    if (skip.has(entry.name)) return;
    const at = entry.key.indexOf(q);
    if (at < 0) return;
    const rank = entry.key.length === q.length ? 0 : at === 0 ? 1 : 2;
    hits.push({ rank, length: entry.key.length, order, name: entry.name });
  });
  hits.sort((a, b) => a.rank - b.rank || a.length - b.length || a.order - b.order);
  return hits.slice(0, limit).map((h) => h.name);
}
