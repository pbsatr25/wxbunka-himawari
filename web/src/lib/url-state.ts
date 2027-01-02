"use client";

import { parseAsString, parseAsStringLiteral, useQueryState } from "nuqs";

/** View settings live in the address, so a link opens the same view. */
export const useCompareSeason = () => useQueryState("compare", parseAsStringLiteral(["2015_16", "2023_24", "2024_25"] as const).withDefault("2015_16"));
export const useLayer = () => useQueryState("layer", parseAsStringLiteral(["status", "onset", "rain"] as const).withDefault("status"));
export const useArea = () => useQueryState("area", parseAsStringLiteral(["farm", "all"] as const).withDefault("farm"));
export const useSelectedRegency = () => useQueryState("regency", parseAsString.withOptions({ history: "push" }));
