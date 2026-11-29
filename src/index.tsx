// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
// If a copy of the MPL was not distributed with this file, You can obtain one at
// https://mozilla.org/MPL/2.0/.

import { definePlugin, routerHook } from "@decky/api";
import { ButtonItem, Navigation, PanelSection, PanelSectionRow, Spinner, staticClasses } from "@decky/ui";
import { FC, useCallback, useEffect, useState } from "react";
import { FaPuzzlePiece } from "react-icons/fa";

import { ListedGame, listGames } from "./api";
import { GamePage } from "./GamePage";
import { patchLibraryPage } from "./LibraryPatch";

const ROUTE = "/shiori-patches/:appid";

const Panel: FC = () => {
  const [games, setGames] = useState<ListedGame[] | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async (force = false) => {
    setLoading(true);
    try {
      setGames((await listGames(force)).games);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const open = (appid: number) => {
    Navigation.CloseSideMenus();
    Navigation.Navigate(`/shiori-patches/${appid}`);
  };

  return (
    <>
      <PanelSection title="Your Games">
        {games === null && <Spinner style={{ height: "24px" }} />}
        {games?.length === 0 && (
          <PanelSectionRow>
            <div style={{ fontSize: "12px", opacity: 0.7 }}>No installed games have patches.</div>
          </PanelSectionRow>
        )}
        {games?.map((g) => (
          <PanelSectionRow key={g.appid}>
            <ButtonItem
              layout="below"
              onClick={() => open(g.appid)}
              description={g.installed > 0 ? `${g.installed} installed` : undefined}
            >
              <div style={{ display: "flex", justifyContent: "space-between", gap: "8px" }}>
                <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{g.name}</span>
                <span style={{ opacity: 0.6 }}>{g.patches}</span>
              </div>
            </ButtonItem>
          </PanelSectionRow>
        ))}
      </PanelSection>
      <PanelSection>
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={loading} onClick={() => load(true)}>
            Refresh
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>
    </>
  );
};

export default definePlugin(() => {
  routerHook.addRoute(ROUTE, GamePage, { exact: true });
  const unpatchLibrary = patchLibraryPage();
  return {
    name: "Shiori Patches",
    titleView: <div className={staticClasses.Title}>Shiori Patches</div>,
    content: <Panel />,
    icon: <FaPuzzlePiece />,
    onDismount() {
      routerHook.removeRoute(ROUTE);
      unpatchLibrary();
    },
  };
});
