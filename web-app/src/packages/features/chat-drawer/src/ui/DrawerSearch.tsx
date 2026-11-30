import React from "react";
import { useDrawerSearchHook } from "../hook/useDrawerSearchHook";
import { useTranslation } from "@ming/i18n";
import { DrawerIcon } from "./DrawerIcon";

export const DrawerSearch: React.FC = () => {
  const { t } = useTranslation("chat-drawer");
  const { openSearch } = useDrawerSearchHook();
  return (
    <button
      type="button"
      className="flex w-full items-center gap-3 rounded-xl px-3.5 py-2.5 text-sm font-medium text-slate-600 transition duration-200 hover:translate-x-0.5 hover:bg-white hover:text-slate-900 hover:shadow-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400"
      onClick={openSearch}
    >
      <DrawerIcon name="search" className="h-[18px] w-[18px] text-slate-400" />
      <span className="flex-1">{t("search")}</span>
      <kbd className="rounded-md border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[10px] font-medium text-slate-400">⌕</kbd>
    </button>
  );
};
