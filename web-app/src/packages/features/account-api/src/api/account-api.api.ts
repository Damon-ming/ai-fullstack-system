// account-api/src/api/account-api.api.ts
/**
 * 账号模块对外 API —— 仅做 re-export，不包含实现。
 */

export {
  useAccount,
  useAccountDialogHook,
  useAccountLogoutHook,
  useLoginPageHook,
  login,
  reloginWithPassword,
  createAuthInterceptors,
  invalidateLocalSession,
  useSessionInvalidation,
  validatePhone,
  validatePassword,
  validateLoginForm,
} from "@ming/feature-account";
export { LoginPage, AccountDialog } from "@ming/feature-account";
export type {
  AccountProfile,
  ValidationResult,
  LoginStatus,
} from "@ming/feature-account";
