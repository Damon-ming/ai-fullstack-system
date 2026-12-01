import React from "react";
import { useDrawerHeaderHook } from "../hook/useDrawerHeaderHook";
import { useTranslation } from "@ming/i18n";
import { Icon } from "@ming/ui-common";

export const DrawerHeader: React.FC<{ collapsed?: boolean }> = ({
  collapsed = false,
}) => {
  const { t } = useTranslation("chat-drawer");
  const { toggle } = useDrawerHeaderHook();

  return (
    <div className={`relative flex h-[68px] shrink-0 items-center ${collapsed ? "justify-center px-0" : "justify-between px-5"}`}>
      <div className={`absolute left-5 flex min-w-0 items-center gap-3 transition-opacity duration-200 ${collapsed ? "pointer-events-none opacity-0" : "opacity-100"}`} aria-hidden={collapsed}>
        <span className="flex h-9 w-9 items-center justify-center rounded-2xl bg-gradient-to-br from-blue-500 to-indigo-600 text-white shadow-md shadow-blue-500/20">
          <Icon name="brand" className="h-5 w-5" />
        </span>
        <strong className="truncate text-[15px] font-semibold tracking-tight text-slate-800">
          {t("header.brand")}
        </strong>
      </div>
      <button
        type="button"
        className={`flex h-9 w-9 items-center justify-center rounded-xl text-slate-500 transition hover:bg-white hover:text-blue-600 hover:shadow-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400 ${collapsed ? "" : "ml-auto"}`}
        onClick={toggle}
        aria-label={collapsed ? t("header.expand") : t("header.collapse")}
      >
        <Icon name="menu" />
      </button>
    </div>
  );
};
