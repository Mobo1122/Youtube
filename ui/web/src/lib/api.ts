import createClient from "openapi-fetch";
import type { paths, components } from "./api-types";

// Server-side renders run inside the Docker network and reach the API
// via the internal hostname. Client-side code runs in the user's browser
// behind Tailscale, where the API is same-origin (Tailscale serves /api/*
// from yt-ui-api on the same hostname as the page).
const isServer = typeof window === "undefined";
const API_BASE = isServer
  ? (process.env.INTERNAL_API_URL || "http://localhost:8000")
  : (process.env.NEXT_PUBLIC_API_URL ?? "");

export const api = createClient<paths>({ baseUrl: API_BASE });

export type RunSummary = components["schemas"]["RunSummary"];
export type RunDetail = components["schemas"]["RunDetail"];
export type ChannelInfo = components["schemas"]["ChannelInfo"];
export type Dashboard = components["schemas"]["Dashboard"];
export type MonthRollup = components["schemas"]["MonthRollup"];
export type ChannelCard = components["schemas"]["ChannelCard"];
export type AwaitingGate = components["schemas"]["AwaitingGate"];
export type StageInfo = components["schemas"]["StageInfo"];
export type CostLine = components["schemas"]["CostLine"];

export { API_BASE };

// For URLs the *browser* follows (links, <img>, downloads) in components that
// may render on the server: never the Docker-internal INTERNAL_API_URL.
export const BROWSER_API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "";
