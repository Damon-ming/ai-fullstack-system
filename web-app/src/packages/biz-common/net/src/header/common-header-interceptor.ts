// src/packages/biz-common/net/src/header/common-header-interceptor.ts
/**
 * 公共请求头拦截器 —— 每次请求必须携带的 header。
 *
 * 当前注入：
 *   - X-App-Version  : 系统版本号
 *   - X-Client-Env   : 运行环境（debug / release）
 *   - X-Client-Type  : 客户端类型编码
 *   - X-Client-UA    : 浏览器环境摘要
 *   - X-Encrypt-Enabled: debug 未加密时显式为 0；加密拦截器会在加密请求上设为 1
 *   - X-Language     : 当前语言偏好（服务端据此下发对应 locale 的词条）
 *   - Authorization  : Bearer 设备会话 token（有登录态时注入）
 */

import type { NormalizedRequest } from "@ming/core-network";
import { collectClientUA, encodeClientUA } from "@ming/core-util";
import { getStoredToken } from "@ming/biz-common-storage";
import { envCode, clientTypeCode, isDebug } from "@ming/biz-common-debug";
import { VERSION } from "../../../../../version";
import { getLanguage } from "./language-getter";

export function createCommonHeaderInterceptor() {
  const clientUA = encodeClientUA(collectClientUA());

  return {
    onFulfilled: (request: NormalizedRequest): NormalizedRequest => {
      const headers: Record<string, string> = {
        ...request.headers,
        "X-App-Version": VERSION.productVersion,
        "X-Client-Env": String(envCode()),
        "X-Client-Type": String(clientTypeCode()),
        "X-Client-UA": clientUA,
      };

      // debug 默认走明文，明确声明未开启加密；真正加密时由加密拦截器覆盖为 1。
      if (isDebug()) {
        headers["X-Encrypt-Enabled"] = "0";
      }

      // X-Language：当前语言偏好，服务端据此返回对应 locale 的词条
      // 后端将完整 BCP-47 locale 规范化后精确匹配（zh-CN → zh_CN, zh-HK → zh_HK, en-US → en_US）
      // 通过 setter 注入读取，避免 biz-common/net 直接依赖 @ming/i18n
      headers["X-Language"] = getLanguage();

      // token：设备认证令牌，以 Authorization Bearer 方式传输
      // SECURITY: 不使用 Cookie 头，避免 HttpOnly/Secure/SameSite 安全属性问题
      const token = getStoredToken();
      if (token) {
        headers["Authorization"] = `Bearer ${token}`;
      }

      return {
        ...request,
        headers,
      };
    },
  };
}
