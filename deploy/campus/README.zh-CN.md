# 校园隔离验证指南 · Beta-02-R1

当前状态为 IN_PROGRESS_NOT_PASS。仅限隔离服务器、合成数据和已授权的管理员。不要将研发树、旧候选或本地 data 直接复制到公网服务器。个人模式默认关闭认证，仅适合受控本机。

## 首次初始化

需要 Linux、Docker Compose v2、宿主机 Nginx、证书、Python 3.11 安装 requirements/full.txt、Node 22。使用独立空目录并确保无用户数据，先检查磁盘和端口。以下命令在项目根目录执行。将示例域名替换为自己的受控域名，并同步修改 nginx.campus.conf 的域名和证书路径。只接受单个 HTTPS 源。不要在终端参数传入密码。

```bash
export DEEPTUTOR_HOME="$PWD"
export CAMPUS_ORIGIN=https://deeptutor.example.edu.cn
export CAMPUS_MODEL_STOP=1
python3 scripts/campus_init.py
python3 scripts/campus_preflight.py --json
python3 scripts/docker_compose.py --campus config
bash deploy/campus/verify.sh
```

httpx 0.28.1 的 NO_PROXY 回环项应写作 `127.0.0.1,localhost,::1`。不要给 IPv6 回环加方括号。保留原有网络出口限制，不在日志输出代理认证信息。

初始化仅可用于尚无 data 的空目录。创建 operator 后禁止公开注册，管理员在用户管理页建号。登录 Cookie 使用 HttpOnly、Secure、SameSite=Strict，8 小时过期。容器忽略常规 AUTH_* 配置覆盖，实际开关在 data/user/settings/auth.json 和 model_budget.json。服务启动再次核验。不得向客户端下发密钥。部署前检查目录权限，确认容器非特权用户可写 data。预检端口检查适用于启动前。

## 网络与运维

只使用独立文件 docker-compose.campus.yml。禁止与基础配置合并。包装器需要 --campus，普通 up 不加载校园配置。verify.sh 先检查端口、预检和已安装的 Nginx 配置，再构建、启动和重启。单独启动使用 `python3 scripts/docker_compose.py --campus up -d --wait`。容器内监听 0.0.0.0，仅映射宿主机 127.0.0.1 的 3782 和 8001。宿主机 Nginx 在 80 跳转，443 将 /api/ 和 /ws 转发至 8001，其余交给 3782。不要信任外部提交的转发头。无 PocketBase、Redis 或命令执行边车。宿主机防火墙和上层安全组只允许授权来源访问入口。从第二台机器验证 3782、8001、8090 均拒绝连接并留存证据，核验流式响应和 WebSocket 断线重连。

停用推理保持 CAMPUS_MODEL_STOP=1。在线紧急停用可在 data/system 创建 model-budget.stop。初始化上限为上海时区全站每日 500 次、每人每日 100 次，全站并发 8、个人 2。受管聊天输出最多 4096 token。尚未覆盖所有模型通道和货币费用，禁止开启真实模型。请求占用未释放需管理员复查账本，不要清空。单主机 SQLite，禁止多主机共用文件系统。

### V0.1 离线迁移和恢复

- 全新环境使用原有 campus_init。旧部署先停服务，核对身份库并保存受控快照，再由运维执行 `python3 -m scripts.campus_migrate_sessions --data-dir data --stopped-rotate-all-sessions`。该命令保留可读旧记录并轮换签名密钥，所有设备需重新登录。已升级的账本不会重复迁移。异常缺失先调查，损坏或迁移中断保持停机并离线核对，禁止用空文件顶替。
- 冷备可用 `bash deploy/campus/backup.sh /安全目录/backup.tar.gz /外部可信台账目录/anchor-ledger.json`。归档含敏感数据，必须放在受控加密卷。即使匹配最近锚点，V0.1 也拒绝 Bash 和 Python 整卷恢复。
- 应用数据备份使用 `python3 scripts/campus_backup.py --backup-type app_data`。停服务后执行 `python3 scripts/campus_restore.py <archive.tar.gz>` 恢复共享内容和全部有效账户的应用内容。只恢复某个有效账户时务必指定 `--user-id <UID>`，该次仅覆盖这个账户的内容。仅使用可信归档。两种操作都合并撤销历史，保留当前账户、配置、授权、审计和费用账本。
- 失败时检查 `data/system/auth/restore.pending` 和同级安全快照目录 `data.pre-restore-*`。标记存在时禁止启动，需离线核对并完成恢复。不得直接删除标记或整体覆盖线上身份目录。

## 放行前

本地验证 `python scripts/campus_restart_probe.py` 使用临时目录、随机合成账号和独立回环端口 18749，验证五人并发和服务重启。Linux 需另跑全组 pytest 和复审包中的 14.txt 定向集，检查生产 TLS、代理来源、流式连接、重启恢复、资源占用和异机拒绝记录。verify.sh 只完成部分检查。尚需负责人批准服务器、真实模型和视觉验收。
