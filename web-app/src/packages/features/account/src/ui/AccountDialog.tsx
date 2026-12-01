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
  } = useAccountDialogHook();

  if (!open) return null;

  return (
    <Dialog
      onClose={closeDialog}
      labelledBy="account-dialog-title"
      panelClassName="max-w-[440px] p-7 sm:p-8"
    >
      <h2
        id="account-dialog-title"
        className="m-0 text-xl font-semibold tracking-tight text-slate-800"
      >
        {t("dialog.title")}
      </h2>
      <div className="mt-6">
        <TextField
          label={t("dialog.displayName")}
          value={draftNickname}
          maxLength={64}
          autoFocus
          onChange={(event) => setDraftNickname(event.target.value)}
        />
      </div>
      {saveError && <p className="mt-4 text-sm text-red-600">{saveError}</p>}
      <div className="mt-6 flex justify-end gap-3">
        <Button variant="secondary" size="sm" onClick={closeDialog}>
          {t("dialog.cancel")}
        </Button>
        <Button
          cooldownMs={400}
          onClick={() => void save()}
          disabled={saving || !draftNickname.trim()}
        >
          {t("dialog.save")}
        </Button>
      </div>
    </Dialog>
  );
}
