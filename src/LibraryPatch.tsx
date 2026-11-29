// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
// If a copy of the MPL was not distributed with this file, You can obtain one at
// https://mozilla.org/MPL/2.0/.

// A Patches button in a game's Play bar, beside Steam's controller and settings buttons, for
// games the list has patches for. Steam builds that bar five components below the library
// route (details → sections → play section → action row), so the route's renderFunc is
// patched through each level with Decky's tree patcher, and the button goes into the row's
// AppButtons group, styled with Steam's own MenuButton class.

import { routerHook } from "@decky/api";
import { afterPatch, createReactTreePatcher, findClassModule, findInReactTree, Focusable, Navigation } from "@decky/ui";
import { FC, useCallback, useEffect, useState } from "react";
import { FaPuzzlePiece } from "react-icons/fa";

import { getSummary, Job, Summary, useProgress } from "./api";

const PATH = "/library/app/:appid";
const KEY = "shiori-patches-button";

type PlayClasses = { AppButtons: string; MenuButton: string };
const playClasses = findClassModule((m: any) => m.AppButtons && m.MenuButton && m.PlaySection) as PlayClasses | undefined;

const PatchesButton: FC<{ appid: number }> = ({ appid }) => {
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

  const open = () => Navigation.Navigate(`/shiori-patches/${appid}`);
  // A green dot when a patch is installed, amber while one installs.
  const dot = summary.job ? "#ffc82c" : summary.installed > 0 ? "#59bf40" : null;

  return (
    <Focusable
      className={playClasses?.MenuButton}
      style={{ position: "relative", display: "flex", alignItems: "center", justifyContent: "center", width: "48px", height: "48px", boxSizing: "border-box" }}
      onActivate={open}
      onClick={open}
    >
      <FaPuzzlePiece size={22} />
      {dot && (
        <div style={{ position: "absolute", top: "6px", right: "6px", width: "8px", height: "8px", borderRadius: "50%", background: dot }} />
      )}
    </Focusable>
  );
};

// Each step finds the next component down: first the details under the route, then the
// sections, play section and action row (each takes `overview` and `setSections`).
const toDetails = (node: any) => findInReactTree(node, (x: any) => x?.props?.children?.props?.overview)?.props?.children;
const toNextSection = (node: any) => findInReactTree(node, (x: any) => x?.type && x?.props?.overview && x?.props?.setSections);

/** Adds the button to every game's library page; returns the function that takes it out. */
export function patchLibraryPage(): () => void {
  if (!playClasses) {
    console.warn("[Shiori Patches] Steam's Play bar classes weren't found; no library button.");
    return () => {};
  }
  const patch = routerHook.addPatch(PATH, (tree: any) => {
    const routeProps = findInReactTree(tree, (x: any) => x?.renderFunc);
    if (!routeProps) return tree;
    const handler = createReactTreePatcher(
      [toDetails, toNextSection, toNextSection, toNextSection, toNextSection],
      (args: any[], ret: any) => {
        const group = findInReactTree(ret, (x: any) => x?.props?.className?.includes?.(playClasses.AppButtons) && x?.props?.children);
        const overview = args?.[0]?.overview;
        if (!group || !overview?.appid) return ret;
        const children = Array.isArray(group.props.children) ? group.props.children : [group.props.children];
        if (!children.some((c: any) => c?.key === KEY)) {
          group.props.children = [<PatchesButton key={KEY} appid={overview.appid} />, ...children];
        }
        return ret;
      },
      "ShioriPatches",
    );
    afterPatch(routeProps, "renderFunc", handler);
    return tree;
  });
  return () => routerHook.removePatch(PATH, patch);
}
