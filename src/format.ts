// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
// If a copy of the MPL was not distributed with this file, You can obtain one at
// https://mozilla.org/MPL/2.0/.

import type { Job, Patch } from "./api";

export function bytes(n: number | null | undefined): string {
  if (!n || n <= 0) return "";
  const units = ["bytes", "KB", "MB", "GB"];
  let value = n;
  let unit = 0;
  while (value >= 1000 && unit < units.length - 1) {
    value /= 1000;
    unit++;
  }
  return `${value >= 100 || unit === 0 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`;
}

const KINDS: Record<string, string> = {
  adult: "18+ Restoration",
  translation: "Translation",
  update: "Update",
  restoration: "Restoration",
  voice: "Voices",
  other: "Patch",
};

export function kind(patch: Patch): string {
  return KINDS[patch.kind] ?? "Patch";
}

const LANGUAGES = typeof Intl !== "undefined" && "DisplayNames" in Intl ? new Intl.DisplayNames(["en"], { type: "language" }) : null;

export function languages(codes: string[] | undefined): string {
  return (codes ?? []).map((c) => LANGUAGES?.of(c) ?? c).join(", ");
}

export function patchSummary(patch: Patch): string {
  const parts = [kind(patch), patch.official ? `Official · ${patch.by}` : patch.by];
  const size = bytes(patch.totalSize);
  if (size) parts.push(size);
  const langs = languages(patch.languages);
  if (langs && patch.kind === "translation") parts.push(langs);
  return parts.join(" · ");
}

/** The progress bar's value (0–100) and its line of text. */
export function jobProgress(job: Job): { value: number | undefined; text: string } {
  switch (job.phase) {
    case "downloading": {
      const part = job.parts > 1 ? `Part ${job.part} of ${job.parts} · ` : "";
      const amount = job.total > 0 ? `${bytes(job.written)} of ${bytes(job.total)}` : bytes(job.written) || "Starting";
      return { value: job.total > 0 ? (job.written / job.total) * 100 : undefined, text: `Downloading · ${part}${amount}` };
    }
    case "checking":
      return { value: undefined, text: "Checking" };
    case "installing":
      return { value: job.fraction * 100, text: "Installing" };
    case "running":
      return { value: undefined, text: `Running ${job.installer}` };
    default:
      return { value: undefined, text: "" };
  }
}
