import type { UserInfo } from "../types";

// 草稿只在当前标签页保留。服务端仍按租户与创建者校验每次访问。
export function studioSession(user: UserInfo | null) {
  const prefix = "kyen.studio.v1." + JSON.stringify([user?.tenant_id, user?.user_id]) + ".";
  function read(key: string) {
    try { return user ? sessionStorage.getItem(prefix + key) || "" : ""; }
    catch { return ""; }
  }
  function write(key: string, value: string) {
    if (!user) return;
    try {
      if (value) sessionStorage.setItem(prefix + key, value);
      else sessionStorage.removeItem(prefix + key);
    } catch { /* 存储被禁止时仍可继续使用当前页面 */ }
  }
  function clear() {
    try {
      for (let i = sessionStorage.length - 1; i >= 0; i--) {
        const key = sessionStorage.key(i);
        if (key?.startsWith(prefix)) sessionStorage.removeItem(key);
      }
    } catch { /* 存储不可用 */ }
  }
  return { read, write, clear };
}
