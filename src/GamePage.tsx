// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
// If a copy of the MPL was not distributed with this file, You can obtain one at
// https://mozilla.org/MPL/2.0/.

import { openFilePicker, toaster } from "@decky/api";
import {
  ConfirmModal,
  DialogButton,
  Field,
  Focusable,
  Navigation,
  PanelSection,
  ProgressBarWithInfo,
  showModal,
  SteamSpinner,
  useParams,
} from "@decky/ui";
import { FC, ReactNode, useCallback, useEffect, useState } from "react";

import {
  cancelJob,
  downloadsFolder,
  GameDetail,
  getGame,
  installPatch,
  InstalledPatch,
  Job,
  openSteamURL,
  Patch,
  removePatch,
  useProgress,
} from "./api";
import { jobProgress, patchSummary } from "./format";

const row = { display: "flex", gap: "8px", flexWrap: "wrap" as const, marginTop: "6px" };
const small = { minWidth: "0", width: "auto", padding: "6px 14px" };

const Buttons: FC<{ children: ReactNode }> = ({ children }) => (
  <Focusable style={row} flow-children="horizontal">
    {children}
  </Focusable>
);

const Button: FC<{ onClick: () => void; disabled?: boolean; children: ReactNode }> = ({ onClick, disabled, children }) => (
  <DialogButton style={small} onClick={onClick} disabled={disabled}>
    {children}
  </DialogButton>
);

const JobProgress: FC<{ job: Job; onCancel: () => void }> = ({ job, onCancel }) => {
  const progress = jobProgress(job);
  return (
    <div style={{ marginTop: "6px" }}>
      <ProgressBarWithInfo nProgress={progress.value} indeterminate={progress.value === undefined} sOperationText={progress.text} />
      <Buttons>
        <Button onClick={onCancel}>Cancel</Button>
      </Buttons>
    </div>
  );
};

export const GamePage: FC = () => {
  const { appid: param } = useParams<{ appid: string }>();
  const appid = Number(param);
  const [detail, setDetail] = useState<GameDetail | null>(null);
  const [job, setJob] = useState<Job | null>(null);

  const load = useCallback(async (force = false) => {
    const d = await getGame(appid, force);
    setDetail(d);
    setJob(d.job);
  }, [appid]);

  useEffect(() => {
    load();
  }, [load]);

  useProgress(appid, useCallback((event: Job) => {
    if (event.phase === "done" || event.phase === "failed" || event.phase === "cancelled") {
      setJob(null);
      if (event.phase === "done") toaster.toast({ title: "Patch Installed", body: event.name ?? detail?.game?.name ?? "" });
      if (event.phase === "failed") toaster.toast({ title: "Couldn't Install Patch", body: event.error });
      load();
    } else {
      setJob(event);
    }
  }, [load, detail]));

  if (!detail) {
    return <SteamSpinner />;
  }
  const { game } = detail;
  const installedByID = new Map(detail.installed.map((p) => [p.id, p]));
  const listedIDs = new Set(detail.patches.map((p) => p.id));
  const unlisted = detail.installed.filter((p) => !listedIDs.has(p.id));

  const install = async (patch: Patch, localPath?: string) => {
    setJob(localPath
      ? { phase: "installing", fraction: 0, patchId: patch.id, name: patch.name }
      : { phase: "downloading", written: 0, total: patch.totalSize ?? 0, part: 1, parts: patch.files.length, patchId: patch.id, name: patch.name });
    const result = await installPatch(appid, patch.id, localPath ?? null);
    if (!result.ok) {
      setJob(null);
      toaster.toast({ title: "Couldn't Install Patch", body: result.error });
    }
  };
  const cancel = () => cancelJob(appid);

  const installFromFile = async (patch: Patch) => {
    try {
      const picked = await openFilePicker(0 as never, await downloadsFolder(), true, true, undefined,
        ["zip", "7z", "rar", "exe", "rpa", "xp3", "001"]);
      if (picked?.realpath) await install(patch, picked.realpath);
    } catch {
      // Closed without choosing.
    }
  };

  const remove = (installed: InstalledPatch) => {
    showModal(
      <ConfirmModal
        strTitle={`Remove ${installed.name}?`}
        strDescription={installed.method === "installer"
          ? "Files the installer added are deleted. Files it changed are restored by Steam's Verify Files."
          : "The game's original files are put back."}
        strOKButtonText="Remove"
        onOK={async () => {
          const result = await removePatch(appid, installed.id);
          if (!result.ok) {
            toaster.toast({ title: "Couldn't Remove Patch", body: result.error });
          } else if (result.needsVerify) {
            openSteamURL(`steam://validate/${appid}`);
          }
          load();
        }}
      />,
    );
  };

  const busy = job !== null;

  return (
    <div style={{ marginTop: "40px", height: "calc(100% - 40px)", overflowY: "scroll", padding: "0 2.8vw 24px" }}>
      <h2 style={{ marginBottom: "4px" }}>{game?.name ?? detail.title ?? `App ${appid}`}</h2>
      {!game && <div style={{ opacity: 0.7 }}>Install the game to install its patches.</div>}
      {game && !game.fullyInstalled && <div>Steam is updating this game.</div>}

      {detail.installed.length > 0 && (
        <PanelSection title="Installed">
          {detail.installed.map((p) => (
            <Field
              key={p.id}
              label={p.name}
              description={installedStatus(p)}
              bottomSeparator="standard"
              childrenLayout="below"
            >
              {job?.patchId === p.id ? <JobProgress job={job} onCancel={cancel} /> : <Buttons>
                {(p.updatedSince || p.replacedFiles > 0) && detail.patches.find((l) => l.id === p.id)?.downloadable && (
                  <Button disabled={busy} onClick={() => install(detail.patches.find((l) => l.id === p.id)!)}>Reinstall</Button>
                )}
                <Button disabled={busy} onClick={() => remove(p)}>Remove</Button>
              </Buttons>}
            </Field>
          ))}
          {unlisted.length > 0 && <div style={{ fontSize: "12px", opacity: 0.6 }}>Some installed patches are no longer listed.</div>}
        </PanelSection>
      )}

      <PanelSection title="Patches">
        {detail.patches.length === 0 && <div>No Patches</div>}
        {detail.patches.map((patch) => (
          <PatchRow
            key={patch.id}
            patch={patch}
            installed={installedByID.get(patch.id)}
            branch={game?.branch ?? null}
            canInstall={!!game?.fullyInstalled && !busy}
            job={job?.patchId === patch.id && !installedByID.has(patch.id) ? job : null}
            onCancel={cancel}
            onInstall={() => install(patch)}
            onInstallFile={() => installFromFile(patch)}
          />
        ))}
      </PanelSection>

      <Buttons>
        <Button onClick={() => load(true)}>Refresh</Button>
        <Button onClick={() => Navigation.NavigateToExternalWeb(`${detail.repository}/blob/main/patches/${appid}.json`)}>Patch List</Button>
      </Buttons>
    </div>
  );
};

function installedStatus(p: InstalledPatch): string {
  if (p.replacedFiles > 0) return `Steam replaced ${p.replacedFiles} ${p.replacedFiles === 1 ? "file" : "files"}`;
  if (p.updatedSince) return "The game was updated since";
  const date = p.installedAt ? new Date(p.installedAt).toLocaleDateString() : "";
  return [p.version, date].filter(Boolean).join(" · ");
}

const PatchRow: FC<{
  patch: Patch;
  installed?: InstalledPatch;
  branch: string | null;
  canInstall: boolean;
  job: Job | null;
  onCancel: () => void;
  onInstall: () => void;
  onInstallFile: () => void;
}> = ({ patch, installed, branch, canInstall, job, onCancel, onInstall, onInstallFile }) => {
  const file = patch.files[0];
  const notes: string[] = [];
  if (patch.branch && patch.branch !== branch) notes.push(`Needs the “${patch.branch}” beta`);
  if (patch.status === "dead") notes.push("Link may be down");
  if (patch.verified) notes.push(`Tested by ${patch.verified.by}`);
  if (patch.notes) notes.push(patch.notes);
  const isUpdate = installed && installed.fingerprint !== patch.fingerprint;

  return (
    <Field
      label={patch.name}
      description={
        <>
          <div>{patchSummary(patch)}</div>
          {notes.length > 0 && <div style={{ opacity: 0.7 }}>{notes.join(" · ")}</div>}
        </>
      }
      bottomSeparator="standard"
      childrenLayout="below"
    >
      {job ? <JobProgress job={job} onCancel={onCancel} /> : <Buttons>
        {patch.downloadable && (!installed || isUpdate) && (
          <Button disabled={!canInstall} onClick={onInstall}>{isUpdate ? "Update" : "Install"}</Button>
        )}
        {file?.host === "steam" && file.dlc && (
          <Button onClick={() => openSteamURL(`steam://store/${file.dlc}`)}>View DLC</Button>
        )}
        {(file?.host === "store" || file?.host === "page") && (
          <Button onClick={() => Navigation.NavigateToExternalWeb(file.url)}>
            {file.host === "store" ? (file.price ? `Shop · ${file.price}` : "Shop") : "Open Page"}
          </Button>
        )}
        {!patch.downloadable && file?.host !== "steam" && (
          <Button disabled={!canInstall} onClick={onInstallFile}>Install from File…</Button>
        )}
        <Button onClick={() => Navigation.NavigateToExternalWeb(patch.source.page)}>Source</Button>
      </Buttons>}
    </Field>
  );
};
