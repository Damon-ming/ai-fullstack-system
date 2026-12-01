import React from "react";
import { useDrawerAccountHook } from "../hook/useDrawerAccountHook";
import { useTranslation } from "@ming/i18n";

export const DrawerAccount: React.FC<{ collapsed?: boolean }> = ({
  collapsed = false,
}) => {
  const { t } = useTranslation("chat-drawer");
  const { account, openAccount } = useDrawerAccountHook();
  return (
    <button
      type="button"
      aria-label={collapsed ? `${account.nickname} · ${t("account.settings")}` : undefined}
      title={collapsed ? account.nickname : undefined}
      className={`group flex min-h-[68px] w-full items-center text-left transition duration-200 hover:-translate-y-0.5 hover:bg-white/90 hover:shadow-sm active:scale-[0.98] active:bg-blue-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-400 ${collapsed ? "justify-center px-0" : "gap-3 px-3"}`}
      onClick={() => openAccount(account.nickname)}
    >
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-gradient-to-br from-blue-100 to-indigo-100 text-sm font-semibold text-blue-700 ring-1 ring-white shadow-sm transition duration-200 group-hover:scale-105 group-hover:shadow-md group-active:scale-95">
        {account.avatarText}
      </span>
      <span className={`min-w-0 flex-col gap-0.5 overflow-hidden whitespace-nowrap transition-[opacity,max-width] duration-200 ${collapsed ? "flex-none max-w-0 opacity-0" : "flex-1 opacity-100"}`} aria-hidden={collapsed}>
        <strong className="truncate text-sm font-semibold text-slate-800">
          {account.nickname}
        </strong>
        <small className="text-xs text-slate-400">{t("account.settings")}</small>
      </span>
    </button>
  );
};
