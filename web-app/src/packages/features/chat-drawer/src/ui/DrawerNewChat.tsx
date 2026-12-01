import React from "react";
import { useDrawerNewChatHook } from "../hook/useDrawerNewChatHook";
import { useTranslation } from "@ming/i18n";
import { Icon } from "@ming/ui-common";

export const DrawerNewChat: React.FC<{ collapsed?: boolean }> = ({
  collapsed = false,
}) => {
  const { t } = useTranslation("chat-drawer");
  const { newChat } = useDrawerNewChatHook();
  return (
    <button
      type="button"
      aria-label={collapsed ? t("collapsed.newChat") : undefined}
      className={`group flex min-h-10 w-full items-center rounded-xl text-left text-sm font-semibold text-slate-600 transition duration-200 hover:bg-white hover:text-slate-900 hover:shadow-sm active:bg-blue-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400 ${collapsed ? "justify-center px-0" : "justify-start gap-4 px-3"}`}
      onClick={newChat}
    >
      <span className="flex h-5 w-5 shrink-0 items-center justify-center text-slate-400 transition group-hover:text-blue-600 group-active:text-blue-600">
        <Icon name="newChat" className="h-[18px] w-[18px]" />
      </span>
      <span className={`min-w-0 overflow-hidden whitespace-nowrap text-left transition-[opacity,max-width] duration-200 ${collapsed ? "max-w-0 flex-none opacity-0" : "max-w-[220px] flex-1 opacity-100"}`} aria-hidden={collapsed}>
        {t("newChat")}
      </span>
    </button>
  );
};
