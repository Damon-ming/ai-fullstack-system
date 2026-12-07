// web-app/src/packages/features/chat-drawer/src/hook/useDrawerHistoryHook.ts
import { useState } from "react";
import { useTranslation } from "@ming/i18n";
import { useHistory, useSelectConversation } from "@ming/feature-history-api";
import { useHistoryStore } from "@ming/store/biz/history-state";
import { getNetMessage } from "@ming/biz-common-net-messages";

export function useDrawerHistoryHook() {
  const { t } = useTranslation("chat-drawer");
  const activeConversationId = useHistoryStore((s) => s.activeConversationId);
  const setActiveConversationId = useHistoryStore(
    (s) => s.setActiveConversationId,
  );
  const [deleteConfirmationId, setDeleteConfirmationId] = useState<
    string | null
  >(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const {
    list,
    groups,
    remove,
    pin,
    unpin,
    hasMore,
    loadMore,
    isLoadingMore,
    loading,
  } = useHistory();

  const selectChat = useSelectConversation();

  const deleteHistory = async (id: string) => {
    setDeleteError(null);
    try {
      await remove(id);
      // 只在服务端确认删除后清空当前会话，避免拒绝删除时丢失本地上下文。
      if (activeConversationId === id) setActiveConversationId(null);
    } catch (error) {
      const failure = error as {
        source?: "server" | "http" | "client";
        code?: number;
        data?: { error_msg?: unknown } | null;
      };
      const serverMessage = failure.data?.error_msg;
      const message =
        typeof serverMessage === "string"
          ? serverMessage
          : (getNetMessage(failure.source, failure.code) ??
            t("history.deleteFailed"));
      setDeleteError(message);
    }
  };

  const requestDeleteHistory = (id: string) => {
    setDeleteError(null);
    setDeleteConfirmationId(id);
  };

  const cancelDeleteHistory = () => {
    setDeleteConfirmationId(null);
  };

  const confirmDeleteHistory = () => {
    if (!deleteConfirmationId) return;
    void deleteHistory(deleteConfirmationId);
    setDeleteConfirmationId(null);
  };

  return {
    list,
    groups,
    activeConversationId,
    loading,
    selectChat,
    deleteHistory,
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
  };
}
