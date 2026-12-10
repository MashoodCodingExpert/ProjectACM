"use client";

import { useEffect, useRef, useState } from "react";
import { api, clearSession } from "@/lib/api";
import { clearLocalDraft } from "@/lib/draft";

/** "Delete my data" with a confirmation dialog that traps focus and closes with Escape. */
export function DeleteData() {
  const dialog = useRef<HTMLDialogElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const [status, setStatus] = useState("");

  useEffect(() => {
    const d = dialog.current;
    const onClose = () => opener.current?.focus();
    d?.addEventListener("close", onClose);
    return () => d?.removeEventListener("close", onClose);
  }, []);

  const confirmDelete = async () => {
    try {
      await api.deleteAccount();
      clearSession();
      clearLocalDraft();
      setStatus("Your data has been deleted.");
    } catch {
      setStatus("We couldn't delete your data. Try again in a minute.");
    } finally {
      dialog.current?.close();
    }
  };

  return (
    <div className="flex flex-col items-start gap-2">
      <button ref={opener} type="button" className="btn btn-secondary" onClick={() => dialog.current?.showModal()}>
        Delete my data
      </button>
      <p role="status">{status}</p>
      <dialog
        ref={dialog}
        aria-labelledby="del-title"
        aria-describedby="del-desc"
        className="panel m-auto max-w-md p-6 text-ink backdrop:bg-black/50"
      >
        <h2 id="del-title" className="mb-2 text-xl font-bold">
          Delete all your data?
        </h2>
        <p id="del-desc" className="mb-4">
          Your answers and plans will be removed and can&apos;t be recovered.
        </p>
        <div className="flex flex-wrap gap-3">
          <button type="button" className="btn btn-secondary" autoFocus onClick={() => dialog.current?.close()}>
            Keep my data
          </button>
          <button type="button" className="btn bg-tomato text-paper" onClick={() => void confirmDelete()}>
            Delete everything
          </button>
        </div>
      </dialog>
    </div>
  );
}
