import React from "react";
import { useDrawerAccountHook } from "../hook/useDrawerAccountHook";
import { useTranslation } from "@ming/i18n";

export const DrawerAccount: React.FC = () => {
  const { t } = useTranslation("chat-drawer");
  const { account, openAccount } = useDrawerAccountHook();
  return (
    <button
      type="button"
      className="flex w-full items-center gap-3 px-5 py-4 text-left transition duration-200 hover:bg-white/80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-400"
      onClick={() => openAccount(account.nickname)}
    >
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-gradient-to-br from-blue-100 to-indigo-100 text-sm font-semibold text-blue-700 ring-1 ring-white shadow-sm">
        {account.avatarText}
      </span>
      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
        <strong className="truncate text-sm font-semibold text-slate-800">
          {account.nickname}
        </strong>
        <small className="text-xs text-slate-400">{t("account.settings")}</small>
      </span>
      <span className="text-slate-400">›</span>
    </button>
  );
};
