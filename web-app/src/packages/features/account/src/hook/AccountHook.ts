// web-app/src/packages/features/account/src/hook/AccountHook.ts
/**
 * 账号 Hook 层 —— 业务编排 + 状态管理 + 输入校验。
 *
 * 职责：
 *   - 用户资料状态（服务端为唯一数据源）
 *   - Token 生命周期编排：读缓存 → 判断 → 调 API → 写缓存
 *   - 登录页表单状态 + 输入校验（校验规则与服务端一致）
 *   - 通过 api/ 层调用网络和持久化，不直接依赖 biz-common-storage 实现
 */
import { useCallback, useEffect, useState } from "react";
import { createLogger } from "@ming/core-log";
import { i18n } from "@ming/i18n";
import { getNetMessage } from "@ming/biz-common-net-messages";
import {
  login as loginApi,
  fetchProfile,
  updateProfile,
  getStoredToken,
  setStoredToken,
  clearStoredToken,
  clearEncryptionSession,
} from "../api";
import type { LoginRequest } from "../api";
import { useAccountStore } from "@ming/store/biz/account-state";
import type { AccountState } from "@ming/store/biz/account-state";

const log = createLogger("account/hook");

function getAccountErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof Error) return error.message;
  if (error && typeof error === "object") {
    const data = "data" in error ? error.data : undefined;
    const status = error as {
      source?: "server" | "http" | "client";
      code?: number;
    };
    if (
      data &&
      typeof data === "object" &&
      "error_msg" in data &&
      typeof data.error_msg === "string"
    ) {
      return data.error_msg;
    }
    const networkMessage = getNetMessage(status.source, status.code);
    if (networkMessage) return networkMessage;
  }
  return fallback;
}

// ---------------------------------------------------------------------------
// 校验规则 —— 与服务端保持一致（服务端: app-server/.../account/schemas/bean.py）
// ---------------------------------------------------------------------------

/** 手机号：可选 + 前缀，6-20 位数字 */
const _PHONE_PATTERN = /^\+?\d{6,20}$/;

/** 密码：≥8 位，含大小写字母、数字、. 或 _ 至少一个，最长 64 位 */
const _PASSWORD_PATTERN = /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[._]).{8,64}$/;

export interface ValidationResult {
  valid: boolean;
  error: string;
}

/** 校验手机号格式 */
export function validatePhone(phone: string): ValidationResult {
  if (!phone.trim()) {
    return { valid: false, error: "请输入手机号" };
  }
  if (!_PHONE_PATTERN.test(phone.trim())) {
    return {
      valid: false,
      error: "手机号格式错误（6-20 位数字，可选 + 前缀）",
    };
  }
  return { valid: true, error: "" };
}

/** 校验密码强度 */
export function validatePassword(password: string): ValidationResult {
  if (!password) {
    return { valid: false, error: "请输入密码" };
  }
  if (password.length < 8) {
    return { valid: false, error: "密码至少 8 位" };
  }
  if (password.length > 64) {
    return { valid: false, error: "密码最长 64 位" };
  }
  if (!_PASSWORD_PATTERN.test(password)) {
    return {
      valid: false,
      error: "密码需同时包含大写字母、小写字母、数字，以及 . 或 _ 中至少一个",
    };
  }
  return { valid: true, error: "" };
}

/** 首次注册姓名；已有用户登录时可留空 */
export function validateName(name: string): ValidationResult {
  if (name.trim().length > 64) {
    return { valid: false, error: "姓名最长 64 个字符" };
  }
  return { valid: true, error: "" };
}

/** 校验登录表单（手机号 + 密码） */
export function validateLoginForm(
  phone: string,
  password: string,
  name = "",
): {
  phone: ValidationResult;
  password: ValidationResult;
  name: ValidationResult;
} {
  return {
    phone: validatePhone(phone),
    password: validatePassword(password),
    name: validateName(name),
  };
}

// ---------------------------------------------------------------------------
// Token 编排 —— 业务决策层：何时读缓存、何时调 API、何时写缓存
// ---------------------------------------------------------------------------

/**
 * 登录（已有缓存则跳过，否则调 API 登录/自动注册）。
 * 编排：读缓存 → 有则返回 → 无则调 API → 写缓存 → 返回 token。
 */
export async function login(
  request: LoginRequest,
): Promise<{ token: string; isNew: boolean }> {
  const existing = getStoredToken();
  if (existing) return { token: existing, isNew: false };

  const res = await loginApi(request);

  const loginData = res.data?.result;
  if (!loginData?.token) {
    throw new Error("登录失败: 服务端未返回有效 token");
  }

  setStoredToken(loginData.token);

  log.info("登录完成", {
    is_new: loginData.is_new,
  });

  return { token: loginData.token, isNew: loginData.is_new ?? false };
}

/** 重新登录（清除缓存后重新登录）。 */
export async function reloginWithPassword(
  request: LoginRequest,
): Promise<string> {
  // 必须同时清加密会话：登录端点在服务端白名单里（明文放行），
  // 残留的会话会让登录请求被加密 → 服务端按明文解析失败。
  clearEncryptionSession();
  clearStoredToken();
  const result = await login(request);
  return result.token;
}

// ---------------------------------------------------------------------------
// 登录页 Hook —— 表单状态 + 校验 + 登录流程
// ---------------------------------------------------------------------------

export type LoginStatus = "idle" | "loading" | "success" | "error";

export interface UseLoginPageHookReturn {
  phone: string;
  password: string;
  name: string;
  setPhone: (v: string) => void;
  setPassword: (v: string) => void;
  setName: (v: string) => void;
  phoneError: string;
  passwordError: string;
  nameError: string;
  submitError: string;
  hasSubmitError: boolean;
  status: LoginStatus;
  isNewUser: boolean;
  handleSubmit: () => Promise<void>;
}

export function useLoginPageHook(
  onSuccess: () => void,
): UseLoginPageHookReturn {
  const [phone, setPhone] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [phoneError, setPhoneError] = useState("");
  const [passwordError, setPasswordError] = useState("");
  const [nameError, setNameError] = useState("");
  const [submitError, setSubmitError] = useState("");
  const [hasSubmitError, setHasSubmitError] = useState(false);
  const [status, setStatus] = useState<LoginStatus>("idle");
  const [isNewUser, setIsNewUser] = useState(false);

  const handlePhoneChange = useCallback((v: string) => {
    setPhone(v);
    setPhoneError("");
  }, []);

  const handlePasswordChange = useCallback((v: string) => {
    setPassword(v);
    setPasswordError("");
  }, []);

  const handleNameChange = useCallback((v: string) => {
    setName(v);
    setNameError("");
  }, []);

  const handleSubmit = useCallback(async () => {
    const validation = validateLoginForm(phone, password, name);
    setPhoneError(validation.phone.error);
    setPasswordError(validation.password.error);
    setNameError(validation.name.error);

    if (
      !validation.phone.valid ||
      !validation.password.valid ||
      !validation.name.valid
    ) {
      return;
    }

    setStatus("loading");

    try {
      const result = await login({
        phone: phone.trim(),
        password,
        ...(name.trim() ? { name: name.trim() } : {}),
      });
      setIsNewUser(result.isNew);
      setStatus("success");
      onSuccess();
    } catch (err: unknown) {
      const message = getAccountErrorMessage(
        err,
        i18n.t("error.requestFailed", { ns: "net-messages" }),
      );
      if (err instanceof Error) {
        log.error("登录失败", err);
      } else {
        log.warn("登录失败", { message });
      }
      setSubmitError(message);
      setHasSubmitError(true);
      setStatus("error");
    }
  }, [phone, password, name, onSuccess]);

  return {
    phone,
    password,
    name,
    setPhone: handlePhoneChange,
    setPassword: handlePasswordChange,
    setName: handleNameChange,
    phoneError,
    passwordError,
    nameError,
    submitError,
    hasSubmitError,
    status,
    isNewUser,
    handleSubmit,
  };
}

// ---------------------------------------------------------------------------
// 用户资料 Hook
// ---------------------------------------------------------------------------

export function useAccount(fetchOnMount = true) {
  const profile = useAccountStore((s: AccountState) => s.profile);
  const setProfile = useAccountStore((s: AccountState) => s.setProfile);

  // 挂载时从服务端拉取用户资料
  useEffect(() => {
    if (!fetchOnMount) return;
    let active = true;
    fetchProfile()
      .then((res) => {
        const data = res.data?.result;
        if (active && data) {
          setProfile({
            userId: data.user_id,
            name: data.user_name,
            nickname: data.nickname,
            avatarText: data.nickname.slice(0, 1).toUpperCase(),
          });
        }
      })
      .catch(() => {
        // 服务端不可用时保持空状态
      });
    return () => {
      active = false;
    };
  }, [fetchOnMount, setProfile]);

  const update = async (nickname: string) => {
    const normalized = nickname.trim();
    if (!normalized) return profile;
    const res = await updateProfile({ nickname: normalized });
    const savedNickname = res.data?.result?.nickname;
    if (!savedNickname) {
      throw new Error("更新失败: 服务端未返回昵称");
    }
    const next = {
      ...profile,
      nickname: savedNickname,
      avatarText: savedNickname.slice(0, 1).toUpperCase(),
    };
    setProfile(next);
    return next;
  };

  return { profile, update };
}
