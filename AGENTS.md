---
description: LexFin/FinRAG 项目规则：每次代码或配置修改完成后，自动检查并同步更新对应的 Docker 容器或镜像
---

# 容器自动同步规则

每次完成本项目的代码、依赖或环境配置修改并通过校验后，自动执行以下步骤同步 Docker 容器/镜像（无需等待用户再次提醒）：

1. **先检测运行模式**：执行 `docker ps --format "{{.Names}} {{.Status}}"` 判断当前处于全栈容器模式还是开发模式。
2. **全栈容器模式运行中**（`finrag-frontend` 或 `finrag-backend` 正在运行）：
   - 修改了 `frontend/` 或 `frontend/Dockerfile`：`cd deploy && docker compose build frontend && docker compose up -d --no-deps frontend`（必须加 `--no-deps` 或分开 build，避免因 `depends_on: backend` 误触发重建 11GB 后端镜像）
   - 仅修改了 `backend/app/`（源码已直挂）：`cd deploy && docker compose restart backend`
   - 修改了 `deploy/.env`（环境变量变更需重建容器生效）：`cd deploy && docker compose up -d --no-deps backend`
   - 修改了 `backend/requirements*.txt` 或 `backend/Dockerfile`：`cd deploy && docker compose build backend && docker compose up -d --no-deps backend`
   - 修改了 `deploy/docker-compose.yml` 中其他服务配置：按影响范围执行 `docker compose up -d <service>`
3. **开发模式运行中**（仅 MySQL/Milvus/MinIO/etcd 等基础设施容器在运行，应用走本地 `uvicorn` + `vite`）：
   - 修改了 `frontend/`、`frontend/Dockerfile`、`backend/requirements*.txt` 或 `backend/Dockerfile`：自动执行 `cd deploy && docker compose build <service>` 预更新本地镜像，确保下次切回全栈模式时直接生效；**不要启动 `frontend`/`backend` 容器**，避免与开发模式端口冲突。
   - 仅修改了 `backend/.env`（`uvicorn --reload` 不监听 `.env`）：提示或重启开发后端以加载新配置。
4. **验证与汇报**：汇报时明确说明已更新哪些容器/镜像；若 Docker 引擎未启动或命令失败，直接报错并说明未更新项。
