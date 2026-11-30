import React from "react";
import { UPLOAD_ACCEPT } from "@ming/feature-upload-api";
import { useDrawerHeaderHook } from "../hook/useDrawerHeaderHook";
import { useDrawerSearchHook } from "../hook/useDrawerSearchHook";
import { useDrawerNewChatHook } from "../hook/useDrawerNewChatHook";
import { useDrawerUploadHook } from "../hook/useDrawerUploadHook";
import { useDrawerCorpusHook } from "../hook/useDrawerCorpusHook";
import { useTranslation } from "@ming/i18n";
import { DrawerIcon } from "./DrawerIcon";

export const DrawerCollapsed: React.FC = () => {
  const { t } = useTranslation("chat-drawer");
  const { toggle } = useDrawerHeaderHook();
  const { openSearch } = useDrawerSearchHook();
  const { newChat } = useDrawerNewChatHook();
  const { handleUpload } = useDrawerUploadHook();
  const { openCorpus } = useDrawerCorpusHook();

  return (
    <div className="flex flex-col items-center gap-2 py-4">
      <button
        type="button"
        className="mb-2 flex h-10 w-10 items-center justify-center rounded-2xl bg-gradient-to-br from-blue-500 to-indigo-600 text-white shadow-md shadow-blue-500/20 transition hover:-translate-y-0.5"
        onClick={toggle}
        aria-label={t("header.expand")}
      >
        <DrawerIcon name="expand" />
      </button>
      <button
        type="button"
        className="flex h-10 w-10 items-center justify-center rounded-xl text-slate-500 transition hover:bg-white hover:text-blue-600 hover:shadow-sm"
        onClick={newChat}
        aria-label={t("collapsed.newChat")}
      >
        <DrawerIcon name="newChat" />
      </button>
      <button
        type="button"
        className="flex h-10 w-10 items-center justify-center rounded-xl text-slate-500 transition hover:bg-white hover:text-blue-600 hover:shadow-sm"
        onClick={openSearch}
        aria-label={t("search")}
      >
        <DrawerIcon name="search" />
      </button>
      <button
        type="button"
        className="flex h-10 w-10 items-center justify-center rounded-xl text-slate-500 transition hover:bg-white hover:text-blue-600 hover:shadow-sm"
        onClick={openCorpus}
        aria-label={t("corpus.button")}
      >
        <DrawerIcon name="corpus" />
      </button>
      <label
        className="flex h-10 w-10 cursor-pointer items-center justify-center rounded-xl text-slate-500 transition hover:bg-white hover:text-blue-600 hover:shadow-sm"
        aria-label={t("collapsed.upload")}
      >
        <DrawerIcon name="upload" />
        <input
          hidden
          multiple
          type="file"
          accept={UPLOAD_ACCEPT}
          onChange={(event) => handleUpload(event.target.files)}
        />
      </label>
    </div>
  );
};
