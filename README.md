> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 小区共享车位续租入口实验

社区共享停车运营提交老小区共享车位续租会话，服务返回经过互斥分组的车位续租入口。每条建议带有效版本、检索来源和观测状态。剔除暂停续租的车位和可共享时间不足的入口。

## 本地运行

```sh
export PYTHONPATH=src
python3 -m parkrenew demo
python3 -m parkrenew demo --dirty
python3 -m unittest
pytest -q
```

`demo --dirty` 使用独立的临时库，先查询登记册，再签发含错误行的增量、变更限制与观测值，最后展示变化前后的结果与拒绝原因。

## 查询与发布

```sh
python3 -m parkrenew seed
python3 -m parkrenew renew '错峰续位' --request-id local-example
python3 -m parkrenew versions
python3 -m parkrenew serve --seed
```

`--input` 可以读取由 `working_register.json` 的 `query` 对象另存的请求。`load` 接收登记、签发、恢复、词典、限制和观测 JSON。

## Compose

```sh
docker compose up --build -d
curl -fsS http://127.0.0.1:18211/healthz
curl -fsS http://127.0.0.1:18211/routes
docker compose exec app python3 -m parkrenew demo --dirty
docker compose exec app python3 -m unittest
docker compose down
```

使用 `POST /api/renew` 提交查询，`GET /api/renew/receipt?request_id=…` 回读判断，`POST /api/renew/feedback` 记反馈，`POST /api/renew/amend` 对同一笔业务的车区改口（幂等、按版本并发控制）。变更接口需要 `SEARCH_OPERATOR_KEY`。通过 `SEARCH_READER_KEYS` 配置可读取授权条目的身份。两项均由环境注入。查询与管理的字段字典见 [接口与运行数据](docs/SPEC.md)。
