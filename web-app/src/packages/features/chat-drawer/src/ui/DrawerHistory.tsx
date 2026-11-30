// web-app/src/packages/features/chat-drawer/src/ui/DrawerHistory.tsx
import React from "react";
import { useDrawerHistoryHook } from "../hook/useDrawerHistoryHook";
import { useTranslation } from "@ming/i18n";
import { Button, Dialog, Icon, useClickThrottle } from "@ming/ui-common";

export const DrawerHistory: React.FC = () => {
  const { t } = useTranslation("chat-drawer");
  const {
    list,
    groups,
    activeConversationId,
    loading,
    selectChat,
    deleteConfirmationId,
    deleteError,
    requestDeleteHistory,
    cancelDeleteHistory,
    confirmDeleteHistory,
    pin,
    unpin,
    hasMore,
    loadMore,
    isLoadingMore,
  } = useDrawerHistoryHook();
  const throttledSelectChat = useClickThrottle(selectChat);
  const throttledPin = useClickThrottle(pin);
  const throttledUnpin = useClickThrottle(unpin);

  // 滚动接近底部时加载下一页：历史会话可能远超首屏加载的 20 条
  const handleScroll = (event: React.UIEvent<HTMLDivElement>) => {
    const { scrollTop, scrollHeight, clientHeight } = event.currentTarget;
    if (hasMore && scrollHeight - scrollTop - clientHeight < 40) {
      loadMore();
    }
  };

  if (loading) {
    return (
      <div className="flex-1 overflow-y-auto px-4 py-4">
        <div className="animate-pulse space-y-3">
          <div className="h-3 w-24 rounded-full bg-slate-200/80" />
          <div className="h-10 rounded-xl bg-slate-100" />
          <div className="h-10 rounded-xl bg-slate-100" />
          <div className="h-10 rounded-xl bg-slate-100" />
        </div>
        <span className="sr-only">{t("history.loading")}</span>
      </div>
    );
  }

  if (list.length === 0) {
    return (
      <div className="flex-1 overflow-y-auto px-4 py-4">
        {deleteError && (
          <p role="alert" className="mb-4 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">
            {deleteError}
          </p>
        )}
      </div>
    );
  }

  return (
    <div className="flex-1 overflow-y-auto" onScroll={handleScroll}>
      <div className="px-4 py-2 text-xs font-semibold uppercase tracking-wide text-gray-400">
        {t("history.title")}{" "}
        <span className="ml-1 text-gray-300">{list.length}</span>
      </div>
      {deleteError && (
        <p role="alert" className="mx-3 mb-2 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">
          {deleteError}
        </p>
      )}
      <nav className="space-y-4 px-3 pb-4">
        {groups.map((group) => (
          <React.Fragment key={group.label}>
            <div className="px-2 pb-1.5 pt-2 text-[10px] font-semibold uppercase tracking-[0.12em] text-slate-400">
              {group.isPinnedGroup ? t("history.pinned") : group.label}
            </div>
            {group.items.map((item) => (
              <div
                key={item.conversationId}
                className={`group flex min-h-10 w-full items-center rounded-xl text-sm transition duration-200 ${
                  activeConversationId === item.conversationId
                    ? "bg-white font-semibold text-blue-700 shadow-sm ring-1 ring-blue-100"
                    : "text-slate-600 hover:bg-white/80 hover:text-slate-900"
                }`}
              >
                <button
                  type="button"
                  onClick={() => throttledSelectChat(item.conversationId)}
                  className="h-full min-w-0 flex-1 truncate px-3 text-left focus-visible:outline-none"
                >
                  {item.title}
                </button>
                {item.isPinned ? (
                  <button
                    type="button"
                    title={t("history.unpin")}
                    aria-label={t("history.unpin")}
                    onClick={() => throttledUnpin(item.conversationId)}
                    className="flex h-8 w-8 items-center justify-center rounded-lg text-blue-600 transition hover:bg-blue-50 hover:text-blue-700"
                  >
                    <Icon name="pin" className="h-4 w-4 fill-blue-100" />
                  </button>
                ) : (
                  <button
                    type="button"
                    title={t("history.pin")}
                    aria-label={t("history.pin")}
                    onClick={() => throttledPin(item.conversationId)}
                    className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-300 opacity-0 transition hover:bg-blue-50 hover:text-blue-600 group-hover:opacity-100 group-focus-within:opacity-100"
                  >
                    <Icon name="pin" className="h-4 w-4" />
                  </button>
                )}
                <button
                  type="button"
                  title={t("history.delete")}
                  aria-label={t("history.delete")}
                  onClick={() => requestDeleteHistory(item.conversationId)}
                  className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-300 opacity-0 transition hover:bg-rose-50 hover:text-rose-600 group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100"
                >
                  <Icon name="trash" className="h-4 w-4" />
                </button>
              </div>
            ))}
          </React.Fragment>
        ))}
      </nav>
      {isLoadingMore && (
        <div className="py-2 text-center text-xs text-gray-400">
          {t("history.loading")}
        </div>
      )}
      {deleteConfirmationId && (
        <Dialog
          role="alertdialog"
          onClose={cancelDeleteHistory}
          labelledBy="history-delete-title"
          describedBy="history-delete-message"
          zIndex={50}
          panelClassName="mx-4 max-w-[420px] p-7"
        >
            <h2
              id="history-delete-title"
              className="text-lg font-semibold text-gray-800"
            >
              {t("history.deleteConfirmTitle")}
            </h2>
            <p
              id="history-delete-message"
              className="mt-2 text-sm text-gray-500"
            >
              {t("history.deleteConfirmMessage")}
            </p>
            <div className="mt-6 flex justify-end gap-3">
              <Button
                variant="secondary"
                size="sm"
                autoFocus
                onClick={cancelDeleteHistory}
              >
                {t("history.cancel")}
              </Button>
              <Button
                variant="danger"
                size="sm"
                cooldownMs={400}
                onClick={confirmDeleteHistory}
              >
                {t("history.confirmDelete")}
              </Button>
            </div>
        </Dialog>
      )}
    </div>
  );
};
