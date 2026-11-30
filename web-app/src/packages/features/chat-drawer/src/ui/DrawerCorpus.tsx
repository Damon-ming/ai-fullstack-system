// chat-drawer/src/ui/DrawerCorpus.tsx
import React from "react";
import { useDrawerCorpusHook } from "../hook/useDrawerCorpusHook";
import { useTranslation } from "@ming/i18n";
import { DrawerIcon } from "./DrawerIcon";

export const DrawerCorpus: React.FC = () => {
  const { t } = useTranslation("chat-drawer");
  const { openCorpus } = useDrawerCorpusHook();

  return (
    <button
      type="button"
      className="flex w-full items-center gap-3 rounded-xl px-3.5 py-2.5 text-sm font-medium text-slate-600 transition duration-200 hover:translate-x-0.5 hover:bg-white hover:text-slate-900 hover:shadow-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400"
      onClick={openCorpus}
    >
      <DrawerIcon name="corpus" className="h-[18px] w-[18px] text-slate-400" />
      {t("corpus.button")}
    </button>
  );
};
