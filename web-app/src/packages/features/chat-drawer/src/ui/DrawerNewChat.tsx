import React from "react";
import { useDrawerNewChatHook } from "../hook/useDrawerNewChatHook";
import { useTranslation } from "@ming/i18n";
import { DrawerIcon } from "./DrawerIcon";

export const DrawerNewChat: React.FC = () => {
  const { t } = useTranslation("chat-drawer");
  const { newChat } = useDrawerNewChatHook();
  return (
    <button
      type="button"
      className="group flex w-full items-center gap-3 rounded-xl bg-white px-3.5 py-2.5 text-sm font-semibold text-slate-700 shadow-sm ring-1 ring-slate-200/70 transition duration-200 hover:-translate-y-0.5 hover:bg-white hover:shadow-md hover:ring-blue-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400"
      onClick={newChat}
    >
      <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-blue-50 text-blue-600 transition group-hover:bg-blue-600 group-hover:text-white">
        <DrawerIcon name="newChat" className="h-4 w-4" />
      </span>
      {t("newChat")}
    </button>
  );
};
