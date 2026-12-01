import React from "react";
import { useDrawerAccountHook } from "../hook/useDrawerAccountHook";
import { useTranslation } from "@ming/i18n";
import { Icon } from "@ming/ui-common";

export const DrawerAccount: React.FC<{ collapsed?: boolean }> = ({
  collapsed = false,
}) => {
  const { t } = useTranslation("chat-drawer");
  const { account, openAccount } = useDrawerAccountHook();
  return (
    <button
      type="button"
      aria-label={`${account.nickname} · ${t("account.settings")}`}
      title={collapsed ? account.nickname : undefined}
      className={`group flex h-[68px] min-h-[68px] w-full items-center text-left transition-colors duration-200 hover:bg-white/90 active:bg-blue-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-400 ${collapsed ? "justify-center px-0" : "justify-start gap-3 px-3"}`}
      onClick={() => openAccount(account.nickname)}
    >
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-gradient-to-br from-blue-100 to-indigo-100 text-sm font-semibold text-blue-700 ring-1 ring-white shadow-sm transition-shadow duration-200 group-hover:shadow-md">
        {account.avatarText}
      </span>
      <span
        className={`min-w-0 overflow-hidden whitespace-nowrap text-sm font-semibold text-slate-800 transition-[opacity,max-width] duration-200 ${collapsed ? "max-w-0 flex-none opacity-0" : "flex-1 opacity-100"}`}
        aria-hidden={collapsed}
      >
        <strong className="block truncate">{account.nickname}</strong>
      </span>
      {!collapsed && (
        <Icon
          name="chevronRight"
          className="ml-auto h-4 w-4 shrink-0 text-slate-400 transition-colors group-hover:text-slate-600"
        />
      )}
    </button>
  );
};
