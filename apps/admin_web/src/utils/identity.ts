import type { UserInfo } from "../types";

const ACCOUNT_NAMES: Record<string, string> = {
  advisor: "深圳顾问",
  customer: "深圳客服",
  shanghai: "上海顾问",
};

const TENANT_NAMES: Record<string, string> = {
  shanghai: "上海事业部",
  shenzhen: "深圳事业部",
};

const ROLE_NAMES: Record<string, string> = {
  advisor: "专利顾问",
  cost_viewer: "内部成本查看员",
  customer_service: "客服人员",
  file_admin: "文件资产管理员",
  iam_admin: "租户权限管理员",
};

const PERMISSION_NAMES: Record<string, string> = {
  "agent:invoke": "调用 Agent",
  "data:manage": "管理租户数据源",
  "file:bind": "将文件绑定到任务",
  "file:manage": "管理租户内文件资产",
  "file:read": "读取文件与下载版本",
  "file:sandbox": "将绑定文件送入沙箱",
  "file:write": "上传新文件与新版本",
  "iam:manage": "管理租户用户角色与权限",
  "quote:cost": "读取内部成本",
  "quote:read": "读取公开报价",
  "review:approve": "审批任务",
  "review:read": "查看审批任务",
  "sandbox:read": "查看沙箱",
  "sandbox:inspect": "查看沙箱现场",
  "sandbox:create": "创建沙箱",
  "sandbox:operate": "操作沙箱",
  "sandbox:destroy": "回收沙箱",
  "sandbox:grant": "按人授权沙箱",
  "sandbox:admin": "管理本租户沙箱",
  "sandbox:secret": "管理沙箱凭据",
  "sandbox:execute": "在沙箱中执行",
};

export function accountName(user?: UserInfo | null) {
  if (!user) return "";
  return user.display_name || ACCOUNT_NAMES[user.username] || user.username;
}

export function tenantName(user?: UserInfo | null) {
  if (!user) return "";
  return user.tenant_name || TENANT_NAMES[user.tenant_id] || user.tenant_id;
}

export function roleName(code: string, user?: UserInfo | null) {
  return user?.role_items?.find((item) => item.code === code)?.name || ROLE_NAMES[code] || code;
}

export function permissionName(code: string, user?: UserInfo | null) {
  return (
    user?.permission_items?.find((item) => item.code === code)?.name ||
    PERMISSION_NAMES[code] ||
    code
  );
}

export function roleNames(user?: UserInfo | null) {
  return (user?.roles || []).map((code) => roleName(code, user));
}

export function permissionNames(user?: UserInfo | null) {
  return (user?.permissions || []).map((code) => permissionName(code, user));
}
