"""Knowledge permission names for IAM bootstrap."""
KNOWLEDGE_PERMISSIONS = [
    {"code": "knowledge:read", "name": "检索知识库"},
    {"code": "knowledge:write", "name": "创建和修改知识库文档"},
    {"code": "knowledge:publish", "name": "审核发布和回滚知识版本"},
    {"code": "knowledge:evaluate", "name": "执行知识检索评估"},
    {"code": "knowledge:manage_acl", "name": "管理知识库授权与属性策略"},
]
