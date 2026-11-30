import React from "react";
import { useDrawerHeaderHook } from "../hook/useDrawerHeaderHook";
import { useTranslation } from "@ming/i18n";
import { DrawerIcon } from "./DrawerIcon";

export const DrawerHeader: React.FC = () => {
  const { t } = useTranslation("chat-drawer");
  const { toggle } = useDrawerHeaderHook();

  return (
    <div className="flex h-[68px] items-center justify-between px-5">
      <div className="flex items-center gap-3">
        <span className="flex h-9 w-9 items-center justify-center rounded-2xl bg-gradient-to-br from-blue-500 to-indigo-600 text-white shadow-md shadow-blue-500/20">
          <DrawerIcon name="brand" className="h-5 w-5" />
        </span>
        <strong className="text-[15px] font-semibold tracking-tight text-slate-800">
          {t("header.brand")}
        </strong>
      </div>
      <button
        type="button"
        className="flex h-8 w-8 items-center justify-center rounded-xl text-slate-400 transition hover:bg-white hover:text-slate-700 hover:shadow-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400"
        onClick={toggle}
        aria-label={t("header.collapse")}
      >
        <DrawerIcon name="collapse" />
      </button>
    </div>
  );
};
