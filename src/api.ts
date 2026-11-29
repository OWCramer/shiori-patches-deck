// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
// If a copy of the MPL was not distributed with this file, You can obtain one at
// https://mozilla.org/MPL/2.0/.

import { addEventListener, callable, removeEventListener } from "@decky/api";
import { useEffect } from "react";

export interface Game {
  appid: number;
  name: string;
  installPath: string;
  library: string;
  buildid: string;
  branch: string | null;
  fullyInstalled: boolean;
  hasPrefix: boolean;
}

export interface ListedGame extends Game {
  patches: number;
  listTitle: string | null;
  installed: number;
}

export interface PatchFile {
  host: string;
  url: string;
  name?: string | null;
  size?: number | null;
  sha256?: string | null;
  installer?: boolean | null;
  dlc?: number | null;
  price?: string | null;
}

export interface Patch {
  id: string;
  name: string;
  kind: string;
  official: boolean;
  by: string;
  source: { site: string; page: string; origin?: string | null };
  version?: string | null;
  languages?: string[];
  adult?: boolean;
  branch?: string | null;
  status?: string;
  verified?: false | { by: string; date: string; engine?: string | null; note?: string | null };
  notes?: string | null;
  files: PatchFile[];
  downloadable: boolean;
  fingerprint: string;
  totalSize: number | null;
}

export interface InstalledPatch {
  id: string;
  name: string;
  version: string | null;
  fingerprint: string;
  installedAt: string;
  method: "files" | "installer";
  files: number;
  changedByInstaller: number;
  updatedSince: boolean;
  replacedFiles: number;
}

export type JobState =
  | { phase: "downloading"; written: number; total: number; part: number; parts: number; host?: string }
  | { phase: "checking" }
  | { phase: "installing"; fraction: number }
  | { phase: "running"; installer: string }
  | { phase: "done" }
  | { phase: "cancelled" }
  | { phase: "failed"; error: string };

export type Job = JobState & { patchId: string; name?: string };

export interface GameDetail {
  appid: number;
  title: string | null;
  game: Game | null;
  patches: Patch[];
  installed: InstalledPatch[];
  job: Job | null;
  repository: string;
}

type Result = { ok: true } | { ok: false; error: string };

export const listGames = callable<[force?: boolean], { games: ListedGame[]; listedGames: number }>("list_games");
export interface Summary {
  patches: number;
  installed: number;
  installedGame: boolean;
  job: Job | null;
}

export const getSummary = callable<[appid: number], Summary>("summary");
export const getGame = callable<[appid: number, force?: boolean], GameDetail>("game");
export const installPatch = callable<[appid: number, patchId: string, localPath?: string | null], Result>("install");
export const cancelJob = callable<[appid: number], boolean>("cancel");
export const removePatch = callable<[appid: number, patchId: string], Result & { needsVerify?: boolean }>("remove");
export const downloadsFolder = callable<[], string>("downloads_folder");

/** Calls `listener` with each progress event the backend sends for `appid`. */
export function useProgress(appid: number, listener: (job: Job) => void) {
  useEffect(() => {
    const handler = addEventListener<[number, Job]>("progress", (id, job) => {
      if (id === appid) listener(job);
    });
    return () => removeEventListener("progress", handler);
  }, [appid, listener]);
}

/** Opens a steam:// link (a store page, Verify Files). @decky/ui types SteamClient.URL as the DOM's URL. */
export function openSteamURL(url: string) {
  (SteamClient.URL as unknown as { ExecuteSteamURL(url: string): void }).ExecuteSteamURL(url);
}
