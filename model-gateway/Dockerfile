# vLLM / Ollama API Gateway —— 轻量路由网关
FROM python:3.11-slim

WORKDIR /gateway

# 安装依赖（版本锁定在 requirements.txt，与 app-server 一致）
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 复制网关代码
COPY gateway.py .
COPY gateway_config.py .
COPY gateway_model_config.py .
COPY gateway_proxy.py .
COPY gateway_error_schema.py .
COPY gateway_upstream_error.py .

# SECURITY: P1-22 以非 root 用户运行（纵深防御）。
# 端口 8080 非特权，gateway 不写磁盘，无副作用。
RUN useradd -r -u 1000 gateway && chown -R gateway /gateway
USER gateway

# SECURITY: gateway.yaml 包含明文路由 key（ak_inference_* / ak_embedding），不烘焙进镜像层。
# 通过 docker-compose.yaml 的 bind mount 在运行时以只读方式挂载，
# 防止 key 随镜像分发（docker push / docker save）泄露。
# 若恢复 COPY，请先评估镜像是否会上传公共/共享仓库。

EXPOSE 8080

CMD ["uvicorn", "gateway:app", "--host", "0.0.0.0", "--port", "8080"]
