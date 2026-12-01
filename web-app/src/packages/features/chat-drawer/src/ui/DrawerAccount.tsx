// web-app/src/packages/features/chat-drawer/src/ui/DrawerAccount.tsx
import React from "react";
import { useDrawerAccountHook } from "../hook/useDrawerAccountHook";
import { useTranslation } from "@ming/i18n";
import { Button } from "@ming/ui-common";

export const DrawerAccount: React.FC<{ collapsed?: boolean }> = ({
  collapsed = false,
}) => {
  const { t } = useTranslation("chat-drawer");
  const { account, openAccount, logout, logoutError, loggingOut } =
    useDrawerAccountHook();
  return (
    <div className="relative">
      {logoutError && !collapsed && (
        <p
          role="alert"
          className="absolute bottom-full left-3 right-3 z-20 mb-2 rounded-lg border border-rose-100 bg-white px-3 py-2 text-xs text-rose-600 shadow-lg"
        >
          {logoutError}
        </p>
      )}
      <div
        className={`flex h-[68px] min-h-[68px] w-full items-center transition-colors duration-200 hover:bg-white/90 ${collapsed ? "justify-center px-0" : "gap-2 px-3"}`}
      >
        <button
          type="button"
          aria-label={`${account.nickname} · ${t("account.settings")}`}
          title={collapsed ? account.nickname : undefined}
          className={`group flex h-full min-w-0 items-center rounded-lg text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-400 ${collapsed ? "justify-center" : "flex-1 gap-3"}`}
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
        </button>
        {!collapsed && (
          <Button
            variant="dangerGhost"
            size="sm"
            cooldownMs={400}
            disabled={loggingOut}
            onClick={() => void logout()}
            className="shrink-0 px-2.5 text-xs"
          >
            {t("account.logout")}
          </Button>
        )}
      </div>
    </div>
  );
};
