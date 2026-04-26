import createClient from "openapi-fetch";
import type { paths, components } from "./api-types";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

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
