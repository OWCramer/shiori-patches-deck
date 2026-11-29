// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
// If a copy of the MPL was not distributed with this file, You can obtain one at
// https://mozilla.org/MPL/2.0/.

// A Patches button in a game's Play bar, after Steam's controller and settings buttons, for
// games the list has patches for.
//
// The Play bar is rendered inside a MobX class component that replaces its own render after
// the first one, so a React-tree patch can't reach it. Instead, a small anchor is added to the
// app details' inner container (where HLTB and ProtonDB add theirs, which is reliable), and it
// portals the button into the Play bar's button group. The portal is wrapped in the group's
// own gamepad-navigation context, read from the group's fiber, so the D-pad reaches the
// button like Steam's own: Play → controller → settings → Patches.

import { routerHook } from "@decky/api";
import {
  afterPatch,
  appDetailsClasses,
  createReactTreePatcher,
  findClassModule,
  findInReactTree,
  Focusable,
  Navigation,
} from "@decky/ui";
import { createElement, FC, ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { FaPuzzlePiece } from "react-icons/fa";

import { getSummary, Job, Summary, useProgress } from "./api";

const PATH = "/library/app/:appid";
const KEY = "shiori-patches-anchor";

// Steam's class names: the group (from the play section's module) and its square buttons
// (another module). Steam may load them only when a game page first opens.
let appButtonsClass: string | undefined;
let menuButtonClass: string | undefined;
function playClasses() {
  appButtonsClass ??= (findClassModule((m: any) => m.AppButtons && m.PlaySection) as any)?.AppButtons;
  menuButtonClass ??= (findClassModule((m: any) => m.MenuButton && m.ControllerConfigButton) as any)?.MenuButton;
  return { appButtons: appButtonsClass, menuButton: menuButtonClass };
}

/** The gamepad-navigation context provider just above the group's element, with its value. */
function navContext(group: Element): { Provider: any; value: unknown } | null {
  const key = Object.keys(group).find((k) => k.startsWith("__reactFiber"));
  let fiber = key ? (group as any)[key] : null;
  for (let i = 0; i < 6 && fiber; i++, fiber = fiber.return) {
    // Tag 10 is a context provider; Steam's navigation nodes keep their children in m_rgChildren.
    if (fiber.tag === 10 && fiber.memoizedProps?.value?.m_rgChildren) {
      return { Provider: fiber.type?.Provider ?? fiber.type, value: fiber.memoizedProps.value };
    }
  }
  return null;
}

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

  // Shown for uninstalled games too, so their patches can be looked over before installing.
  if (!summary || (summary.patches === 0 && summary.installed === 0)) return null;

  const open = () => Navigation.Navigate(`/shiori-patches/${appid}`);
  // A green dot when a patch is installed, amber while one installs.
  const dot = summary.job ? "#ffc82c" : summary.installed > 0 ? "#59bf40" : null;

  return (
    // Steam's MenuButton class gives the size, spacing and focus colours; no Decky focus ring,
    // which Steam's own buttons don't have.
    <Focusable className={playClasses().menuButton} noFocusRing onActivate={open} onClick={open}>
      {/* Steam's focus style changes `color` and leaves `fill` white; follow the colour, as
          Steam's own icons do, so the icon turns dark on the white focus background. */}
      <FaPuzzlePiece style={{ fill: "currentColor" }} />
      {dot && <div style={{ position: "absolute", top: "6px", right: "6px", width: "8px", height: "8px", borderRadius: "50%", background: dot }} />}
    </Focusable>
  );
};

/** Renders nothing where it sits; puts the button into the Play bar's group once it exists. */
const Anchor: FC<{ appid: number }> = ({ appid }) => {
  const ref = useRef<HTMLSpanElement>(null);
  const [group, setGroup] = useState<Element | null>(null);

  useEffect(() => {
    const container = ref.current?.closest(`.${appDetailsClasses.InnerContainer}`);
    if (!container) return;
    // The group comes and goes with Steam's own re-renders (installing, playing), so it's
    // looked for again whenever the page's content changes.
    const find = () => {
      const { appButtons } = playClasses();
      const found = appButtons ? container.querySelector(`.${appButtons}`) : null;
      setGroup((current) => (current === found ? current : found));
    };
    find();
    const observer = new MutationObserver(find);
    observer.observe(container, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, []);

  let portal: ReactNode = null;
  if (group) {
    const button = <PatchesButton appid={appid} />;
    const nav = navContext(group);
    portal = createPortal(nav ? createElement(nav.Provider, { value: nav.value }, button) : button, group);
  }
  return (
    <>
      <span ref={ref} style={{ display: "none" }} />
      {portal}
    </>
  );
};

/** Adds the button to every game's library page; returns the function that takes it out. */
export function patchLibraryPage(): () => void {
  const patch = routerHook.addPatch(PATH, (tree: any) => {
    const routeProps = findInReactTree(tree, (x: any) => x?.renderFunc);
    if (!routeProps) return tree;
    const handler = createReactTreePatcher(
      [(node: any) => findInReactTree(node, (x: any) => x?.props?.children?.props?.overview)?.props?.children],
      (_: any, ret: any) => {
        const appid = findInReactTree(ret, (x: any) => x?.props?.overview?.appid)?.props?.overview?.appid;
        const container = findInReactTree(
          ret,
          (x: any) => Array.isArray(x?.props?.children) && x?.props?.className?.includes(appDetailsClasses.InnerContainer),
        )?.props?.children as any[] | undefined;
        if (container && appid && !container.some((c) => c?.key === KEY)) {
          // At the end: the anchor is invisible and unfocusable, so it doesn't move anything.
          container.push(<Anchor key={KEY} appid={appid} />);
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
