// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
// If a copy of the MPL was not distributed with this file, You can obtain one at
// https://mozilla.org/MPL/2.0/.

// A Patches row on a game's library page, for games the list has patches for. It's put into
// Steam's page the way other Decky plugins (HLTB, ProtonDB) do it: after the route's
// renderFunc runs, the row is spliced into the details' inner container, just before the
// section holding the game's overview.

import { routerHook } from "@decky/api";
import {
  afterPatch,
  appDetailsClasses,
  createReactTreePatcher,
  DialogButton,
  findInReactTree,
  Focusable,
  Navigation,
} from "@decky/ui";
import { FC, useCallback, useEffect, useState } from "react";
import { FaPuzzlePiece } from "react-icons/fa";

import { getSummary, Job, Summary, useProgress } from "./api";

const PATH = "/library/app/:appid";
const KEY = "shiori-patches-row";

const PatchesRow: FC<{ appid: number }> = ({ appid }) => {
  const [summary, setSummary] = useState<Summary | null>(null);

  const load = useCallback(() => {
    getSummary(appid).then(setSummary).catch(() => setSummary(null));
  }, [appid]);
  useEffect(load, [load]);

  useProgress(appid, useCallback((job: Job) => {
    if (job.phase === "done" || job.phase === "failed" || job.phase === "cancelled") load();
    else setSummary((s) => (s ? { ...s, job } : s));
  }, [load]));

  if (!summary || !summary.installedGame || (summary.patches === 0 && summary.installed === 0)) return null;

  const detail = summary.job
    ? "Installing…"
    : summary.installed > 0
      ? `${summary.installed} installed`
      : `${summary.patches} available`;

  return (
    <Focusable style={{ margin: "12px 2.8vw 0", display: "flex" }}>
      <DialogButton
        style={{ width: "auto", minWidth: 0, display: "flex", alignItems: "center", gap: "10px", padding: "8px 16px" }}
        onClick={() => Navigation.Navigate(`/shiori-patches/${appid}`)}
      >
        <FaPuzzlePiece />
        <span>Patches</span>
        <span style={{ opacity: 0.6 }}>{detail}</span>
      </DialogButton>
    </Focusable>
  );
};

/** Adds the row to every game's library page; returns the function that takes it out. */
export function patchLibraryPage(): () => void {
  const patch = routerHook.addPatch(PATH, (tree: any) => {
    const routeProps = findInReactTree(tree, (x: any) => x?.renderFunc);
    if (!routeProps) return tree;
    let appid = 0;
    const handler = createReactTreePatcher(
      [
        (node: any) => {
          const children = findInReactTree(node, (x: any) => x?.props?.children?.props?.overview)?.props?.children;
          appid = children?.props?.overview?.appid ?? 0;
          return children;
        },
      ],
      (_: any, ret: any) => {
        const container = findInReactTree(
          ret,
          (x: any) => Array.isArray(x?.props?.children) && x?.props?.className?.includes(appDetailsClasses.InnerContainer),
        )?.props?.children as any[] | undefined;
        if (!container || !appid || container.some((c) => c?.key === KEY)) return ret;
        // Before the overview section, where HLTB puts its stats; at the end when Steam's
        // layout has changed and that section can't be found.
        const index = container.findIndex((c) => c?.props?.children?.props?.overview !== undefined && c?.props?.navRef !== undefined);
        container.splice(index > -1 ? index : container.length, 0, <PatchesRow key={KEY} appid={appid} />);
        return ret;
      },
    );
    afterPatch(routeProps, "renderFunc", handler);
    return tree;
  });
  return () => routerHook.removePatch(PATH, patch);
}
