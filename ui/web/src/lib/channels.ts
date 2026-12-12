import { cache } from "react";
import { api } from "./api";

/**
 * Per-request memoized fetch of the channel slug → display_name mapping.
 *
 * The internal channel id ("philosophy_sleep") is stable across the system
 * but ugly in the UI. This helper hydrates a Map<slug, displayName> from
 * /api/channels so pages can render proper YouTube channel names without
 * duplicating fetches across server components on the same render.
 */
export const getChannelDisplayMap = cache(async (): Promise<Map<string, string>> => {
  const map = new Map<string, string>();
  try {
    const res = await api.GET("/api/channels");
    const list = res.data ?? [];
    for (const c of list) {
      map.set(c.name, c.display_name || c.name);
    }
  } catch {
    // Best-effort: if /api/channels fails, callers fall back to the slug.
  }
  return map;
});

/** Lookup helper that falls back to the raw slug if no display name is set. */
export function displayNameOf(map: Map<string, string>, slug: string): string {
  return map.get(slug) ?? slug;
}
