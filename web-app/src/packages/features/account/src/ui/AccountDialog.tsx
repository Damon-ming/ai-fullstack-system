// account/src/ui/AccountDialog.tsx
import React from "react";
import { useAccountDialogHook } from "../hook/useAccountDialogHook";
import { useTranslation } from "@ming/i18n";
import { Button, Dialog, TextField } from "@ming/ui-common";

/**
 * 账户资料编辑弹窗 —— 纯展示组件。
 * 状态与保存编排由 useAccountDialogHook 提供，ui/ 层只做 JSX 渲染。
 */
export function AccountDialog() {
  const { t } = useTranslation("account");
  const {
    open,
    draftNickname,
    setDraftNickname,
    closeDialog,
    save,
    saveError,
    saving,
    logout,
    logoutError,
  } = useAccountDialogHook();

  if (!open) return null;

  return (
    <Dialog onClose={closeDialog} labelledBy="account-dialog-title" panelClassName="max-w-[440px] p-7 sm:p-8">
        <h2 id="account-dialog-title" className="m-0 text-xl font-semibold tracking-tight text-slate-800">
          {t("dialog.title")}
        </h2>
        <p className="mb-6 mt-2 text-sm leading-relaxed text-slate-400">{t("dialog.hint")}</p>
        <TextField
          label={t("dialog.displayName")}
          value={draftNickname}
          maxLength={64}
          autoFocus
          onChange={(event) => setDraftNickname(event.target.value)}
        />
        {saveError && <p className="mt-4 text-sm text-red-600">{saveError}</p>}
        {logoutError && (
          <p className="mt-4 text-sm text-red-600">{logoutError}</p>
        )}
        <div className="mt-5 flex justify-between gap-3">
          <Button
            variant="ghost"
            size="sm"
            onClick={() => void logout()}
            className="text-rose-600 hover:bg-rose-50 hover:text-rose-700"
          >
            {t("dialog.logout")}
          </Button>
          <div className="flex gap-3">
            <Button
              variant="secondary"
              size="sm"
              onClick={closeDialog}
            >
              {t("dialog.cancel")}
            </Button>
            <Button
              onClick={() => void save()}
              disabled={saving || !draftNickname.trim()}
            >
              {t("dialog.save")}
            </Button>
          </div>
        </div>
    </Dialog>
  );
}
